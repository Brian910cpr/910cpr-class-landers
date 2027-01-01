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
