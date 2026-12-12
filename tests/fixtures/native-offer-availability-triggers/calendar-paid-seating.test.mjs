import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
const uuid=n=>'cce15e24-9f0a-4b00-9600-'+String(n).padStart(12,'0');
const offer=n=>'lw-offer-v2-'+String(n).padStart(64,'0');
const db=new PGlite();
await db.exec(`
create role anon;create role authenticated;create role service_role;
create table public.class_sessions(id uuid primary key,course_id uuid,start_at timestamptz,end_at timestamptz,lead_instructor_id uuid,resource_id uuid,location_id uuid,visibility text,status text,registration_status text,registration_backend text,external_class_id text,max_students integer,price integer,consumption_start_at timestamptz,consumption_end_at timestamptz);
create table public.courses(id uuid primary key,course_key text,registration_profile_key text);
insert into public.courses values ('cce15e24-9f0a-4b00-9600-000000000013','aha-bls-provider','native_bls_209806_v1');
create table public.landerware_public_orders(id uuid primary key,class_session_id uuid,status text,hold_expires_at timestamptz,paid_at timestamptz,stripe_checkout_session_id text unique,stripe_payment_intent_id text,total integer,currency text,checkout_runtime_version text,
  idempotency_key text unique,external_class_id text,course_id text,payer_email text,payer_phone text,subtotal integer,discount integer,registration_profile_snapshot jsonb);
create table public.native_checkout_generated_sessions(class_session_id uuid,state text);
create table public.landerware_public_order_students(order_id uuid, registration_id uuid, first_name text, last_name text, email text, phone text, unit_amount integer, selected_addons jsonb, discount integer, selected_options jsonb);
create table public.registrations(id uuid primary key,class_session_id uuid,status text);
create function public.landerware_public_seat_state(session_id uuid) returns jsonb language sql as $$
 select jsonb_build_object('remaining',max_students-(select count(*) from public.registrations where class_session_id=session_id))
 from public.class_sessions where id=session_id
$$;
create table public.test_receipt(id uuid primary key);
create table public.test_control(mode text);
insert into public.test_control values ('good');
`);
for(const name of ['supabase/migrations/20261202162628_native_offer_availability_triggers.sql','publication.sql','calendar-hold-first.sql','calendar-provider-lifecycle.sql','calendar-checkout-intake.sql','calendar-paid-seating.sql','calendar-native-order-projection.sql','sandbox-manual-option-snapshot.sql','sandbox-manual-option-hold.sql'])
 await db.exec(await readFile(new URL(name,import.meta.url),'utf8'));
await db.exec(`
-- Deliberately use isolated stand-ins for the canonical writer and native finalizer.
create function lw_offer_events.prepare_offer_native_order(h lw_offer_events.offer_hold) returns uuid language plpgsql as $$
begin
 insert into public.class_sessions values(h.id,(h.snapshot->>'course_id')::uuid,(h.snapshot->>'starts_at')::timestamptz,(h.snapshot->>'ends_at')::timestamptz,
   h.instructor_id,h.resource_id,(h.snapshot->>'location_id')::uuid,'public','active','open','landerware','lw-class-'||h.id,4,h.final_cents,lower(h.occupied),upper(h.occupied));
 perform lw_offer_events.project_paid_native_order(h.id,h.id);
 return h.id;
end$$;
create function public.native_checkout_finalize_order(id uuid,pi text,e jsonb) returns jsonb language plpgsql as $$
begin
 update public.landerware_public_orders o set status='paid',stripe_payment_intent_id=pi where o.id=$1;
 insert into public.test_receipt values($1);
 -- Inject a deterministic unavailable-stock signal only after partial native writes.
 if (select mode='stock_lost' from public.test_control) then
   raise exception using errcode='P7501',message='stock_unavailable_after_release';
 end if;
 if (select mode='good' from public.test_control) then
   update public.landerware_public_order_students set registration_id=gen_random_uuid() where order_id=$1;
   insert into public.registrations select registration_id,$1,'registered' from public.landerware_public_order_students where order_id=$1;
 end if;
 return '{"status":"paid"}'::jsonb;
end$$;
`);
const students=n=>Array.from({length:n},(_,i)=>({firstName:' Test '+i+' ',lastName:'Example',email:'TEST'+i+'@example.com',phone:'9105550101'}));
const claim=(n,roster,payer='PAYER@Example.com',amount=7500)=>db.query('select lw_offer_events.claim_offer_checkout_intake($1,$2,$3,$4,null,$5::jsonb)',[uuid(n),offer(n),amount,payer,JSON.stringify(roster)]);
async function publish(n){
 await db.query(`insert into lw_offer_events.bookable_offer values($1,0,$2,$3,$4,$5,$6,null,now()+interval '1 day',now()+interval '1 day 2 hour',now()+interval '1 day',now()+interval '1 day 2 hour',now()+interval '5 min',4,7500,'usd')`,[offer(n),uuid(13),uuid(14),uuid(20+n),uuid(30+n),'test-'+n]);
 await db.query(`update lw_offer_events.bookable_offer set source_revision=(select source_revision from lw_offer_events.publication) where offer_id=$1`,[offer(n)]);
 await db.exec(`update lw_offer_events.publication set published_revision=source_revision,valid_until=now()+interval '5 min'`);
}
async function setup(n,nSeats=2){
 await publish(n);
 await claim(n,students(nSeats));
 await db.query('select lw_offer_events.begin_offer_checkout($1)',[uuid(n)]);
 await db.query('select lw_offer_events.bind_offer_checkout($1,$2)',[uuid(n),'cs_test_held'+n]);
 return {id:'cs_test_held'+n,payment_intent:'pi_paid'+n,mode:'payment',status:'complete',payment_status:'paid',client_reference_id:uuid(n),amount_total:7500*nSeats,currency:'usd',metadata:{landerware_order_id:uuid(n),landerware_offer_order_id:uuid(n)}};
}
const settle=async(n,e)=>(await db.query('select lw_offer_events.apply_offer_paid($1,$2) as result',[uuid(n),e])).rows[0].result;
const count=async(table)=>(await db.query('select count(*)::integer as n from public.'+table)).rows[0].n;
test('verified paid after local expiry promotes and seats exactly once',async()=>{
 const e=await setup(1);
 await assert.rejects(db.query('select lw_offer_events.project_paid_native_order($1,$1)',[uuid(1)]),/native_projection_needs_paid_evidence/);
 assert.equal(await count('class_sessions'),0);
 assert.equal(await count('landerware_public_orders'),0);
 assert.equal(await count('landerware_public_order_students'),0);
 await db.exec("update lw_offer_events.offer_hold set expires_at=now()-interval '1 minute'");
 await assert.rejects(settle(1,{...e,amount_total:14999}),/checkout_evidence_mismatch/);
 const result=await settle(1,e);assert.equal(result.status,'paid');assert.equal(result.classSessionId,uuid(1));assert.equal(await count('registrations'),2);assert.equal(await count('test_receipt'),1);
 assert.deepEqual((await db.query('select first_name,email from public.landerware_public_order_students order by email')).rows,
 [{first_name:'Test 0',email:'test0@example.com'},{first_name:'Test 1',email:'test1@example.com'}]);
 assert.equal((await settle(1,e)).idempotentReplay,true);assert.equal(await count('test_receipt'),1);
});
test('false paid result rolls back generated class and outbox, retaining evidence for review',async()=>{
 const e=await setup(2);
 await db.exec("update public.test_control set mode='false_paid'");
 assert.equal((await settle(2,e)).status,'payment_review');
 assert.equal(await count('class_sessions'),1);assert.equal(await count('registrations'),2);assert.equal(await count('test_receipt'),1);
 const h=(await db.query('select state,payment_intent_id from lw_offer_events.offer_hold where id=$1',[uuid(2)])).rows[0];
 assert.deepEqual(h,{state:'held',payment_intent_id:'pi_paid2'});
 await db.exec("update public.test_control set mode='good'");
 assert.equal((await settle(2,e)).status,'paid');assert.equal(await count('registrations'),4);
});
test('payment reported against a released hold records review without a second class',async()=>{
 const e=await setup(3,1);
 await db.exec("update lw_offer_events.offer_hold set expires_at=now()-interval '1 minute' where checkout_id='cs_test_held3'");
 const released=(await db.query("select lw_offer_events.release_expired_offer_hold($1,$2) yes",[uuid(3),{...e,status:'expired',payment_status:'unpaid',payment_intent:null}])).rows[0].yes;
 assert.equal(released,true);
 assert.equal((await settle(3,e)).status,'payment_review');assert.equal(await count('class_sessions'),2);
 assert.equal((await db.query("select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1",[uuid(3)])).rows[0].reason,'hold_already_released');
});
test('invalid contacts, unsupported options and browser amounts cannot create a hold',async()=>{
 await publish(4);
 await assert.rejects(claim(4,[{...students(1)[0],unitAmount:1}]),/invalid_checkout_student/);
 await assert.rejects(claim(4,[{...students(1)[0],firstName:'   '}]),/invalid_checkout_student/);
 await assert.rejects(claim(4,[students(1)[0],{...students(1)[0],email:'test0@example.com'}]),/duplicate_checkout_student/);
 await assert.rejects(claim(4,students(1),'not-an-email'),/invalid_checkout_intake/);
 await assert.rejects(claim(4,students(1),'payer@example.com',1),/calendar_offer_price_changed/);
 assert.equal((await db.query('select id from lw_offer_events.offer_hold where id=$1',[uuid(4)])).rows.length,0);
});
test('same hold accepts normalized retry, rejects substituted payer and students; no public reads',async()=>{
 await publish(5);
 await claim(5,students(1));
 await claim(5,[{...students(1)[0],firstName:'Test 0',email:'test0@example.com'}],'payer@example.com');
 await assert.rejects(claim(5,students(1),'different@example.com'),/offer_intent_conflict/);
 await assert.rejects(claim(5,[{...students(1)[0],lastName:'Different'}]),/offer_intent_conflict/);
 const grants=(await db.query(`select
   has_table_privilege('anon','lw_offer_events.offer_checkout_intake','select') anon,
   has_table_privilege('authenticated','lw_offer_events.offer_checkout_intake','select') authenticated,
   has_function_privilege('anon','lw_offer_events.claim_offer_checkout_intake(uuid,text,integer,text,text,jsonb)','execute') anon_claim`)).rows[0];
 assert.deepEqual(grants,{anon:false,authenticated:false,anon_claim:false});
});
test('paid evidence cannot attach a changed canonical location',async()=>{
 const e=await setup(6,1);
 await db.exec(`create function public.test_wrong_room() returns trigger language plpgsql as $$
 begin new.location_id:='cce15e24-9f0a-4b00-9600-000000000999'; return new; end$$;
 create trigger test_wrong_room before insert on public.class_sessions for each row execute function public.test_wrong_room();`);
 assert.equal((await settle(6,e)).status,'payment_review');
 assert.equal((await db.query('select count(*)::integer n from public.class_sessions where id=$1',[uuid(6)])).rows[0].n,0);
 assert.equal((await db.query('select count(*)::integer n from public.landerware_public_orders where id=$1',[uuid(6)])).rows[0].n,0);
 await db.exec('drop trigger test_wrong_room on public.class_sessions');
});
test('changed physical capacity cannot be masked by adding back our own hold',async()=>{
 const e=await setup(7,2);
 await db.exec(`create function public.test_reduce_capacity() returns trigger language plpgsql as $$
 begin new.max_students:=1; return new; end$$;
 create trigger test_reduce_capacity before insert on public.class_sessions for each row execute function public.test_reduce_capacity();`);
 assert.equal((await settle(7,e)).status,'payment_review');
 assert.equal((await db.query('select count(*)::integer n from public.landerware_public_orders where id=$1',[uuid(7)])).rows[0].n,0);
 await db.exec('drop trigger test_reduce_capacity on public.class_sessions');
});


test('a paid draft order preserves its frozen manual book and each student price',async()=>{
 const n=77,id=uuid(n),token='cs_test_manual77';
 await publish(n);
 const roster=students(2).map(s=>({...s,firstName:s.firstName.trim(),email:s.email.toLowerCase()}));
 const option={total:16800,profileSnapshot:{offerId:offer(n),profileKey:'native_bls_209806_v1',profileVersion:1,
  inputs:roster.map(s=>({fields:{email:s.email}}))},students:[
  {unit_amount:9300,selected_options:{clientIndex:0},selected_addons:[{key:'test-book',inventory_required:false}]},
  {unit_amount:7500,selected_options:{clientIndex:1},selected_addons:[]}]};
 await db.query('select lw_offer_events.claim_sandbox_manual_option_hold($1,$2,2,7500,$3)',[id,offer(n),option]);
 await db.query('insert into lw_offer_events.offer_checkout_intake values($1,$2,null,$3,now())',[id,'payer@example.com',JSON.stringify([...roster].reverse())]);
 await db.query('select lw_offer_events.begin_offer_checkout($1)',[id]);
 await db.query('select lw_offer_events.bind_offer_checkout($1,$2)',[id,token]);
 const e={id:token,payment_intent:'pi_manual77',mode:'payment',status:'complete',payment_status:'paid',client_reference_id:id,
  amount_total:16800,currency:'usd',metadata:{landerware_order_id:id,landerware_offer_order_id:id}};
 assert.equal((await settle(n,e)).status,'payment_review');
 assert.equal((await db.query('select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1',[id])).rows[0].reason,'native_projection_option_mismatch');
 await db.query('update lw_offer_events.offer_checkout_intake set students=$2 where order_id=$1',[id,JSON.stringify(roster)]);
 assert.equal((await settle(n,e)).status,'paid');
 assert.equal((await settle(n,e)).idempotentReplay,true);
 const order=(await db.query('select total,registration_profile_snapshot from public.landerware_public_orders where id=$1',[id])).rows[0];
 assert.deepEqual(order,{total:16800,registration_profile_snapshot:option.profileSnapshot});
 assert.deepEqual((await db.query('select email,unit_amount,selected_addons,selected_options from public.landerware_public_order_students where order_id=$1 order by email',[id])).rows,
  option.students.map((s,i)=>({...s,email:roster[i].email})));
 assert.equal((await db.query('select count(*)::int n from public.registrations where class_session_id=$1',[id])).rows[0].n,2);
});


test('paid stock exception rolls back native writes and keeps one exact reconciliation record',async()=>{
 const n=78,id=uuid(n),e=await setup(n,2);
 const before=await Promise.all(['class_sessions','landerware_public_orders','landerware_public_order_students','registrations','test_receipt'].map(count));
 await db.exec("update public.test_control set mode='stock_lost'");
 try {
  await assert.rejects(settle(n,{...e,amount_total:e.amount_total-1}),/checkout_evidence_mismatch/);
  assert.equal((await db.query('select 1 from lw_offer_events.paid_offer_reconciliation where order_id=$1',[id])).rows.length,0);
  assert.deepEqual(await settle(n,e),{status:'payment_review'});
  // A later delivery cannot treat a transient fixture recovery as manual approval.
  await db.exec("update public.test_control set mode='good'");
  await assert.rejects(settle(n,{...e,payment_intent:'pi_not_the_bound_payment'}),/checkout_evidence_mismatch/);
  assert.deepEqual(await settle(n,e),{status:'payment_review'});
  const cases=(await db.query('select checkout_id,payment_intent_id,result,reason from lw_offer_events.paid_offer_reconciliation where order_id=$1',[id])).rows;
  assert.deepEqual(cases,[{checkout_id:e.id,payment_intent_id:e.payment_intent,result:'payment_review',reason:'stock_unavailable_after_release'}]);
  assert.deepEqual(await Promise.all(['class_sessions','landerware_public_orders','landerware_public_order_students','registrations','test_receipt'].map(count)),before);
  const h=(await db.query('select state,payment_intent_id,paid_class_session_id from lw_offer_events.offer_hold where id=$1',[id])).rows[0];
  assert.deepEqual(h,{state:'held',payment_intent_id:e.payment_intent,paid_class_session_id:null});
 } finally {
  await db.exec("update public.test_control set mode='good'");
 }
});

test.after(()=>db.close());
