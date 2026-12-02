import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
const uuid=n=>'cce15e24-9f0a-4b00-9600-'+String(n).padStart(12,'0');
const offer=n=>'lw-offer-v2-'+String(n).padStart(64,'0');
const db=new PGlite();
await db.exec(`
create role anon;create role authenticated;create role service_role;
create table public.class_sessions(id uuid primary key,course_id uuid,start_at timestamptz,end_at timestamptz,lead_instructor_id uuid,resource_id uuid,location_id uuid,visibility text,status text,registration_status text,max_students integer,price integer,consumption_start_at timestamptz,consumption_end_at timestamptz);
create table public.landerware_public_orders(id uuid primary key,class_session_id uuid,status text,hold_expires_at timestamptz,paid_at timestamptz,stripe_checkout_session_id text,stripe_payment_intent_id text,total integer,currency text,checkout_runtime_version text);
create table public.native_checkout_generated_sessions(class_session_id uuid,state text);
create table public.landerware_public_order_students(order_id uuid, ix integer, registration_id uuid, first_name text, email text);
create table public.registrations(id uuid primary key,class_session_id uuid,status text);
create table public.test_receipt(id uuid primary key);
create table public.test_control(mode text);
insert into public.test_control values ('good');
`);
for(const name of ['supabase/migrations/20261202162628_native_offer_availability_triggers.sql','publication.sql','calendar-hold-first.sql','calendar-provider-lifecycle.sql','calendar-checkout-intake.sql','calendar-paid-seating.sql'])
 await db.exec(await readFile(new URL(name,import.meta.url),'utf8'));
await db.exec(`
-- Deliberately use isolated stand-ins for the canonical writer and native finalizer.
create function lw_offer_events.prepare_offer_native_order(h lw_offer_events.offer_hold) returns uuid language plpgsql as $$
begin
 insert into public.class_sessions values(h.id,(h.snapshot->>'course_id')::uuid,(h.snapshot->>'starts_at')::timestamptz,(h.snapshot->>'ends_at')::timestamptz,
   h.instructor_id,h.resource_id,(h.snapshot->>'location_id')::uuid,'public','active','open',4,h.final_cents,lower(h.occupied),upper(h.occupied));
 insert into public.landerware_public_orders values(h.id,h.id,'checkout_open',h.expires_at,null,h.checkout_id,null,h.final_cents,h.currency,'native-v1');
 insert into public.landerware_public_order_students
 select h.id, st.ord::integer,null,st.student->>'firstName',st.student->>'email'
 from lw_offer_events.offer_checkout_intake i,
 jsonb_array_elements(i.students) with ordinality st(student,ord) where i.order_id=h.id;
 return h.id;
end$$;
create function public.native_checkout_finalize_order(id uuid,pi text,e jsonb) returns jsonb language plpgsql as $$
begin
 update public.landerware_public_orders o set status='paid',stripe_payment_intent_id=pi where o.id=$1;
 insert into public.test_receipt values($1);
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
 assert.equal(await count('class_sessions'),0);
 assert.equal(await count('landerware_public_orders'),0);
 assert.equal(await count('landerware_public_order_students'),0);
 await db.exec("update lw_offer_events.offer_hold set expires_at=now()-interval '1 minute'");
 await assert.rejects(settle(1,{...e,amount_total:14999}),/checkout_evidence_mismatch/);
 const result=await settle(1,e);assert.equal(result.status,'paid');assert.equal(result.classSessionId,uuid(1));assert.equal(await count('registrations'),2);assert.equal(await count('test_receipt'),1);
 assert.deepEqual((await db.query('select first_name,email from public.landerware_public_order_students order by ix')).rows,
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
 const released=(await db.query("select lw_offer_events.release_expired_offer_hold($1,$2) yes",[uuid(3),{...e,status:'expired',payment_status:'unpaid'}])).rows[0].yes;
 assert.equal(released,true);
 assert.equal((await settle(3,e)).status,'payment_review');assert.equal(await count('class_sessions'),2);
 assert.equal((await db.query("select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1",[uuid(3)])).rows[0].reason,'hold_already_released');
});
test('invalid contacts, unsupported options and browser amounts cannot create a hold',async()=>{
 await publish(4);
 await assert.rejects(claim(4,[{...students(1)[0],unitAmount:1}]),/invalid_checkout_student/);
 await assert.rejects(claim(4,[{...students(1)[0],firstName:'   '}]),/invalid_checkout_student/);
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
test.after(()=>db.close());
