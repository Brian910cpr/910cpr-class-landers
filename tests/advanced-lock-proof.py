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

# Disposable schema; no migration or external checkout. Identity is stubbed.
with conn() as c:
 c.execute("""
 create schema fixture;
 create table fixture.native_advanced_course_policy(course_number text,course_id text,profile_key text,enabled boolean,verified boolean,publication_enabled boolean,session_cents int);
 create table fixture.courses(id text,registration_profile_key text,course_key text,base_price numeric);
 create table fixture.landerware_registration_profiles(profile_key text,course_id text,active boolean,registration_mode text,form_schema jsonb);
 create table fixture.landerware_registration_catalog(course_id text,course_name text,currency text,unit_amount int,addons jsonb,active boolean);
 create table fixture.native_advanced_offer_cohort(course_id text,starts_at timestamptz,session_id text);
 create function fixture.native_advanced_checkout_identity(text,boolean) returns text language sql as $$ select $1 $$;
 create function fixture.resolve(p_public_course_id text,p_context text) returns jsonb language plpgsql set search_path to '' as $$
 declare advanced_result jsonb;
 begin
 if p_public_course_id in ('241108','209818','209805','251496') then
  begin
   select jsonb_build_object('profile',to_jsonb(rp),'physicalCourseId',ap.course_number,'catalog',jsonb_build_object('course_id',cat.course_id,'course_name',cat.course_name,'unit_amount',cat.unit_amount,'currency',cat.currency,'addons',cat.addons)) into strict advanced_result
from fixture.native_advanced_course_policy ap
join fixture.courses x on x.id=ap.course_id and x.registration_profile_key=ap.profile_key
join fixture.landerware_registration_profiles rp on rp.profile_key=ap.profile_key and rp.course_id=x.course_key
join fixture.landerware_registration_catalog cat on cat.course_id=ap.course_number
where ap.course_number=p_public_course_id and coalesce(p_context,'')=''
 and ap.enabled and ap.verified and ap.publication_enabled and rp.active and cat.active
 and rp.registration_mode='native_public_checkout' and cat.currency='usd' and cat.unit_amount>0 and cat.unit_amount=ap.session_cents and cat.unit_amount=x.base_price*100
 and case ap.course_number when '241108' then x.course_key='aha-acls-provider-initial' when '209818' then x.course_key='aha-acls-provider-renewal' when '209805' then x.course_key='aha-pals-provider' when '251496' then x.course_key='aha-pals-provider-renewal' else false end
 and not exists(select 1 from fixture.landerware_registration_profiles z cross join lateral jsonb_array_elements(coalesce(z.form_schema->'public_aliases','[]')) a where z.active and a->>'public_course_id'=ap.course_number)
 and exists(select 1 from fixture.native_advanced_offer_cohort ac where ac.course_id=x.id and ac.starts_at>now() and fixture.native_advanced_checkout_identity(ac.session_id,true)=ap.course_number);
  exception when no_data_found or too_many_rows then raise exception 'native_profile_not_configured';
  end;
  return advanced_result;
 end if;
 return null;
 end $$;
 insert into fixture.native_advanced_course_policy select n,n,'profile_'||n,true,true,true,case when n='209805' then 27500 else 22500 end from unnest(array['241108','209818','209805','251496']) n;
 insert into fixture.courses select course_id,profile_key,case course_number when '241108' then 'aha-acls-provider-initial' when '209818' then 'aha-acls-provider-renewal' when '209805' then 'aha-pals-provider' else 'aha-pals-provider-renewal' end,session_cents/100 from fixture.native_advanced_course_policy;
 insert into fixture.landerware_registration_profiles select registration_profile_key,course_key,true,'native_public_checkout','{}' from fixture.courses;
 insert into fixture.landerware_registration_catalog select course_number,course_number,'usd',session_cents,'[]',true from fixture.native_advanced_course_policy;
 insert into fixture.native_advanced_offer_cohort select course_id,now()+interval '1 day',course_number from fixture.native_advanced_course_policy;
 """)
 for code in ['241108','209818','209805','251496']:
  for ctx in (None,''):
   assert c.execute("select fixture.resolve(%s,%s)->>'physicalCourseId'",(code,ctx)).fetchone()[0]==code
  for mutation in [
   "update fixture.native_advanced_course_policy set enabled=false",
   "update fixture.native_advanced_course_policy set verified=false",
   "update fixture.native_advanced_course_policy set publication_enabled=false",
   "update fixture.landerware_registration_profiles set active=false",
   "update fixture.landerware_registration_catalog set active=false",
   "update fixture.courses set base_price=null",
   "update fixture.native_advanced_offer_cohort set session_id='wrong'",
   "insert into fixture.native_advanced_course_policy select * from fixture.native_advanced_course_policy",
   "update fixture.landerware_registration_profiles set form_schema=jsonb_build_object('public_aliases',jsonb_build_array(jsonb_build_object('public_course_id',"+code+"::text)))",
   None]:
   try:
    with c.transaction():
     if mutation: c.execute(mutation)
     c.execute('select fixture.resolve(%s,%s)',(code,'' if mutation else 'bls-skills'))
     raise AssertionError((code,mutation))
   except pg.errors.RaiseException as e:
    assert e.diag.message_primary=='native_profile_not_configured'
print('48 isolated advanced profile checks passed')

# Compare relation-wide locking to exact cohort rows. Fixture only.
with conn() as c:
 c.execute("""create schema lock_fixture;
 create table lock_fixture.class_sessions(id int primary key);
 create table lock_fixture.native_advanced_course_policy(id int primary key);
 create table lock_fixture.native_advanced_instructor_scopes(id int primary key);
 create table lock_fixture.native_advanced_travel_policy(id int primary key);
 create table lock_fixture.courses(id int primary key);
 create table lock_fixture.people(id int primary key);
 create table lock_fixture.locations(id int primary key);
 create table lock_fixture.instructor_qualifications(id int primary key);
 create table lock_fixture.native_advanced_offer_cohort(id int primary key);
 create table lock_fixture.landerware_registration_profiles(id int primary key);
 create table lock_fixture.landerware_registration_catalog(id int primary key);
 insert into lock_fixture.class_sessions select generate_series(1,8);""")
for broad in (True,False):
 with conn() as owner,conn() as probe:
  if broad:
   owner.execute(""" lock table lock_fixture.class_sessions in share row exclusive mode;
 lock table lock_fixture.native_advanced_course_policy,lock_fixture.native_advanced_instructor_scopes,lock_fixture.native_advanced_travel_policy,lock_fixture.courses,lock_fixture.people,lock_fixture.locations,lock_fixture.instructor_qualifications in share mode;
 lock table lock_fixture.native_advanced_offer_cohort,lock_fixture.landerware_registration_profiles,lock_fixture.landerware_registration_catalog in share mode;""")
  else:
   owner.execute("select id from lock_fixture.class_sessions where id<=4 order by id for update")
  for row in [1,4,5,8]:
   try:
    with probe.transaction():
     probe.execute("set local lock_timeout='150ms'")
     probe.execute("update lock_fixture.class_sessions set id=id where id=%s",(row,))
    blocked=False
   except pg.errors.LockNotAvailable:
    blocked=True
   assert blocked==(broad or row<=4),(row,broad,blocked)
  assert probe.execute("select count(*) from lock_fixture.class_sessions").fetchone()[0]==8
print('Verified broad lock blocks unrelated writes; isolated cohort rows allow unrelated writes')

# Synthetic staff and checkout writers share a cohort lock. A conversion
# temporarily counts both rows; validate only the committed end state.
with conn() as c:
 c.execute("""
 create table fixture.claims(cohort int not null,slot int not null,kind text not null,
  ref int not null,qty int not null check(qty>0),primary key(cohort,kind,ref));
 create function fixture.capacity_guard() returns trigger language plpgsql as $$
 begin
  if exists(select 1 from fixture.claims where cohort=new.cohort
      having sum(qty)>4 or count(distinct slot)>1) then
   raise exception 'capacity_conflict';
  end if;
  return null;
 end $$;
 create constraint trigger capacity_guard after insert or update on fixture.claims
 deferrable initially deferred for each row execute function fixture.capacity_guard();
 """)
def claim(action):
 barrier.wait(timeout=8)
 try:
  with conn() as c:
   c.execute("select pg_advisory_xact_lock(900,1)")
   if action in ('paid','bad'):
    c.execute("insert into fixture.claims values(1,1,'registered',100,3)")
    ref=100 if action=='paid' else 101
    assert c.execute("delete from fixture.claims where cohort=1 and slot=1 and kind='hold' and ref=%s and qty=3",(ref,)).rowcount==int(action=='paid')
   elif action=='other':
    c.execute("insert into fixture.claims values(1,2,'staff',102,1)")
   else:
    c.execute("insert into fixture.claims values(1,1,'staff',%s,1)",(action,))
  return True
 except pg.errors.RaiseException as e:
  assert e.diag.message_primary=='capacity_conflict'
  return False
with cf.ThreadPoolExecutor(4) as pool:
 for i in range(20):
  with conn() as c:
   c.execute("truncate fixture.claims;insert into fixture.claims values(1,1,'hold',100,3)")
  barrier=threading.Barrier(4)
  mode='paid' if i%2 else 'bad'
  results=list(pool.map(claim,[mode,'other',1,2]))
  assert results[0]==(mode=='paid') and not results[1] and sum(results[2:])==1,results
  with conn() as c:
   assert c.execute("select sum(qty),count(distinct slot),count(*) filter(where kind='hold') from fixture.claims").fetchone()==(4,1,int(mode=='bad'))
print('20 isolated staff/checkout conversion races passed')

# Profile binding with no legacy course number. Disposable tables and stub identity only.
with conn() as c:
 c.execute("""
 alter table fixture.courses add column enrollware_course_id text;
 alter table fixture.landerware_registration_profiles add column version int default 1;
 create table fixture.class_sessions(id text,course_id text);
 create table fixture.landerware_public_orders(id text,idempotency_key text,class_session_id text,course_id text,external_class_id text,checkout_runtime_version text,registration_profile_snapshot jsonb);
 create table fixture.skills_session_claim_receipts(idempotency_key text,registration_id text);
 create table fixture.registrations(id text,class_session_id text,native_checkout_profile_snapshot jsonb);
 create table fixture.landerware_public_order_students(order_id text,email text,selected_options jsonb);
 insert into fixture.class_sessions select id,id from fixture.courses;
 insert into fixture.landerware_public_orders select id,'public-order:'||id,id,id,'lw-'||id,'native-v1','{}' from fixture.courses;
 insert into fixture.landerware_public_order_students select id,'test@example.invalid','{}' from fixture.courses;
 CREATE OR REPLACE FUNCTION fixture.native_checkout_bind_profile(p_key text, p_profile_key text, p_version integer, p_driver text, p_context text, p_selection jsonb, p_inputs jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO ''
AS $function$
declare physical_id text; p fixture.landerware_registration_profiles; c fixture.courses; o fixture.landerware_public_orders; receipt fixture.skills_session_claim_receipts; r fixture.registrations; snap jsonb;
begin
 if p_driver is null or p_driver not in ('native_order','public_session','skills_reservation','skills_bundle') then raise exception 'invalid_checkout_profile'; end if;
 select * into strict p from fixture.landerware_registration_profiles where profile_key=p_profile_key and version=p_version and active and registration_mode='native_public_checkout' for share;
 select * into o from fixture.landerware_public_orders where idempotency_key='public-order:'||p_key for update;
 select * into receipt from fixture.skills_session_claim_receipts where idempotency_key=p_key;
 if o.id is not null and receipt.registration_id is not null then raise exception 'ambiguous_checkout_receipt'; end if;
 if o.id is not null then select x.* into c from fixture.class_sessions s join fixture.courses x on x.id=s.course_id where s.id=o.class_session_id;
 else select * into r from fixture.registrations where id=receipt.registration_id for update;select x.* into c from fixture.class_sessions s join fixture.courses x on x.id=s.course_id where s.id=r.class_session_id; end if;
 if c.id is null or c.registration_profile_key is distinct from p.profile_key or c.course_key is distinct from p.course_id then raise exception 'invalid_checkout_profile'; end if;
 if exists(select 1 from fixture.native_advanced_course_policy ap where ap.course_id=c.id)
    or o.course_id in ('241108','209818','209805','251496') then
  if jsonb_typeof(p_inputs) is distinct from 'array' then raise exception 'invalid_request'; end if;
  if jsonb_array_length(p_inputs) not between 1 and 4
   or jsonb_array_length(p_inputs)<>(select count(*) from fixture.landerware_public_order_students where order_id=o.id)
   or jsonb_array_length(p_inputs)<>(select count(distinct nullif(lower(trim(el->'wire'->>'email')),'')) from jsonb_array_elements(p_inputs) el)
   or exists(select 1 from jsonb_array_elements(p_inputs) el where not exists (
     select 1 from fixture.landerware_public_order_students st where st.order_id=o.id and st.email=lower(trim(el->'wire'->>'email'))
   )) then raise exception 'invalid_request'; end if;
  physical_id:=fixture.native_advanced_checkout_identity(o.class_session_id,true);
  if physical_id is null or physical_id is distinct from o.course_id
    or o.external_class_id is distinct from 'lw-'||o.class_session_id::text
    or o.checkout_runtime_version is distinct from 'native-v1'
    or (p_selection->>'externalId') is distinct from o.external_class_id
    or p_driver is distinct from 'native_order' or coalesce(p_context,'')<>''
    then raise exception 'invalid_checkout_profile'; end if;
 else physical_id:=c.enrollware_course_id; end if;
 snap:=fixture.resolve(physical_id,p_context)||jsonb_build_object('driver',p_driver,'context',p_context,'selection',p_selection,'inputs',p_inputs);
 if o.course_id in ('241108','209818','209805','251496') and (
   snap->>'physicalCourseId' is distinct from o.course_id or snap->'profile'->>'profile_key' is distinct from p_profile_key
   or (snap->'profile'->>'version')::integer is distinct from p_version
   or (o.registration_profile_snapshot<>'{}'::jsonb and o.registration_profile_snapshot is distinct from snap)
 ) then raise exception 'invalid_checkout_profile'; end if;
 if o.id is not null then
  if o.registration_profile_snapshot<>'{}'::jsonb then return o.registration_profile_snapshot; end if;
  update fixture.landerware_public_orders set registration_profile_snapshot=snap where id=o.id;
  if jsonb_array_length(p_inputs)>0 then
   update fixture.landerware_public_order_students st set selected_options=st.selected_options||jsonb_build_object('clientIndex',input.ordinality-1)
   from jsonb_array_elements(p_inputs) with ordinality input(value,ordinality)
   where st.order_id=o.id and st.email=lower(trim(input.value->'wire'->>'email'));
   if (select count(*) from fixture.landerware_public_order_students st where st.order_id=o.id and st.selected_options ? 'clientIndex')<>jsonb_array_length(p_inputs) then raise exception 'invalid_request'; end if;
  end if;
 else
  if r.native_checkout_profile_snapshot<>'{}'::jsonb then return r.native_checkout_profile_snapshot; end if;
  update fixture.registrations set native_checkout_profile_snapshot=snap where id=r.id;
 end if;
 return snap;
end $function$
;
 """)
 for code in ['241108','209818','209805','251496']:
  def bind(ext,driver='native_order',context=None,mail='test@example.invalid'):
   return c.execute("""select fixture.native_checkout_bind_profile(%s,%s,1,%s,%s,jsonb_build_object('externalId',%s::text),jsonb_build_array(jsonb_build_object('wire',jsonb_build_object('email',%s::text))))""",(code,'profile_'+code,driver,context,ext,mail)).fetchone()[0]
  ext='lw-'+code
  for bad in [('other',),(ext,'public_session'),(ext,'native_order','skills'),(ext,'native_order',None,'wrong@example.invalid')]:
   try:
    with c.transaction():bind(*bad)
   except pg.errors.RaiseException as ex:assert ex.diag.message_primary in ('invalid_checkout_profile','invalid_request')
   else:raise AssertionError(bad)
  first=bind(ext)
  assert first['physicalCourseId']==code and first==bind(ext)
  assert c.execute("select selected_options->>'clientIndex' from fixture.landerware_public_order_students where order_id=%s",(code,)).fetchone()==('0',)
  try:
   with c.transaction():bind(ext,mail='changed@example.invalid')
  except pg.errors.RaiseException as ex:assert ex.diag.message_primary in ('invalid_checkout_profile','invalid_request')
  else:raise AssertionError('changed replay accepted')
print('28 isolated checkout profile binding checks passed')

with conn() as c:
 c.execute("""update fixture.landerware_public_orders set registration_profile_snapshot='{}';
 insert into fixture.landerware_public_order_students select id,'second@example.invalid','{}' from fixture.courses""")
 for code in ['241108','209818','209805','251496']:
  def group(emails):
   return c.execute("""select fixture.native_checkout_bind_profile(%s,%s,1,'native_order',null,jsonb_build_object('externalId',%s::text),(select coalesce(jsonb_agg(jsonb_build_object('wire',jsonb_build_object('email',v)) order by i),'[]'::jsonb) from unnest(%s::text[]) with ordinality e(v,i)))""",(code,'profile_'+code,'lw-'+code,emails)).fetchone()[0]
  a,b='test@example.invalid','second@example.invalid'
  for emails in [[],[a],[b],[a,a.upper()],[a,None],[a,'other@example.invalid'],[a,b,b]]:
   try:
    with c.transaction():group(emails)
   except pg.errors.RaiseException as ex:assert ex.diag.message_primary=='invalid_request'
   else:raise AssertionError('bad group accepted')
  assert group([b,a])['physicalCourseId']==code
  assert c.execute("select email from fixture.landerware_public_order_students where order_id=%s order by selected_options->>'clientIndex'",(code,)).fetchall()==[(b,),(a,)]
print('32 group membership checks passed')

# Isolated policy proof only; seat counter and historical paths are explicit stubs.
with conn() as c:
 c.execute("""create schema sched;
 create table sched.native_advanced_course_policy(course_number text,course_id uuid,profile_key text,page_key text,session_cents int,instruction_minutes int,setup_minutes int,cleanup_minutes int,max_students int,location_id uuid,resource_label text,location_label text,enabled bool,publication_enabled bool,verified bool,evidence jsonb);
 create table sched.courses(id uuid,course_key text,registration_profile_key text,base_price numeric,max_students_default int);
 create table sched.people(id uuid,display_name text,active bool);
 create table sched.native_advanced_instructor_scopes(course_number text,instructor_id uuid,availability_person_id text,calendar_source_keys text[],verified bool,evidence text);
 create table sched.instructor_qualifications(instructor_id uuid,course_id uuid,status text,expires_at timestamptz);
 create table sched.resources(id uuid,location_id uuid,name text,capacity int,active bool);
 create table sched.native_advanced_offer_cohort(session_id uuid,course_id uuid,starts_at timestamptz,instructor_id uuid,location_id uuid);
 create table sched.class_sessions(id uuid,course_id uuid,start_at timestamptz,location_id uuid,lead_instructor_id uuid,external_class_id text,record_scope text,registration_backend text,price numeric,max_students int,resource_id uuid,visibility text,registration_status text,status text,end_at timestamptz,consumption_start_at timestamptz,consumption_end_at timestamptz);
 create table sched.landerware_registration_catalog(course_id text,active bool,unit_amount int,currency text);
 create table sched.landerware_registration_profiles(profile_key text,course_id text,active bool,registration_mode text);
 create function sched.native_advanced_course_runtime_policy(text) returns jsonb language sql as $$select '{}'::jsonb$$;
 create table sched.registrations(class_session_id uuid,status text);
 create table sched.landerware_public_orders(class_session_id uuid,status text);
 create table sched.native_advanced_travel_policy(from_location_id uuid,to_location_id uuid,minutes int,verified bool,evidence text);
 create table sched.registration_reschedule_blocks(class_session_id uuid);
 create table sched.closure_test(info jsonb);
 create function sched.public_registration_closure_policy() returns jsonb language sql as $$select jsonb_build_object('closures',coalesce(jsonb_agg(info),'[]')) from sched.closure_test$$;
 create function sched.landerware_public_seat_state(uuid) returns jsonb language sql as $$select '{"remaining":4,"capacity":4,"holds":0,"registered":0}'::jsonb$$;
 CREATE OR REPLACE FUNCTION sched.native_advanced_interval_ready(p_target_id uuid, p_course_id uuid, p_instructor_id uuid, p_location_id uuid, teaching_start timestamp with time zone, occupied_start timestamp with time zone, occupied_end timestamp with time zone)
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE
 SET search_path TO ''
AS $function$
declare neighbor sched.class_sessions; travel integer;
begin
 if occupied_start is null or occupied_end is null or occupied_end<=occupied_start then return false; end if;
 if exists(select 1 from sched.class_sessions s where s.record_scope='operational' and s.id is distinct from p_target_id
  and s.status in ('scheduled','active','tentative','pending','proposed_window') and (s.location_id=p_location_id or s.lead_instructor_id=p_instructor_id)
  and coalesce(s.consumption_start_at,s.start_at)<occupied_end and coalesce(s.consumption_end_at,s.end_at,s.start_at+interval '1 day')>occupied_start and not exists (
 select 1 from sched.native_advanced_offer_cohort t
 join sched.native_advanced_offer_cohort b on b.starts_at=t.starts_at and b.course_id<>t.course_id
 where t.session_id=p_target_id and t.course_id=p_course_id and t.starts_at=teaching_start
 and b.session_id=s.id and b.course_id=s.course_id and s.start_at=b.starts_at
 and s.lead_instructor_id=p_instructor_id and t.instructor_id=p_instructor_id and b.instructor_id=p_instructor_id
 and s.location_id=p_location_id and t.location_id=p_location_id and b.location_id=p_location_id
 and s.status='scheduled' and s.visibility='public' and s.registration_status='open'
 and s.consumption_start_at=occupied_start and s.consumption_end_at=occupied_end
 and s.start_at=occupied_start and s.end_at=occupied_end and occupied_end=occupied_start+interval '4 hours'
 and s.max_students=4 and sched.landerware_public_seat_state(s.id) @> '{"remaining":4,"capacity":4,"holds":0,"registered":0}'::jsonb
 and not exists(select 1 from sched.registrations r where r.class_session_id=s.id and r.status::text not in ('cancelled','canceled'))
 and not exists(select 1 from sched.landerware_public_orders o where o.class_session_id=s.id and o.status::text not in ('expired','cancelled','canceled'))
 )) then return false; end if;
 -- Recheck the nearest real commitments in each direction under the same
 -- materialization lock. Occupied bounds already include setup/cleanup.
 for neighbor in
  (select cs.* from sched.class_sessions cs where cs.record_scope='operational' and cs.id is distinct from p_target_id
   and cs.lead_instructor_id=p_instructor_id and cs.status in ('scheduled','active','tentative','pending','proposed_window')
   and coalesce(cs.consumption_end_at,cs.end_at,cs.start_at+interval '1 day')<=occupied_start
   order by coalesce(cs.consumption_end_at,cs.end_at,cs.start_at+interval '1 day') desc limit 1)
  union all
  (select cs.* from sched.class_sessions cs where cs.record_scope='operational' and cs.id is distinct from p_target_id
   and cs.lead_instructor_id=p_instructor_id and cs.status in ('scheduled','active','tentative','pending','proposed_window')
   and coalesce(cs.consumption_start_at,cs.start_at)>=occupied_end order by coalesce(cs.consumption_start_at,cs.start_at) limit 1)
 loop
  if neighbor.location_id is distinct from p_location_id then
   if coalesce(neighbor.consumption_end_at,neighbor.end_at,neighbor.start_at+interval '1 day')<=occupied_start then
    select minutes into travel from sched.native_advanced_travel_policy where from_location_id=neighbor.location_id and to_location_id=p_location_id and verified and nullif(trim(evidence),'') is not null;
    if travel is null or coalesce(neighbor.consumption_end_at,neighbor.end_at,neighbor.start_at+interval '1 day')+make_interval(mins=>travel)>occupied_start then return false; end if;
   else
    select minutes into travel from sched.native_advanced_travel_policy where from_location_id=p_location_id and to_location_id=neighbor.location_id and verified and nullif(trim(evidence),'') is not null;
    if travel is null or occupied_end+make_interval(mins=>travel)>coalesce(neighbor.consumption_start_at,neighbor.start_at) then return false; end if;
   end if;
  end if;
 end loop;
 if exists(select 1 from jsonb_array_elements(sched.public_registration_closure_policy()->'closures') closure where occupied_start<(closure->>'endsAt')::timestamptz and occupied_end>(closure->>'startsAt')::timestamptz)
  or exists(select 1 from sched.registration_reschedule_blocks b join sched.class_sessions s on s.id=b.class_session_id where s.course_id=p_course_id and s.start_at=teaching_start) then return false; end if;
 return true;
end $function$
;
 CREATE OR REPLACE FUNCTION sched.native_advanced_cohort_number(p_session_id uuid)
 RETURNS text
 LANGUAGE sql
 STABLE
 SET search_path TO ''
AS $function$
select p.course_number from sched.native_advanced_offer_cohort a
join sched.class_sessions s on s.id=a.session_id and s.course_id=a.course_id and s.start_at=a.starts_at and s.location_id=a.location_id and s.lead_instructor_id=a.instructor_id
join sched.native_advanced_course_policy p on p.course_id=s.course_id and p.location_id=s.location_id
join sched.courses c on c.id=p.course_id and c.registration_profile_key=p.profile_key
join sched.landerware_registration_profiles r on r.profile_key=p.profile_key and r.course_id=c.course_key and r.registration_mode='native_public_checkout'
join sched.landerware_registration_catalog cat on cat.course_id=p.course_number and cat.currency='usd' and cat.unit_amount=p.session_cents
where a.session_id=p_session_id and s.record_scope='operational' and s.registration_backend='landerware' and s.external_class_id='lw-'||s.id::text
and s.price*100=p.session_cents and s.max_students=p.max_students
and case p.course_number when '241108' then c.course_key='aha-acls-provider-initial' when '209818' then c.course_key='aha-acls-provider-renewal' when '209805' then c.course_key='aha-pals-provider' when '251496' then c.course_key='aha-pals-provider-renewal' else false end
$function$;
CREATE OR REPLACE FUNCTION sched.native_advanced_scheduled_policy(p_course_number text,p_external_id text)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE
 SET search_path TO ''
AS $function$
declare p sched.native_advanced_course_policy; c sched.courses; ready boolean; teachers jsonb;
begin
 select * into p from sched.native_advanced_course_policy where course_number=p_course_number;
 if p.course_number is null then return jsonb_build_object('materializationEnabled',false,'nativePublicationEnabled',false); end if;
 select * into c from sched.courses where id=p.course_id;
 select coalesce(jsonb_agg(jsonb_build_object('id',person.id,'name',person.display_name,'availabilityPersonId',s.availability_person_id,
  'calendarSourceKeys',s.calendar_source_keys,'qualificationValidThrough',q.expires_at)),'[]') into teachers
 from sched.native_advanced_instructor_scopes s join sched.people person on person.id=s.instructor_id and person.active
 join sched.instructor_qualifications q on q.instructor_id=person.id and q.course_id=p.course_id and q.status='active'
 where s.course_number=p_course_number and s.verified and nullif(trim(s.evidence),'') is not null
  and cardinality(s.calendar_source_keys)>0 and q.expires_at>now() and nullif(trim(s.availability_person_id),'') is not null and not exists(select 1 from unnest(s.calendar_source_keys) k where nullif(trim(k),'') is null);
 ready:=p.enabled and p.verified and p.setup_minutes is not null and p.cleanup_minutes is not null and p.max_students is not null
  and p.location_id is not null and nullif(p.resource_label,'') is not null and nullif(p.location_label,'') is not null
  and c.id is not null and p.publication_enabled and c.base_price*100=p.session_cents
  and exists(select 1 from sched.native_advanced_offer_cohort ac join sched.class_sessions cs on cs.id=ac.session_id
    where ac.course_id=c.id and cs.external_class_id=p_external_id and cs.external_class_id='lw-'||cs.id::text
    and sched.native_advanced_cohort_number(cs.id)=p.course_number and exists(select 1 from sched.resources res where res.id=cs.resource_id and res.active and res.location_id=cs.location_id and res.capacity>=cs.max_students and res.name=p.resource_label)) and c.registration_profile_key=p.profile_key
  and c.max_students_default>=p.max_students and p.evidence ?& array['price','instruction','buffers','capacity','identity']
  and exists(select 1 from sched.landerware_registration_catalog cat where cat.course_id=p.course_number and cat.active and cat.unit_amount=p.session_cents and cat.currency='usd')
  and exists(select 1 from sched.landerware_registration_profiles x where x.profile_key=p.profile_key and x.course_id=c.course_key and x.active and x.registration_mode='native_public_checkout')
  and not exists(select 1 from unnest(array['price','instruction','buffers','capacity','identity']) as k(key)
   where jsonb_typeof(p.evidence->k.key) is distinct from 'string' or nullif(btrim(p.evidence->>k.key),'') is null)
  and jsonb_array_length(teachers)>0;
 return jsonb_build_object('materializationEnabled',coalesce(ready,false),'nativePublicationEnabled',false,
  'pageKey',p.page_key,'nativeScopeId','qualified-advanced-shipyard-b.v1','coursePolicyKey','advanced-full:'||p.course_number||'.v1',
  'canonicalCourseId',p.course_id,'instructionMinutes',p.instruction_minutes,'setupMinutes',p.setup_minutes,'cleanupMinutes',p.cleanup_minutes,
  'maxStudents',p.max_students,'sessionCents',p.session_cents,'resource',p.resource_label,'location',p.location_label,'instructors',teachers);
end $function$
;
CREATE OR REPLACE FUNCTION sched.native_advanced_existing_session_ready(p_course_number text, p_external_id text)
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE
 SET search_path TO ''
AS $function$
declare p sched.native_advanced_course_policy; policy jsonb; s sched.class_sessions;
begin
 if exists(select 1 from sched.native_advanced_offer_cohort ac join sched.class_sessions cs on cs.id=ac.session_id where cs.external_class_id=p_external_id) then
  policy:=sched.native_advanced_scheduled_policy(p_course_number,p_external_id);
 else policy:=sched.native_advanced_course_runtime_policy(p_course_number); end if;
 if policy->>'materializationEnabled' is distinct from 'true' then return false; end if;
 select * into p from sched.native_advanced_course_policy where course_number=p_course_number;
 if (select count(*) from sched.class_sessions where external_class_id=p_external_id and record_scope='operational')<>1 then return false; end if;
 select * into s from sched.class_sessions where external_class_id=p_external_id and record_scope='operational';
 if sched.native_advanced_interval_ready(s.id,s.course_id,s.lead_instructor_id,s.location_id,s.start_at,s.consumption_start_at,s.consumption_end_at) is not true then return false; end if;
 return coalesce(s.course_id=p.course_id and s.location_id=p.location_id and s.registration_backend='landerware' and s.visibility='public'
  and s.registration_status='open' and s.status in ('scheduled','active') and s.start_at>now()
  and s.end_at=s.start_at+make_interval(mins=>p.instruction_minutes)
  and s.consumption_start_at=s.start_at-make_interval(mins=>p.setup_minutes) and s.consumption_end_at=s.end_at+make_interval(mins=>p.cleanup_minutes)
  and exists(select 1 from jsonb_array_elements(policy->'instructors') t where t->>'id'=s.lead_instructor_id::text and (t->>'qualificationValidThrough')::timestamptz>=s.consumption_end_at),false);
end $function$
;
 insert into sched.people values(gen_random_uuid(),'Test',true);
 insert into sched.resources values(gen_random_uuid(),gen_random_uuid(),'B',4,true);
 """)
 for code,key,price in [('241108','aha-acls-provider-initial',225),('209818','aha-acls-provider-renewal',225),('209805','aha-pals-provider',275),('251496','aha-pals-provider-renewal',225)]:
  c.execute('insert into sched.courses values(gen_random_uuid(),%s,%s,%s,4)',(key,key,price))
  c.execute("""insert into sched.native_advanced_course_policy select %s,c.id,course_key,'test',base_price*100,240,0,0,4,r.location_id,'B','site',true,true,true,'{"price":"yes","instruction":"yes","buffers":"yes","capacity":"yes","identity":"yes"}' from sched.courses c,sched.resources r""",(code,))
  c.execute("""insert into sched.native_advanced_offer_cohort select gen_random_uuid(),course_id,now()+interval '5 days',t.id,p.location_id from sched.native_advanced_course_policy p,sched.people t;
  insert into sched.class_sessions select session_id,a.course_id,starts_at,a.location_id,instructor_id,'lw-'||session_id::text,'operational','landerware',base_price,4,r.id,'public','open','scheduled',starts_at+interval '4 hours',starts_at,starts_at+interval '4 hours' from sched.native_advanced_offer_cohort a,sched.resources r,sched.courses;
  insert into sched.native_advanced_instructor_scopes select course_number,id,'test','{cal}',true,'verified' from sched.native_advanced_course_policy,sched.people;
  insert into sched.instructor_qualifications select instructor_id,course_id,'active',now()+interval '6 days' from sched.native_advanced_offer_cohort;
  insert into sched.landerware_registration_catalog select course_number,true,session_cents,'usd' from sched.native_advanced_course_policy;
  insert into sched.landerware_registration_profiles select course_key,course_key,true,'native_public_checkout' from sched.courses""")
  def eligible():
   return c.execute('select sched.native_advanced_existing_session_ready(%s,external_class_id) from sched.class_sessions',(code,)).fetchone()[0]
  assert eligible()
  with c.transaction(force_rollback=True):
   c.execute("insert into sched.class_sessions select gen_random_uuid(),gen_random_uuid(),start_at,location_id,lead_instructor_id,'sibling',record_scope,registration_backend,price,max_students,resource_id,visibility,registration_status,status,end_at,consumption_start_at,consumption_end_at from sched.class_sessions")
   assert not eligible()
   c.execute("insert into sched.native_advanced_offer_cohort select id,course_id,start_at,lead_instructor_id,location_id from sched.class_sessions where external_class_id='sibling';update sched.class_sessions set external_class_id='lw-'||id::text")
   def target():
    return c.execute("select sched.native_advanced_existing_session_ready(%s,external_class_id) from sched.class_sessions join sched.courses c on course_id=c.id",(code,)).fetchone()[0]
   assert target()
   for stmt in ["insert into sched.registrations select id,'registered' from sched.class_sessions where course_id not in (select id from sched.courses)","insert into sched.landerware_public_orders select id,'pending' from sched.class_sessions where course_id not in (select id from sched.courses)","insert into sched.registration_reschedule_blocks select id from sched.class_sessions","insert into sched.closure_test select jsonb_build_object('startsAt',start_at,'endsAt',end_at) from sched.class_sessions"]:
    with c.transaction(force_rollback=True):
     c.execute(stmt)
     assert not target(),stmt
  for change in ["resources set active=false","resources set capacity=3","native_advanced_course_policy set enabled=false","native_advanced_course_policy set evidence='{}'","instructor_qualifications set expires_at=null","instructor_qualifications set expires_at=now()+interval '5 days'","native_advanced_instructor_scopes set calendar_source_keys='{NULL}'","landerware_registration_profiles set active=false","courses set course_key='historical'","class_sessions set resource_id=null","class_sessions set external_class_id='251496'","class_sessions set registration_status='closed'"]:
   with c.transaction(force_rollback=True):
    c.execute('update sched.'+change)
    assert not eligible(),change
  c.execute('truncate sched.courses,sched.native_advanced_course_policy,sched.native_advanced_offer_cohort,sched.class_sessions,sched.native_advanced_instructor_scopes,sched.instructor_qualifications,sched.landerware_registration_catalog,sched.landerware_registration_profiles')
print('76 scheduled policy and interval checks passed')

# Exercise the candidate wrapper against a synthetic final insert and a competing staff seat.
with conn() as c:
 c.execute("""create table sched.locations(id uuid);
 alter table sched.landerware_public_orders add column idempotency_key text unique;
 create function sched.reserve_native_checkout_order(text,text,int,text,text,jsonb,jsonb,jsonb,int) returns jsonb language plpgsql as $body$
 begin
 insert into sched.landerware_public_orders select id,'pending','public-order:'||$1 from sched.class_sessions where external_class_id=$5;
 return '{"reserved":true}'::jsonb;
 end $body$;
 CREATE OR REPLACE FUNCTION sched.reserve_native_advanced_checkout_order(p_key text, p_profile_key text, p_version integer, p_context text, p_external_id text, p_offer jsonb, p_students jsonb, p_inputs jsonb, p_expected_total integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO ''
AS $function$
declare p sched.native_advanced_course_policy; option jsonb;
begin
 if p_key is null or p_key !~ '^[a-f0-9-]{36}$' or coalesce(p_context,'')<>'' then raise exception 'invalid_request'; end if;
 perform pg_advisory_xact_lock(hashtextextended('skills-claim|'||p_key,0));perform pg_advisory_xact_lock(hashtextextended('native-checkout-key|'||p_key,0));
 if exists(select 1 from sched.landerware_public_orders where idempotency_key='public-order:'||p_key) then
  return sched.reserve_native_checkout_order(p_key,p_profile_key,p_version,p_context,p_external_id,p_offer,p_students,p_inputs,p_expected_total);
 end if;
 lock table sched.class_sessions in share row exclusive mode;
 lock table sched.native_advanced_course_policy,sched.native_advanced_instructor_scopes,sched.native_advanced_travel_policy,sched.courses,sched.people,sched.locations,sched.resources,sched.instructor_qualifications in share mode;
 lock table sched.native_advanced_offer_cohort,sched.landerware_registration_profiles,sched.landerware_registration_catalog in share mode;
 perform 1 from sched.class_sessions x join sched.native_advanced_offer_cohort a on a.session_id=x.id join sched.class_sessions t on t.external_class_id=p_external_id where a.starts_at=t.start_at and a.instructor_id=t.lead_instructor_id order by x.id for update of x;
 select * into p from sched.native_advanced_course_policy where profile_key=p_profile_key;
 if p.course_number is null or (nullif(p_external_id,'') is null and sched.native_advanced_course_runtime_policy(p.course_number)->>'materializationEnabled' is distinct from 'true') then raise exception 'native_profile_not_configured'; end if;
 if nullif(p_external_id,'') is null then
  option:=sched.materialize_native_advanced_checkout(p.course_number,p_offer);p_external_id:=option->>'externalId';
 end if;
 if not sched.native_advanced_existing_session_ready(p.course_number,p_external_id) then raise exception 'session_not_available'; end if;
 return sched.reserve_native_checkout_order(p_key,p_profile_key,p_version,p_context,p_external_id,p_offer,p_students,p_inputs,p_expected_total);
end $function$
;
 create function sched.guard_staff() returns trigger language plpgsql as $body$
 declare s sched.class_sessions;
 begin
 select * into strict s from sched.class_sessions where id=new.class_session_id;
 perform 1 from sched.class_sessions x join sched.native_advanced_offer_cohort a on a.session_id=x.id where a.starts_at=s.start_at and a.instructor_id=s.lead_instructor_id order by x.id for update of x;
 if not sched.native_advanced_interval_ready(s.id,s.course_id,s.lead_instructor_id,s.location_id,s.start_at,s.consumption_start_at,s.consumption_end_at) then raise exception 'session_not_available';end if;
 return new;
 end $body$;
 create trigger staff before insert on sched.registrations for each row execute function sched.guard_staff();
 insert into sched.courses values(gen_random_uuid(),'aha-pals-provider-renewal','renew',225,4);
 insert into sched.native_advanced_course_policy select '251496',c.id,'renew','test',22500,240,0,0,4,r.location_id,'B','site',true,true,true,'{"price":"yes","instruction":"yes","buffers":"yes","capacity":"yes","identity":"yes"}' from sched.courses c,sched.resources r;
 insert into sched.native_advanced_offer_cohort select gen_random_uuid(),course_id,now()+interval '5 days',t.id,p.location_id from sched.native_advanced_course_policy p,sched.people t;
 insert into sched.native_advanced_offer_cohort select gen_random_uuid(),gen_random_uuid(),starts_at,instructor_id,location_id from sched.native_advanced_offer_cohort;
 insert into sched.class_sessions select session_id,a.course_id,starts_at,a.location_id,instructor_id,'lw-'||session_id::text,'operational','landerware',225,4,r.id,'public','open','scheduled',starts_at+interval '4 hours',starts_at,starts_at+interval '4 hours' from sched.native_advanced_offer_cohort a,sched.resources r;
 insert into sched.native_advanced_instructor_scopes select course_number,id,'test','{cal}',true,'verified' from sched.native_advanced_course_policy,sched.people;
 insert into sched.instructor_qualifications select instructor_id,course_id,'active',now()+interval '6 days' from sched.native_advanced_offer_cohort;
 insert into sched.landerware_registration_catalog values('251496',true,22500,'usd');
 insert into sched.landerware_registration_profiles values('renew','aha-pals-provider-renewal',true,'native_public_checkout')""")
 external=c.execute('select external_class_id from sched.class_sessions where course_id in (select id from sched.courses)').fetchone()[0]
def compete(staff):
 try:
  with conn() as c:
   barrier.wait(timeout=5)
   if staff:c.execute("insert into sched.registrations select id,'registered' from sched.class_sessions where external_class_id<>%s",(external,))
   else:
    assert c.execute("select sched.reserve_native_advanced_checkout_order(gen_random_uuid()::text,'renew',1,'',%s,'{}','[]','{}',22500)",(external,)).fetchone()[0]['reserved']
  return True
 except pg.errors.RaiseException as ex:
  assert ex.diag.message_primary=='session_not_available'
  return False
with cf.ThreadPoolExecutor(2) as ex:
 for i in range(16):
  barrier=threading.Barrier(2)
  with conn() as c:c.execute('truncate sched.registrations,sched.landerware_public_orders')
  assert sum(ex.map(compete,[True,False]))==1
  with conn() as c:assert c.execute('select (select count(*) from sched.registrations)+(select count(*) from sched.landerware_public_orders)').fetchone()[0]==1
print('16 guarded staff vs advanced wrapper races passed')

# Single-seat synthetic orders. The guard is fixture-only, not a production transfer implementation.
with conn() as c:
 c.execute("""truncate sched.registrations,sched.landerware_public_orders;
 alter table sched.registrations add column id uuid default gen_random_uuid();
 create function sched.guard_count() returns trigger language plpgsql as $body$
 declare n int; lim int; skip_id uuid;
 begin
 if tg_table_name='registrations' then
  if new.status='cancelled' then return new; end if;
  skip_id:=new.id;
 end if;
 select max_students into strict lim from sched.class_sessions where id=new.class_session_id for update;
 select count(*) into n from sched.registrations where class_session_id=new.class_session_id and status<>'cancelled' and id is distinct from skip_id;
 select n+count(*) into n from sched.landerware_public_orders where class_session_id=new.class_session_id and status='pending';
 if n>=lim then raise exception 'capacity_exceeded'; end if;
 return new;
 end $body$;
 create trigger zz_count before insert or update on sched.registrations for each row execute function sched.guard_count();
 create trigger zz_order before insert on sched.landerware_public_orders for each row execute function sched.guard_count();
 create trigger reactivate before update on sched.registrations for each row when (new.status='registered') execute function sched.guard_staff();
 """)
def last_seat(staff):
 try:
  with conn() as c:
   barrier.wait(timeout=5)
   if staff:
    assert c.execute("update sched.registrations set class_session_id=(select id from sched.class_sessions where external_class_id=%s),status='registered' where status='cancelled'",(external,)).rowcount==1
   else:
    assert c.execute("select sched.reserve_native_advanced_checkout_order(gen_random_uuid()::text,'renew',1,'',%s,'{}','[]','{}',22500)",(external,)).fetchone()[0]['reserved']
  return True
 except pg.errors.RaiseException as err:
  assert err.diag.message_primary=='capacity_exceeded'
  return False
with cf.ThreadPoolExecutor(2) as ex:
 for i in range(16):
  barrier=threading.Barrier(2)
  with conn() as c:
   c.execute('truncate sched.registrations,sched.landerware_public_orders')
   c.execute("insert into sched.registrations(class_session_id,status) select id,'cancelled' from sched.class_sessions where external_class_id<>%s",(external,))
   c.execute("insert into sched.registrations(class_session_id,status) select id,'registered' from sched.class_sessions,generate_series(1,3) where external_class_id=%s",(external,))
  assert sum(ex.map(last_seat,[True,False]))==1
  with conn() as c:
   assert c.execute("select (select count(*) from sched.registrations where status='registered')+(select count(*) from sched.landerware_public_orders where status='pending')").fetchone()[0]==4
print('16 single-seat reservation vs staff reactivation races passed')

# Use actual seat-state SQL with synthetic authority and roster data.
with conn() as c:
 c.execute(r"""create schema occup;
 create table occup.class_sessions(id uuid,max_students integer,external_class_id text,registration_backend text,record_scope text,external_reconciliation jsonb);
 create table occup.landerware_public_session_inventory(external_class_id text,capacity int);
 create table occup.registrations(class_session_id uuid,status text,external_registration_id text,registration_source text,external_checkout_url text,external_checkout_state text,external_checkout_started_at timestamptz,external_reconciled_at timestamptz,external_reconciliation_evidence jsonb);
 create table occup.landerware_public_orders(id uuid,class_session_id uuid,status text,hold_expires_at timestamptz,payment_evidence jsonb);
 create table occup.landerware_public_order_students(order_id uuid);
 create function occup.native_session_authority_state(uuid) returns jsonb language sql as $$select '{"capacityCeiling":4,"unreconciledReserved":0,"version":"fixture","revision":1}'::jsonb$$;
 CREATE OR REPLACE FUNCTION occup.landerware_public_seat_state(p_session_id uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO ''
AS $function$
declare s occup.class_sessions; v_registered integer; v_holds integer; v_external integer:=0; v_native integer;
  proof jsonb; observed timestamptz; v_capacity integer; authority jsonb; v_reserved integer:=0;
begin
  select * into s from occup.class_sessions where id=p_session_id;
  if s.id is null then raise exception 'session_not_open'; end if;
  -- Honor a stricter existing published inventory limit as well as the canonical
  -- physical class limit. Never increase an established seat limit at checkout.
  select least(s.max_students,coalesce((select i.capacity from occup.landerware_public_session_inventory i where i.external_class_id=s.external_class_id),s.max_students)) into v_capacity;
  if v_capacity is null or v_capacity<1 then raise exception 'unverified_capacity'; end if;
  select count(*) into v_registered from occup.registrations where class_session_id=s.id and status in ('registered','confirmed','completed','active');
  authority:=occup.native_session_authority_state(s.id);
  if authority is not null then
    v_capacity:=least(v_capacity,(authority->>'capacityCeiling')::integer);
    v_reserved:=(authority->>'unreconciledReserved')::integer;
    select count(*) into v_external from occup.registrations r where r.class_session_id=s.id
      and r.status in ('registered','confirmed','completed','active')
      and ((r.external_registration_id is not null and not coalesce(
        s.registration_backend='landerware' and s.record_scope='operational'
        and (s.external_class_id is null or s.external_class_id ~ '^lw-[0-9a-f-]{36}$')
        and r.registration_source='gmail_class_request'
        and r.external_registration_id ~ '^gmail:[a-f0-9]{12,32}$'
        and r.external_checkout_url is null and r.external_checkout_state is null
        and r.external_checkout_started_at is null and r.external_reconciled_at is null
        and coalesce(r.external_reconciliation_evidence,'{}'::jsonb)='{}'::jsonb,
        false)) or r.registration_source in ('enrollware','enrollware_history','enrollware_reconciled','gmail_enrollware','enrollware_owner_reconciliation'));
  -- Sessions without an explicit native cutover retain the existing gate.
  elsif s.registration_backend='enrollware' or s.external_class_id ~ '^\d+$'
    or exists(select 1 from occup.registrations r where r.class_session_id=s.id
      and r.status in ('registered','confirmed','completed','active')
      and ((r.external_registration_id is not null and not coalesce(
        s.registration_backend='landerware' and s.record_scope='operational'
        and (s.external_class_id is null or s.external_class_id ~ '^lw-[0-9a-f-]{36}$')
        and r.registration_source='gmail_class_request'
        and r.external_registration_id ~ '^gmail:[a-f0-9]{12,32}$'
        and r.external_checkout_url is null and r.external_checkout_state is null
        and r.external_checkout_started_at is null and r.external_reconciled_at is null
        and coalesce(r.external_reconciliation_evidence,'{}'::jsonb)='{}'::jsonb,
        false)) or r.registration_source in ('enrollware','enrollware_history','enrollware_reconciled','gmail_enrollware','enrollware_owner_reconciliation'))) then
    proof:=coalesce(s.external_reconciliation,'{}'::jsonb);
    observed:=nullif(proof->>'source_observed_at','')::timestamptz;
    if coalesce((proof->>'complete')::boolean,false) is not true or observed is null or observed<now()-interval '1 hour' or observed>now()+interval '5 minutes'
      or jsonb_typeof(proof->'active_external_registration_ids') is distinct from 'array' then raise exception 'external_reconciliation_required'; end if;
    v_external:=jsonb_array_length(proof->'active_external_registration_ids');
    if v_external is distinct from (proof->>'active_registration_count')::integer
      or v_external<>(select count(distinct value) from jsonb_array_elements_text(proof->'active_external_registration_ids')) then raise exception 'external_reconciliation_required'; end if;
    -- Every external seat must be reconciled to the operational roster exactly once.
    if v_external<>(select count(*) from occup.registrations r where r.class_session_id=s.id and r.status in ('registered','confirmed','completed','active') and proof->'active_external_registration_ids' ? r.external_registration_id)
      or exists(select 1 from occup.registrations r where r.class_session_id=s.id and r.status in ('registered','confirmed','completed','active')
        and ((r.external_registration_id is not null and not coalesce(
        s.registration_backend='landerware' and s.record_scope='operational'
        and (s.external_class_id is null or s.external_class_id ~ '^lw-[0-9a-f-]{36}$')
        and r.registration_source='gmail_class_request'
        and r.external_registration_id ~ '^gmail:[a-f0-9]{12,32}$'
        and r.external_checkout_url is null and r.external_checkout_state is null
        and r.external_checkout_started_at is null and r.external_reconciled_at is null
        and coalesce(r.external_reconciliation_evidence,'{}'::jsonb)='{}'::jsonb,
        false)) or r.registration_source in ('enrollware','enrollware_history','enrollware_reconciled','gmail_enrollware','enrollware_owner_reconciliation'))
        and not coalesce(proof->'active_external_registration_ids' ? r.external_registration_id,false)) then raise exception 'external_reconciliation_required'; end if;
  end if;
  v_native:=v_registered-v_external;
  select count(*) into v_holds from occup.landerware_public_order_students st join occup.landerware_public_orders o on o.id=st.order_id
    where o.class_session_id=s.id and o.status in ('held','checkout_open') and (o.hold_expires_at>now() or (o.payment_evidence->>'payment_status'='paid' and o.payment_evidence->>'seat_hold_protected'='true'));
  -- Never let a finalizer add its own hold to a clamped zero and conceal a deficit.
  if authority is not null and v_registered+v_holds+v_reserved>v_capacity then raise exception 'native_occupancy_conflict'; end if;
  return jsonb_build_object('capacity',v_capacity,'registered',v_registered,'externallyRegistered',v_external,'nativeRegistered',v_native,'holds',v_holds,'remaining',greatest(v_capacity-v_registered-v_holds-v_reserved,0))
    ||case when authority is null then '{}'::jsonb else jsonb_build_object('registrationAuthority',authority->>'version','authorityRevision',authority->'revision','unreconciledReserved',v_reserved) end;
end $function$
;
 insert into occup.class_sessions values(gen_random_uuid(),4,'test','landerware','operational',null);
 insert into occup.landerware_public_orders select gen_random_uuid(),id,'held',now()+interval '20 minutes','{}' from occup.class_sessions;
 """)
 def seats():
  return c.execute('select occup.landerware_public_seat_state(id) from occup.class_sessions').fetchone()[0]
 for qty in range(1,5):
  with c.transaction(force_rollback=True):
   c.execute('insert into occup.landerware_public_order_students select id from occup.landerware_public_orders,generate_series(1,%s)',(qty,))
   assert seats()['remaining']==4-qty and seats()['holds']==qty
   c.execute("update occup.landerware_public_orders set status='checkout_open'")
   assert seats()['holds']==qty
   with c.transaction(force_rollback=True):
    c.execute("insert into occup.landerware_public_session_inventory values ('test',3)")
    if qty<4:assert seats()['remaining']==3-qty
    else:
     try:
      with c.transaction():seats()
     except pg.errors.RaiseException as e:assert e.diag.message_primary=='native_occupancy_conflict'
     else:raise AssertionError('capacity deficit hidden')
   c.execute("update occup.landerware_public_orders set hold_expires_at=now()-interval '1 minute'")
   # Characterize current behavior, not permission to release an unresolved remote payment.
   assert seats()['holds']==0
   c.execute("""update occup.landerware_public_orders set payment_evidence='{"payment_status":"paid","seat_hold_protected":true}'""")
   assert seats()['holds']==qty
   c.execute("update occup.landerware_public_orders set status='paid';insert into occup.registrations(class_session_id,status) select class_session_id,'confirmed' from occup.landerware_public_orders join occup.landerware_public_order_students on id=order_id")
   assert seats()['registered']==qty and seats()['holds']==0 and seats()['remaining']==4-qty
print('24 live-definition seat accounting checks passed in isolated fixtures')

# Candidate advanced-only retention. Terminal states here simulate independently reconciled outcomes.
with conn() as c:
 c.execute(r"""create table occup.native_advanced_offer_cohort(session_id uuid primary key);
 alter table occup.landerware_public_order_students add column id uuid default gen_random_uuid(), add column registration_id uuid;
 create table occup.product_inventory_units(product_id uuid,public_order_student_id uuid,public_order_payment_observed boolean,status text,reserved_for_registration_id uuid,exposed_at timestamptz,fulfilled_at timestamptz,public_order_hold_expires_at timestamptz,reserved_at timestamptz,updated_at timestamptz);
 CREATE OR REPLACE FUNCTION occup.landerware_public_seat_state(p_session_id uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO ''
AS $function$
declare s occup.class_sessions; v_registered integer; v_holds integer; v_external integer:=0; v_native integer;
  proof jsonb; observed timestamptz; v_capacity integer; authority jsonb; v_reserved integer:=0;
begin
  select * into s from occup.class_sessions where id=p_session_id;
  if s.id is null then raise exception 'session_not_open'; end if;
  -- Honor a stricter existing published inventory limit as well as the canonical
  -- physical class limit. Never increase an established seat limit at checkout.
  select least(s.max_students,coalesce((select i.capacity from occup.landerware_public_session_inventory i where i.external_class_id=s.external_class_id),s.max_students)) into v_capacity;
  if v_capacity is null or v_capacity<1 then raise exception 'unverified_capacity'; end if;
  select count(*) into v_registered from occup.registrations where class_session_id=s.id and status in ('registered','confirmed','completed','active');
  authority:=occup.native_session_authority_state(s.id);
  if authority is not null then
    v_capacity:=least(v_capacity,(authority->>'capacityCeiling')::integer);
    v_reserved:=(authority->>'unreconciledReserved')::integer;
    select count(*) into v_external from occup.registrations r where r.class_session_id=s.id
      and r.status in ('registered','confirmed','completed','active')
      and ((r.external_registration_id is not null and not coalesce(
        s.registration_backend='landerware' and s.record_scope='operational'
        and (s.external_class_id is null or s.external_class_id ~ '^lw-[0-9a-f-]{36}$')
        and r.registration_source='gmail_class_request'
        and r.external_registration_id ~ '^gmail:[a-f0-9]{12,32}$'
        and r.external_checkout_url is null and r.external_checkout_state is null
        and r.external_checkout_started_at is null and r.external_reconciled_at is null
        and coalesce(r.external_reconciliation_evidence,'{}'::jsonb)='{}'::jsonb,
        false)) or r.registration_source in ('enrollware','enrollware_history','enrollware_reconciled','gmail_enrollware','enrollware_owner_reconciliation'));
  -- Sessions without an explicit native cutover retain the existing gate.
  elsif s.registration_backend='enrollware' or s.external_class_id ~ '^\d+$'
    or exists(select 1 from occup.registrations r where r.class_session_id=s.id
      and r.status in ('registered','confirmed','completed','active')
      and ((r.external_registration_id is not null and not coalesce(
        s.registration_backend='landerware' and s.record_scope='operational'
        and (s.external_class_id is null or s.external_class_id ~ '^lw-[0-9a-f-]{36}$')
        and r.registration_source='gmail_class_request'
        and r.external_registration_id ~ '^gmail:[a-f0-9]{12,32}$'
        and r.external_checkout_url is null and r.external_checkout_state is null
        and r.external_checkout_started_at is null and r.external_reconciled_at is null
        and coalesce(r.external_reconciliation_evidence,'{}'::jsonb)='{}'::jsonb,
        false)) or r.registration_source in ('enrollware','enrollware_history','enrollware_reconciled','gmail_enrollware','enrollware_owner_reconciliation'))) then
    proof:=coalesce(s.external_reconciliation,'{}'::jsonb);
    observed:=nullif(proof->>'source_observed_at','')::timestamptz;
    if coalesce((proof->>'complete')::boolean,false) is not true or observed is null or observed<now()-interval '1 hour' or observed>now()+interval '5 minutes'
      or jsonb_typeof(proof->'active_external_registration_ids') is distinct from 'array' then raise exception 'external_reconciliation_required'; end if;
    v_external:=jsonb_array_length(proof->'active_external_registration_ids');
    if v_external is distinct from (proof->>'active_registration_count')::integer
      or v_external<>(select count(distinct value) from jsonb_array_elements_text(proof->'active_external_registration_ids')) then raise exception 'external_reconciliation_required'; end if;
    -- Every external seat must be reconciled to the operational roster exactly once.
    if v_external<>(select count(*) from occup.registrations r where r.class_session_id=s.id and r.status in ('registered','confirmed','completed','active') and proof->'active_external_registration_ids' ? r.external_registration_id)
      or exists(select 1 from occup.registrations r where r.class_session_id=s.id and r.status in ('registered','confirmed','completed','active')
        and ((r.external_registration_id is not null and not coalesce(
        s.registration_backend='landerware' and s.record_scope='operational'
        and (s.external_class_id is null or s.external_class_id ~ '^lw-[0-9a-f-]{36}$')
        and r.registration_source='gmail_class_request'
        and r.external_registration_id ~ '^gmail:[a-f0-9]{12,32}$'
        and r.external_checkout_url is null and r.external_checkout_state is null
        and r.external_checkout_started_at is null and r.external_reconciled_at is null
        and coalesce(r.external_reconciliation_evidence,'{}'::jsonb)='{}'::jsonb,
        false)) or r.registration_source in ('enrollware','enrollware_history','enrollware_reconciled','gmail_enrollware','enrollware_owner_reconciliation'))
        and not coalesce(proof->'active_external_registration_ids' ? r.external_registration_id,false)) then raise exception 'external_reconciliation_required'; end if;
  end if;
  v_native:=v_registered-v_external;
  select count(*) into v_holds from occup.landerware_public_order_students st join occup.landerware_public_orders o on o.id=st.order_id
    where o.class_session_id=s.id and o.status in ('held','checkout_open') and (exists(select 1 from occup.native_advanced_offer_cohort c where c.session_id=s.id) or o.hold_expires_at>now() or (o.payment_evidence->>'payment_status'='paid' and o.payment_evidence->>'seat_hold_protected'='true'));
  -- Never let a finalizer add its own hold to a clamped zero and conceal a deficit.
  if authority is not null and v_registered+v_holds+v_reserved>v_capacity then raise exception 'native_occupancy_conflict'; end if;
  return jsonb_build_object('capacity',v_capacity,'registered',v_registered,'externallyRegistered',v_external,'nativeRegistered',v_native,'holds',v_holds,'remaining',greatest(v_capacity-v_registered-v_holds-v_reserved,0))
    ||case when authority is null then '{}'::jsonb else jsonb_build_object('registrationAuthority',authority->>'version','authorityRevision',authority->'revision','unreconciledReserved',v_reserved) end;
end $function$
;
 CREATE OR REPLACE FUNCTION occup.landerware_release_expired_public_inventory(p_product_id uuid)
 RETURNS void
 LANGUAGE sql
 SET search_path TO ''
AS $function$
 update occup.product_inventory_units u set status='available',public_order_student_id=null,
  public_order_hold_expires_at=null,reserved_at=null,updated_at=now()
 from occup.landerware_public_order_students st,occup.landerware_public_orders o
 where u.product_id=p_product_id and not u.public_order_payment_observed and u.public_order_student_id=st.id and st.order_id=o.id
  and st.registration_id is null and o.status<>'paid' and o.payment_evidence->>'payment_status' is distinct from 'paid'
  and (o.status in ('expired','cancelled') or (o.hold_expires_at<=now() and not exists(select 1 from occup.native_advanced_offer_cohort c where c.session_id=o.class_session_id)))
  and u.status='reserved' and u.reserved_for_registration_id is null
  and u.exposed_at is null and u.fulfilled_at is null;
$function$
;
 update occup.landerware_public_orders set hold_expires_at=now()-interval '1 hour';
 insert into occup.landerware_public_order_students(order_id) select id from occup.landerware_public_orders,generate_series(1,3);
 insert into occup.product_inventory_units(product_id,public_order_student_id,public_order_payment_observed,status) select '00000000-0000-0000-0000-000000000001',id,false,'reserved' from occup.landerware_public_order_students;
 """)
 for advanced in [False,True]:
  for status in ['held','checkout_open','expired','cancelled']:
   for paid in [False,True]:
    with c.transaction(force_rollback=True):
     if advanced:c.execute('insert into occup.native_advanced_offer_cohort select id from occup.class_sessions')
     c.execute("update occup.landerware_public_orders set status=%s,payment_evidence=jsonb_build_object('payment_status',%s::text,'seat_hold_protected',%s::boolean)",(status,'paid' if paid else 'unpaid',paid))
     c.execute("select occup.landerware_release_expired_public_inventory('00000000-0000-0000-0000-000000000001')")
     locked=(advanced or paid) and status in ('held','checkout_open')
     assert seats()['holds']==(3 if locked else 0)
     assert c.execute("select count(*) from occup.product_inventory_units where status='reserved'").fetchone()[0]==(3 if paid or locked else 0)
print('32 advanced vs ordinary expiry and stock assertions passed')

# Unsigned synthetic input tests the database boundary, not Stripe delivery.
from psycopg.types.json import Jsonb
with conn() as c:
 c.execute("""alter table occup.class_sessions add column status text default 'scheduled', add column registration_status text default 'open',add column start_at timestamptz default now()+interval '4 days';
 alter table occup.landerware_public_orders add column stripe_checkout_session_id text default 'cs_test_example',add column stripe_payment_intent_id text, add column total integer default 67500,add column currency text default 'usd',add column updated_at timestamptz;
 insert into occup.native_advanced_offer_cohort select id from occup.class_sessions;
 CREATE OR REPLACE FUNCTION occup.native_checkout_record_payment(p_order_id uuid, p_stripe_payment_intent_id text, p_evidence jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO ''
AS $function$
declare o occup.landerware_public_orders; s occup.class_sessions; protect boolean;
begin
 select * into o from occup.landerware_public_orders where id=p_order_id;
 if o.id is null then raise exception 'order_not_found'; end if;
 select * into s from occup.class_sessions where id=o.class_session_id for update;
 select * into o from occup.landerware_public_orders where id=p_order_id for update;
 if s.id is null or o.class_session_id is distinct from s.id then raise exception 'session_binding_changed'; end if;
 if exists(select 1 from occup.native_advanced_offer_cohort ac where ac.session_id=s.id)
 and (p_evidence->>'payment_intent' is distinct from p_stripe_payment_intent_id or p_evidence->>'status' is distinct from 'complete' or p_stripe_payment_intent_id !~ '^pi_[a-zA-Z0-9]+$') then raise exception 'payment_evidence_mismatch'; end if;
 if p_evidence->>'payment_status' is distinct from 'paid' or p_evidence->>'mode' is distinct from 'payment'
  or p_evidence->>'id' is distinct from o.stripe_checkout_session_id or o.stripe_checkout_session_id is null
  or p_evidence->'metadata'->>'landerware_order_id' is distinct from o.id::text
  or (p_evidence->>'amount_total')::integer is distinct from o.total or p_evidence->>'currency' is distinct from o.currency
  or nullif(p_stripe_payment_intent_id,'') is null or p_stripe_payment_intent_id not like 'pi_%'
  or (o.stripe_payment_intent_id is not null and o.stripe_payment_intent_id is distinct from p_stripe_payment_intent_id)
 then raise exception 'payment_evidence_mismatch'; end if;
 if o.status='refunded' then return jsonb_build_object('recorded',false,'status','refunded','idempotentReplay',true); end if;
 if o.payment_evidence->>'payment_status'='paid' then return jsonb_build_object('recorded',true,'idempotentReplay',true); end if;
 protect:=o.status in ('held','checkout_open') and (o.hold_expires_at>now() or exists(select 1 from occup.native_advanced_offer_cohort ac where ac.session_id=o.class_session_id)) and s.status in ('scheduled','active') and s.registration_status='open' and s.start_at>now();
 update occup.product_inventory_units u set public_order_payment_observed=true,updated_at=now()
 from occup.landerware_public_order_students st where st.order_id=o.id and u.public_order_student_id=st.id and u.status='reserved';
 update occup.landerware_public_orders set payment_evidence=p_evidence||jsonb_build_object('seat_hold_protected',coalesce(protect,false)),
 stripe_payment_intent_id=p_stripe_payment_intent_id,updated_at=now() where id=o.id;
 return jsonb_build_object('recorded',true,'idempotentReplay',false);
end $function$
;
 """)
 oid=c.execute('select id from occup.landerware_public_orders').fetchone()[0]
 payload=dict(id='cs_test_example',mode='payment',status='complete',payment_status='paid',payment_intent='pi_test001',amount_total=67500,currency='usd',metadata=dict(landerware_order_id=str(oid)),livemode=False)
 def record(ev):
  return c.execute("select occup.native_checkout_record_payment(%s,'pi_test001',%s)",(oid,Jsonb(ev))).fetchone()[0]
 for bad in [dict(id='other'),dict(mode='setup'),dict(status='open'),dict(status=None),dict(payment_status='unpaid'),dict(payment_intent='pi_other'),dict(payment_intent=None),dict(amount_total=22500),dict(currency='eur'),dict(metadata={})]:
  try:
   with c.transaction():record(payload|bad)
  except pg.errors.RaiseException as ex:assert ex.diag.message_primary=='payment_evidence_mismatch'
  else:raise AssertionError('mismatch accepted')
  assert not c.execute('select bool_or(public_order_payment_observed) from occup.product_inventory_units').fetchone()[0]
 assert record(payload)==dict(recorded=True,idempotentReplay=False)
 assert record(payload)==dict(recorded=True,idempotentReplay=True)
 assert c.execute("select count(*) from occup.product_inventory_units where public_order_payment_observed").fetchone()[0]==3
 assert c.execute("select payment_evidence->>'seat_hold_protected' from occup.landerware_public_orders").fetchone()[0]=='true'
 assert seats()['holds']==3
print('25 synthetic advanced payment recording checks passed')

# Exercise finalization without any message transport. Interval truth table tested separately.
with conn() as c:
 c.execute(r"""alter table occup.class_sessions add column course_id uuid default gen_random_uuid(), add column location_id uuid default gen_random_uuid(),add column lead_instructor_id uuid default gen_random_uuid(), add column consumption_start_at timestamptz, add column consumption_end_at timestamptz;
 alter table occup.landerware_public_orders add column checkout_runtime_version text default 'native-v1', add column registration_profile_snapshot jsonb default '{"inputs":[{},{},{}]}', add column course_id text default '251496',add column reconciliation_error text,add column paid_at timestamptz;
 alter table occup.landerware_public_order_students add column email text, add column first_name text default 'Synthetic',add column last_name text default 'Fixture',add column phone text,add column selected_options jsonb default '{}',add column selected_addons jsonb default '[]';
 update occup.landerware_public_order_students set email=id::text||'@example.invalid';
 alter table occup.product_inventory_units add column id uuid default gen_random_uuid();
 alter table occup.registrations add column id uuid default gen_random_uuid(),add column customer_id uuid,add column optional_survey jsonb,add column native_checkout_profile_snapshot jsonb;
 create table occup.customers(id uuid primary key default gen_random_uuid(),first_name text,last_name text,email text unique,phone text,updated_at timestamptz);
 create table occup.courses(id uuid,name text);
 insert into occup.courses select course_id,'Test PALS' from occup.class_sessions;
 create table occup.locations(id uuid,name text,address_line1 text,address_line2 text,city text,state text,postal_code text);
 create table occup.landerware_messages(template_key text,recipient text,subject text,body_text text,delivery_provider text,delivery_status text,idempotency_key text unique);
 create table occup.native_checkout_upload_intents(id uuid,public_order_student_id uuid,state text);
 create function occup.native_checkout_record_received(uuid,uuid) returns boolean language sql as $$ select false $$;
 create table occup.avail(ok bool);
 insert into occup.avail values(true);
 create function occup.native_advanced_interval_ready(uuid,uuid,uuid,uuid,timestamptz,timestamptz,timestamptz) returns boolean language sql as $$select ok from occup.avail$$;
 CREATE OR REPLACE FUNCTION occup.native_checkout_finalize_order(p_order_id uuid, p_stripe_payment_intent_id text, p_evidence jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO ''
AS $function$
declare o occup.landerware_public_orders; s occup.class_sessions; st occup.landerware_public_order_students; person occup.customers;
 reg occup.registrations; seats jsonb; v_needed integer; v_own_hold integer:=0; v_result jsonb; v_name text; v_location text; v_error text;
begin
 -- Same session row lock as seat allocation. Avoid order/session lock inversion.
 select * into o from occup.landerware_public_orders where id=p_order_id;
 if o.id is null then raise exception 'order_not_found'; end if;
 if o.checkout_runtime_version<>'native-v1' then raise exception 'unsupported_order_version'; end if;
 select * into s from occup.class_sessions where id=o.class_session_id for update;
 select * into o from occup.landerware_public_orders where id=p_order_id for update;
 if s.id is null or o.class_session_id is distinct from s.id then raise exception 'session_binding_changed'; end if;
 if exists(select 1 from occup.native_advanced_offer_cohort ac where ac.session_id=s.id)
 and (p_evidence->>'payment_intent' is distinct from p_stripe_payment_intent_id or p_evidence->>'status' is distinct from 'complete' or p_stripe_payment_intent_id !~ '^pi_[a-zA-Z0-9]+$') then raise exception 'payment_evidence_mismatch'; end if;
 if p_evidence->>'payment_status' is distinct from 'paid' or p_evidence->>'mode' is distinct from 'payment'
   or p_evidence->>'id' is distinct from o.stripe_checkout_session_id or o.stripe_checkout_session_id is null
   or p_evidence->'metadata'->>'landerware_order_id' is distinct from o.id::text
   or (p_evidence->>'amount_total')::integer is distinct from o.total or p_evidence->>'currency' is distinct from o.currency
   or nullif(p_stripe_payment_intent_id,'') is null or p_stripe_payment_intent_id not like 'pi_%'
   or (o.stripe_payment_intent_id is not null and o.stripe_payment_intent_id is distinct from p_stripe_payment_intent_id) then raise exception 'payment_evidence_mismatch'; end if;
 if o.status='refunded' then return jsonb_build_object('orderId',o.id,'status','refunded','idempotentReplay',true); end if;
 if o.status='paid' then return jsonb_build_object('orderId',o.id,'status','paid','idempotentReplay',true); end if;
 if exists(select 1 from occup.native_advanced_offer_cohort ac where ac.session_id=s.id) and
 (o.status not in ('held','checkout_open') or occup.native_advanced_interval_ready(s.id,s.course_id,s.lead_instructor_id,s.location_id,s.start_at,s.consumption_start_at,s.consumption_end_at) is not true)
 then v_error:='advanced_recheck_required'; end if;
 if o.status='cancelled' then v_error:='order_cancelled'; end if;
 select count(*) into v_needed from occup.landerware_public_order_students where order_id=o.id;
 if s.id is null or s.status not in ('scheduled','active') or s.registration_status<>'open' or s.start_at<=now() then v_error:='session_not_open';
 else
   begin seats:=occup.landerware_public_seat_state(s.id); exception when others then
    v_error:=case when sqlerrm in ('native_occupancy_conflict','native_authority_identity_changed','native_authority_disabled') then sqlerrm else 'external_reconciliation_required' end; end;
 end if;
 if o.status in ('held','checkout_open') and ((o.hold_expires_at>now() or exists(select 1 from occup.native_advanced_offer_cohort ac where ac.session_id=o.class_session_id)) or (o.payment_evidence->>'payment_status'='paid' and o.payment_evidence->>'seat_hold_protected'='true')) then v_own_hold:=v_needed; end if;
 if v_error is null and (seats->>'remaining')::integer+v_own_hold<v_needed then v_error:='paid_seat_unavailable'; end if;
 -- Late paid events may recover expired holds only after a fresh seat check.
 if v_error is null and exists(select 1 from occup.landerware_public_order_students os join occup.customers p on lower(trim(p.email))=os.email join occup.registrations r on r.customer_id=p.id and r.class_session_id=s.id where os.order_id=o.id and r.status in ('registered','confirmed','completed','active')) then v_error:='duplicate_paid_registration'; end if;
 if v_error is null and exists(select 1 from occup.landerware_public_order_students os join occup.customers p on lower(trim(p.email))=os.email where os.order_id=o.id and (lower(trim(p.first_name))<>lower(os.first_name) or lower(trim(p.last_name))<>lower(os.last_name))) then v_error:='identity_review_required'; end if;
 if v_error is null then
   perform 1 from occup.product_inventory_units u join occup.landerware_public_order_students os on os.id=u.public_order_student_id where os.order_id=o.id order by u.id for update of u;
   if exists(select 1 from occup.landerware_public_order_students os cross join lateral jsonb_array_elements(os.selected_addons) a
     where os.order_id=o.id and a->>'inventory_required'='true' and not exists(
      select 1 from occup.product_inventory_units u where u.public_order_student_id=os.id
       and u.product_id=(a->>'product_id')::uuid and u.status='reserved'
       and u.reserved_for_registration_id is null and u.exposed_at is null and u.fulfilled_at is null))
   then v_error:='paid_inventory_unavailable'; end if;
 end if;
 if v_error is not null then
   -- native_authority_paid_review_v1
   update occup.landerware_public_orders set status=case
     when o.payment_evidence->>'payment_status'='paid' and o.payment_evidence->>'seat_hold_protected'='true' then status
     when status in ('held','checkout_open') and exists(select 1 from occup.native_advanced_offer_cohort ac where ac.session_id=s.id) then status
     when status in ('held','checkout_open') then 'expired' else status end,
     payment_evidence=p_evidence||jsonb_build_object('seat_hold_protected',coalesce(o.payment_evidence->>'payment_status'='paid' and o.payment_evidence->>'seat_hold_protected'='true',false)),
     reconciliation_error=v_error,updated_at=now() where id=o.id;
   return jsonb_build_object('orderId',o.id,'status','payment_review','reason',v_error);
 end if;
 select name into v_name from occup.courses where id=s.course_id;
 select concat_ws(E'\n',name,nullif(concat_ws(', ',nullif(address_line1,''),nullif(address_line2,''),nullif(city,''),nullif(state,''),nullif(postal_code,'')),'')) into v_location from occup.locations where id=s.location_id;
 -- Deterministic identity lock ordering also protects concurrent different classes.
 for st in select * from occup.landerware_public_order_students where order_id=o.id order by email loop
   perform pg_advisory_xact_lock(hashtextextended('public-person|'||st.email,0));
   select * into person from occup.customers where lower(trim(email))=st.email order by updated_at desc,id limit 1 for update;
   if person.id is null then
     insert into occup.customers(first_name,last_name,email,phone) values(st.first_name,st.last_name,st.email,st.phone) returning * into person;
   elsif lower(trim(person.first_name))<>lower(st.first_name) or lower(trim(person.last_name))<>lower(st.last_name) then
     raise exception 'identity_review_required';
   end if;
   insert into occup.registrations(customer_id,class_session_id,status,registration_source,optional_survey)
   values(person.id,s.id,'registered','landerware_native_checkout',jsonb_build_object('publicOrderId',o.id,'stripePaymentIntentId',p_stripe_payment_intent_id,'learningPath',st.selected_options->>'learningPath','skillsContext',st.selected_options->>'skillsContext','certificateDocumentId',st.selected_options->>'certificateDocumentId')) returning * into reg;
   update occup.landerware_public_order_students set registration_id=reg.id where id=st.id;
   if to_regclass('occup.native_checkout_upload_intents') is not null then
     update occup.registrations set native_checkout_profile_snapshot=o.registration_profile_snapshot||jsonb_build_object('inputs',jsonb_build_array(coalesce(o.registration_profile_snapshot->'inputs'->coalesce((st.selected_options->>'clientIndex')::integer,0),'{}'::jsonb))) where id=reg.id;
     perform occup.native_checkout_record_received(reg.id,i.id) from occup.native_checkout_upload_intents i where i.public_order_student_id=st.id and i.state='received';
   end if;
   update occup.product_inventory_units set reserved_for_registration_id=reg.id,public_order_hold_expires_at=null,updated_at=now() where public_order_student_id=st.id and status='reserved';
   -- Message registration_id references the older canonical model: use durable order key,
   -- not an invalid cross-model FK. Operational registration provenance is in body/key.
   insert into occup.landerware_messages(template_key,recipient,subject,body_text,delivery_provider,delivery_status,idempotency_key)
   values('retail-paid-confirmation-v3',st.email,'Registration confirmed - '||v_name,
     'Hi '||st.first_name||E',\n\nYou are registered for '||v_name||E'.\n'||to_char(s.start_at at time zone 'America/New_York','FMDay, FMMonth FMDD, YYYY')||E'\n'||to_char(s.start_at at time zone 'America/New_York','FMHH12:MI AM')||' Eastern'||E'\n'||coalesce(v_location,'Contact 910CPR to confirm your class location.')||E'\n\nPayment received. Your Stripe payment receipt is separate.\n'||
     case when o.course_id in ('209806','359474') then
       case when exists(select 1 from jsonb_array_elements(st.selected_addons) a where a->>'key'='aha_bls_provider_manual_ebook') then E'Your purchased BLS eManual will be provided separately by 910CPR.\n' else E'Have your current 2025 AHA BLS Student Manual available for class.\n' end
       else '' end||E'\nQuestions, changes or cancellation? Reply to this email or call 910-395-5193. Please include your name and class date.\n\n910CPR',
     'cloudflare','pending','public-order-paid:'||o.id||':'||st.email) on conflict(idempotency_key) do nothing;
 end loop;
 if exists(select 1 from occup.landerware_public_order_students where order_id=o.id and selected_addons<>'[]'::jsonb) then
   insert into occup.landerware_messages(template_key,recipient,subject,body_text,delivery_provider,delivery_status,idempotency_key)
   values('retail-addon-fulfillment-v2','ops@example.invalid','Paid add-ons require fulfillment - '||v_name,
     'Order '||o.id||E' is paid. Manual fulfillment required; do not auto-release codes or materials.\n'||
     (select string_agg(os.first_name||' '||os.last_name||': '||coalesce(a->>'display_name',a->>'key')||
       coalesce(' [SKU '||nullif(a->>'manufacturer_sku','')||']','')||
       case when a->>'includes_student_ebook'='true' then ' (student eBook included)' else '' end||
       case when jsonb_typeof(a->'component_skus')='array' then ' [component SKUs: '||(select string_agg(v.value,', ') from jsonb_array_elements_text(a->'component_skus') v(value))||']' else '' end,E'\n' order by os.email,a->>'key')
      from occup.landerware_public_order_students os cross join lateral jsonb_array_elements(os.selected_addons) a where os.order_id=o.id),
     'cloudflare','pending','public-order-fulfillment:'||o.id) on conflict(idempotency_key) do nothing;
 end if;
 update occup.landerware_public_orders set status='paid',paid_at=now(),stripe_payment_intent_id=p_stripe_payment_intent_id,payment_evidence=p_evidence,reconciliation_error=null,updated_at=now() where id=o.id;
 return jsonb_build_object('orderId',o.id,'status','paid','registrations',v_needed,'idempotentReplay',false);
end $function$
;
 """)
 def finish():
  return c.execute("select occup.native_checkout_finalize_order(%s,'pi_test001',%s)",(oid,Jsonb(payload))).fetchone()[0]
 for mutation in ["update occup.avail set ok=false","update occup.class_sessions set registration_status='closed'","update occup.landerware_public_orders set status='expired'","insert into occup.landerware_public_session_inventory values ('test',2)"]:
  with c.transaction(force_rollback=True):
   c.execute(mutation)
   assert finish()['status']=='payment_review'
   assert not c.execute('select count(*) from occup.registrations').fetchone()[0]
   assert not c.execute('select count(*) from occup.landerware_messages').fetchone()[0]
 assert finish()['registrations']==3
 assert finish()['idempotentReplay']
 assert seats()['registered']==3 and seats()['holds']==0
 assert c.execute('select count(distinct registration_id) from occup.landerware_public_order_students').fetchone()[0]==3
 assert c.execute('select count(distinct reserved_for_registration_id) from occup.product_inventory_units').fetchone()[0]==3
 assert c.execute("select count(distinct recipient), count(*) from occup.landerware_messages where delivery_status='pending'").fetchone()==(3,3)
print('18 simulated group finalization and replay checks passed')

# Model the advanced checkout payment-link conditional save. No provider requests.
with conn() as c:
 c.execute("create table link_trial(id int primary key, sess int, total int, expires timestamptz, status text, stripe_id text)")
 c.execute("insert into link_trial select n,1,22500,now()+interval '10 min','held',null from generate_series(1,12)n")
def save_link(n, token, gate=None):
 with conn() as c:
  if gate: gate.wait(timeout=8)
  return c.execute("""update link_trial set stripe_id=%s,status='checkout_open'
   where id=%s and sess=1 and total=22500 and expires>clock_timestamp()
   and status in ('held','checkout_open') and (stripe_id is null or stripe_id=%s)
   returning stripe_id""",(token,n,token)).fetchone()
with cf.ThreadPoolExecutor(max_workers=2) as pool:
 for n in range(1,13):
  gate=threading.Barrier(2)
  jobs=[pool.submit(save_link,n,t,gate) for t in ('cs_A','cs_B')]
  winners=[x for j in jobs if (x:=j.result())]
  assert len(winners)==1
  assert save_link(n,winners[0][0])==winners[0]
  for change in ["sess=2","total=22501","status='paid'","expires=now()-interval '1 minute'"]:
   with conn() as c:
    c.execute("update link_trial set sess=1,total=22500,status='held',expires=now()+interval '10 min',stripe_id=null where id=%s",(n,))
    c.execute("update link_trial set "+change+" where id=%s",(n,))
   assert save_link(n,'cs_stale') is None
print('12 payment-link races, 12 same-session retries and 48 stale save rejections passed')

# Isolated review only: no production migrations, IDs or price writes.
with conn() as c:
 c.execute("""create schema identity_trial;
 create table identity_trial.courses(id uuid primary key,course_key text,registration_profile_key text,enrollware_course_id text,base_price numeric);
 create table identity_trial.native_advanced_course_policy(course_id uuid primary key,course_number text,profile_key text,session_cents int);
 create function identity_trial.physical(p_course_uuid uuid) returns text language sql stable set search_path='' as $id$
 select case when c.course_key in ('aha-acls-provider-initial','aha-acls-provider-renewal','aha-pals-provider','aha-pals-provider-renewal') then
 (select p.course_number from identity_trial.native_advanced_course_policy p where p.course_id=c.id and p.profile_key=c.registration_profile_key and p.profile_key='native_advanced_'||p.course_number||'_draft'
 and p.course_number=case c.course_key when 'aha-acls-provider-initial' then '241108' when 'aha-acls-provider-renewal' then '209818' when 'aha-pals-provider' then '209805' when 'aha-pals-provider-renewal' then '251496' end)
 when c.enrollware_course_id not in ('241108','209818','209805','251496') then c.enrollware_course_id end from identity_trial.courses c where c.id=p_course_uuid
 $id$;
 create table identity_trial.catalog(course_id text primary key,unit_amount int,currency text);
 create function identity_trial.price(k uuid) returns int language sql stable set search_path='' as $p$
 select cat.unit_amount from identity_trial.courses c join identity_trial.native_advanced_course_policy p on p.course_id=c.id
 join identity_trial.catalog cat on cat.course_id=identity_trial.physical(c.id) and cat.currency='usd' and cat.unit_amount=p.session_cents
 where c.id=k and c.base_price*100=cat.unit_amount and cat.unit_amount>0
 $p$;""")
 for key,num,cents in [('aha-acls-provider-initial','241108',22500),('aha-acls-provider-renewal','209818',22500),('aha-pals-provider','209805',27500),('aha-pals-provider-renewal','251496',22500)]:
  pid='native_advanced_'+num+'_draft'
  k=c.execute("insert into identity_trial.courses values(gen_random_uuid(),%s,%s,null,null) returning id",(key,pid)).fetchone()[0]
  c.execute("insert into identity_trial.native_advanced_course_policy values(%s,%s,%s,%s)",(k,num,pid,cents))
  c.execute("insert into identity_trial.catalog values(%s,%s,'usd')",(num,cents))
  def read_trial():return c.execute("select identity_trial.physical(%s),identity_trial.price(%s)",(k,k)).fetchone()
  assert read_trial()==(num,None)
  c.execute("update identity_trial.courses set base_price=%s::numeric/100 where id=%s",(cents,k))
  assert read_trial()==(num,cents)
  for stmt,args,expected in [
   ("update identity_trial.catalog set unit_amount=%s where course_id=%s",(22500 if cents==27500 else 27500,num),(num,None)),
   ("update identity_trial.catalog set currency='cad' where course_id=%s",(num,),(num,None)),
   ("update identity_trial.courses set registration_profile_key='wrong' where id=%s",(k,),(None,None)),
   ("update identity_trial.native_advanced_course_policy set course_number='000000' where course_id=%s",(k,),(None,None)),
   ("delete from identity_trial.native_advanced_course_policy where course_id=%s",(k,),(None,None))]:
   c.execute('savepoint bad_case')
   c.execute(stmt,args)
   assert read_trial()==expected
   c.execute('rollback to bad_case')
   c.execute('release bad_case')
 for legacy,want in [('251496',None),('359474','359474'),('209809','209809')]:
  row=c.execute("insert into identity_trial.courses values(gen_random_uuid(),'historical',null,%s,null) returning id",(legacy,)).fetchone()[0]
  assert c.execute('select identity_trial.physical(%s)',(row,)).fetchone()[0]==want
print('Advanced identity and price gate: 28 course checks plus 3 legacy controls passed')
