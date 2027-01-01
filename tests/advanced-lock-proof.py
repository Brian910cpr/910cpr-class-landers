import psycopg as pg,os,threading,concurrent.futures as cf
if os.getenv('GITHUB_ACTIONS')!='true' or not __debug__: raise RuntimeError('Isolated CI only')
def conn():return pg.connect(host='127.0.0.1',port=55448,dbname='advanced_disposable',user='postgres',password='isolated-fixture-only',options='-c statement_timeout=3000')
with conn() as c:
 if not 170000<=c.info.server_version<180000 or c.info.dbname!='advanced_disposable': raise RuntimeError('Expected isolated PG17')
 c.execute('create table class_sessions(id int primary key);create table native_advanced_offer_cohort(session_id int primary key,starts_at int,instructor_id int,location_id int);create table seats(s int, qty int);insert into class_sessions select generate_series(1,12);insert into native_advanced_offer_cohort select id,(id-1)/4,1,1 from class_sessions')
def run(i):
 with conn() as c:
  barrier.wait(timeout=10)
  assert len(c.execute("""select cs.id from public.native_advanced_offer_cohort a
    join public.native_advanced_offer_cohort b on a.starts_at=b.starts_at and a.instructor_id=b.instructor_id and a.location_id=b.location_id
    join public.class_sessions cs on cs.id=b.session_id
    where a.session_id=%s order by cs.id for update of cs for share of a,b;""",(i,)).fetchall())==4
  start=(i-1)//4*4+1
  rows=c.execute('select s,sum(qty) from seats where s between %s and %s group by s',(start,start+3)).fetchall()
  if not rows or (rows[0][0]==i and rows[0][1]<4): c.execute('insert into seats values(%s,1)',(i,))
with cf.ThreadPoolExecutor(12) as pool:
 for j in range(10):
  with conn() as c:c.execute('truncate seats')
  for r in range(5):
   barrier=threading.Barrier(12)
   list(pool.map(run,range(1,13)))
  with conn() as c:
   result=c.execute('select (s-1)/4,count(distinct s),sum(qty) from seats group by 1 order by 1').fetchall()
   assert result==[(0,1,4),(1,1,4),(2,1,4)],result
print('600 synthetic attempts passed')
# Isolated race between late settlement, duplicate payment notification and a sibling hold.
LOCK = """select cs.id from public.native_advanced_offer_cohort a
    join public.native_advanced_offer_cohort b on a.starts_at=b.starts_at and a.instructor_id=b.instructor_id and a.location_id=b.location_id
    join public.class_sessions cs on cs.id=b.session_id
    where a.session_id=%s order by cs.id for update of cs for share of a,b;"""
OCCUPIED = """select exists(select 1 from fixture_orders o where o.s<>%s and (o.paid_at is not null or o.stripe_payment_intent_id is not null or o.reconciliation_error is not null or coalesce(o.payment_evidence,'{}'::jsonb)<>'{}'::jsonb or not coalesce((o.status::text in ('expired','cancelled','canceled') or (o.status::text='held' and o.hold_expires_at<=now() and o.stripe_checkout_session_id is null)),false)))"""
with conn() as c:
 c.execute("""create table fixture_orders(s int primary key, status text, hold_expires_at timestamptz,
 stripe_checkout_session_id text, paid_at timestamptz, stripe_payment_intent_id text,
 reconciliation_error text, payment_evidence jsonb default '{}'::jsonb);
 create table fixture_mail(s int primary key)""")

def choose(i):
 with conn() as c:
  barrier.wait(timeout=10)
  assert len(c.execute(LOCK,(i,)).fetchall())==4
  if c.execute(OCCUPIED,(i,)).fetchone()[0]: return 'blocked'
  if i==1:
   if not c.execute("update fixture_orders set status='paid',paid_at=now() where s=1 and status='expired' returning s").fetchone(): return 'replay'
   c.execute('insert into fixture_mail values(1)')
   return 'paid'
  c.execute("insert into fixture_orders(s,status,hold_expires_at) values(2,'held',now()+interval '30 minutes')")
  return 'held'

with cf.ThreadPoolExecutor(3) as pool:
 for n in range(30):
  with conn() as c:
   c.execute("truncate fixture_orders,fixture_mail")
   c.execute("insert into fixture_orders(s,status,hold_expires_at) values(1,'expired',now()-interval '1 minute')")
  barrier=threading.Barrier(3)
  outcomes=sorted(pool.map(choose,[1,2,1]))
  assert outcomes in (['blocked','paid','replay'],['blocked','blocked','held']),outcomes
  with conn() as c:
   assert c.execute('select count(*) from fixture_mail').fetchone()[0]==int('paid' in outcomes)
   assert c.execute("select count(*) from fixture_orders where status in ('paid','held')").fetchone()[0]==1
print('30 simulated settlement races passed')

# Synthetic, no Stripe traffic. Losing the response must not reopen the seat.
with conn() as c:
 c.execute("""
 create table attempt_fixture(id int primary key, phase text not null, remote_id text unique, expired boolean not null);
 create function attempt_step(k int, op text) returns boolean language plpgsql as $$
 declare a attempt_fixture;
 begin
  select * into strict a from attempt_fixture where id=k for update;
  if op='expire' then
   update attempt_fixture set expired=true,phase=case when phase='unused' then 'sealed_unused' else phase end where id=k;
  elsif a.expired then return false;
  elsif op='begin' and a.phase='unused' then
   update attempt_fixture set phase='started' where id=k;
  elsif op in ('cs_test_A','cs_test_B') and a.phase='started' then
   update attempt_fixture set phase='attached',remote_id=op where id=k;
  else return coalesce(a.phase='attached' and op=a.remote_id,false);
  end if;
  return true;
 end $$;
 """)
def race_step(op):
 with conn() as c:
  barrier.wait(timeout=8)
  return c.execute('select attempt_step(1,%s)',(op,)).fetchone()[0]
with cf.ThreadPoolExecutor(3) as pool:
 for i in range(20):
  with conn() as c:
   c.execute("truncate attempt_fixture;insert into attempt_fixture values(1,'unused',null,false)")
  barrier=threading.Barrier(3)
  outcome=list(pool.map(race_step,['begin','begin','expire']))
  assert sum(outcome[:2])<=1 and outcome[2]
  with conn() as c:
   assert c.execute('select phase from attempt_fixture').fetchone()[0]==('started' if any(outcome[:2]) else 'sealed_unused')
   assert not c.execute("select attempt_step(1,'begin')").fetchone()[0]
   c.execute("truncate attempt_fixture;insert into attempt_fixture values(1,'unused',null,false)")
  assert sum(pool.map(race_step,['begin']*3))==1
  assert list(pool.map(race_step,['cs_test_A','cs_test_B','cs_test_A'])) in ([True,False,True],[False,True,False])
print('60 simulated start, seal and replay races passed')

# A retargeted paid seat requires one exact, used, non-revoked transfer.
with conn() as c:
 result=c.execute("""with cases as (
 select v,phase from generate_series(0,13) v cross join unnest(array['registered','active','confirmed','completed','cancelled','rescheduled',null]) phase
), proof as (
 select v,phase,(select count(*)=1 from (
  select case when v=1 then null else now() end used_at,case when v=2 then now() end revoked_at,
  jsonb_build_object('registrationId',case when v=3 then 0 else 21 end,'sessionId',case when v=4 then 0 else 22 end) result,
  case when v=5 then 0 else 11 end registration_id from generate_series(1,case when v=12 then 2 when v=13 then 0 else 1 end)
 ) l join (values(11,12,13,'rescheduled')) src(id,class_session_id,customer_id,status) on src.id=l.registration_id
 cross join lateral (select 21 id,22 class_session_id,case when v=6 then 0 else 13 end customer_id,
 jsonb_build_object('transferredFromRegistrationId',case when v=7 then 0 else 11 end) external_reconciliation_evidence,
 jsonb_build_object('publicOrderId',case when v=8 then 0 else 31 end,'stripePaymentIntentId',case when v=9 then null else 'pi_test' end) optional_survey) r
 cross join lateral (select case when v=10 then 0 else 12 end class_session_id,31 id,'pi_test' stripe_payment_intent_id) o
 join (values(12,14)) a(id,course_id) on a.id=o.class_session_id
 join lateral (select 22 id,case when v=11 then 0 else 14 end course_id) b on b.id=r.class_session_id
 where l.used_at is not null and l.revoked_at is null and phase in ('registered','active','confirmed','completed')
 and l.result->>'registrationId'=r.id::text and l.result->>'sessionId'=r.class_session_id::text
 and src.class_session_id=o.class_session_id and src.customer_id=r.customer_id and src.status='rescheduled' and a.course_id=b.course_id
 and r.external_reconciliation_evidence->>'transferredFromRegistrationId'=src.id::text and r.optional_survey->>'publicOrderId'=o.id::text
 and r.optional_survey->>'stripePaymentIntentId'=o.stripe_payment_intent_id) exact from cases
) select count(*) cases,count(*) filter(where exact) accepted,count(*) filter(where exact is distinct from coalesce(v=0 and phase in ('registered','active','confirmed','completed'),false)) from proof""").fetchone()
 assert result==(98,4,0),result
print('98 simulated paid-transfer evidence checks passed')
