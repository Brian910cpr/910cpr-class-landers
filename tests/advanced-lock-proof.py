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
