import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
const f = name => readFile(new URL(name, import.meta.url), 'utf8');
const uuid = n => 'cce15e24-9f0a-4b00-9600-' + String(n).padStart(12,'0');
const offer = n => 'lw-offer-v2-' + String(n).padStart(64,'0');
const db = new PGlite();
await db.exec(`
create role anon; create role authenticated; create role service_role;
create table public.class_sessions (id uuid primary key,start_at timestamptz,end_at timestamptz,lead_instructor_id uuid,resource_id uuid,location_id uuid,visibility text,status text,registration_status text,max_students integer,price integer,consumption_start_at timestamptz,consumption_end_at timestamptz);
create table public.landerware_public_orders (id uuid primary key,class_session_id uuid,status text,hold_expires_at timestamptz,paid_at timestamptz);
create table public.native_checkout_generated_sessions (class_session_id uuid,state text);
`);
for (const path of ['./supabase/migrations/20261202162628_native_offer_availability_triggers.sql','./publication.sql','./calendar-hold-first.sql','./calendar-provider-lifecycle.sql']) await db.exec(await f(path));
const snapshot = async () => {
  await db.exec(`update lw_offer_events.publication set published_revision=source_revision,valid_until=now()+interval '10 minutes';
  update lw_offer_events.bookable_offer set source_revision=(select source_revision from lw_offer_events.publication);
  `);
};
async function seed(id,scope,resource,instructor,offset,capacity,price){
  await db.query(`insert into lw_offer_events.bookable_offer values($1,0,$2,$3,$4,$5,$6,null,
  date_trunc('day',now())+interval '10 day'+$7::integer*interval '1 hour',
  date_trunc('day',now())+interval '10 day'+($7::integer+2)*interval '1 hour',
  date_trunc('day',now())+interval '10 day'+$7::integer*interval '1 hour',
  date_trunc('day',now())+interval '10 day'+($7::integer+2)*interval '1 hour',
  now()+interval '10 minutes',$8,$9,'usd')`,[offer(id),uuid(1),uuid(2),uuid(instructor),uuid(resource),scope,offset,capacity,price]);
}
const claim=async (i,o,n=1,c=7500)=> (await db.query('select (lw_offer_events.claim_calendar_offer($1,$2,$3,$4)).*',[uuid(i),offer(o),n,c])).rows[0];
await seed(1,'bls-day',10,11,10,2,7500);
await seed(2,'bls-day',20,21,16,2,7500);
await seed(3,'other-day',10,21,11,2,7500);
await seed(4,'other-day',20,21,11,1,7500);
await snapshot();
test('no allowed price mismatch, holds, or class writes before the exact claim',async () => {
 await assert.rejects(claim(1,1,1,500),/calendar_offer_price_changed/);
 await assert.rejects(claim(1,99),/calendar_offer_unavailable/);
 assert.equal((await db.query('select count(*)::integer n from public.class_sessions')).rows[0].n,0);
});
test('calendar commits first, fences public bundle, and permits exact retries',async () => {
 const a=await claim(1,1);
 assert.equal(a.final_cents,7500);assert.equal(a.snapshot.class_session_id,null);
 assert.equal((await claim(1,1)).id,a.id);
 await assert.rejects(claim(1,2),/offer_intent_conflict/);
 await assert.rejects(claim(2,1),/calendar_refresh_required/);
 assert.equal((await db.query('select count(*)::integer n from lw_offer_events.fresh_publication')).rows[0].n,0);
 assert.equal((await db.query('select count(*)::integer n from public.class_sessions')).rows[0].n,0);
});
test('competing time, overlapping room, replay and last seat use the same ledger',async () => {
 await snapshot();
 await assert.rejects(claim(2,2),/calendar_offer_conflict/);
 await assert.rejects(claim(2,3),/calendar_offer_conflict/);
 await claim(2,1);
 await snapshot();
 await assert.rejects(claim(3,1),/calendar_offer_full/);
 await claim(4,4);
});
test('a timer alone never reopens seats; anonymous callers cannot claim',async () => {
 await db.exec("update lw_offer_events.offer_hold set expires_at=now()-interval '1 minute'");
 await snapshot();
 await assert.rejects(claim(3,1),/calendar_offer_full/);
 await db.exec('set role anon');
 try { await assert.rejects(claim(5,1),/permission denied/); }
 finally { await db.exec('reset role'); }
});

test('provider creation intent is durable and session binding is write-once',async () => {
 const begin=async id=>(await db.query('select (lw_offer_events.begin_offer_checkout($1)).*',[uuid(id)])).rows[0];
 const bind=async (id,cs)=>(await db.query('select lw_offer_events.bind_offer_checkout($1,$2) ok',[uuid(id),cs])).rows[0].ok;
 await db.exec("update lw_offer_events.offer_hold set expires_at=now()+interval '10 minutes'");
 assert.equal(await bind(1,'cs_test_first1'),false);
 const a=await begin(1), b=await begin(1);
 assert.equal(a.checkout_create_started_at.toISOString(),b.checkout_create_started_at.toISOString());
 assert.equal(await bind(1,'cs_test_first1'),true);
 assert.equal(await bind(1,'cs_test_first1'),true);
 assert.equal(await bind(1,'cs_test_wrong4'),false);
 await begin(2);
 assert.equal(await bind(2,'cs_test_first1'),false,'cannot bind the same Stripe session to another offer');
});
test('expiry distinguishes never started, ambiguous creation, and exact unpaid closure',async () => {
 const release=async (id,p=null)=>(await db.query('select lw_offer_events.release_expired_offer_hold($1,$2) ok',[uuid(id),p])).rows[0].ok;
 const proof={id:'cs_test_first1',status:'expired',payment_status:'unpaid',payment_intent:null,mode:'payment',client_reference_id:uuid(1),amount_total:7500,currency:'usd'};
 for (const payment_intent of [undefined,'pi_StillSettling',{id:'pi_StillSettling'}]) {
  assert.equal(await release(1,{...proof,payment_intent}),false,'Ambiguous provider evidence cannot release in the DB');
 }
 assert.equal(await release(1,proof),false,'not due yet');
 await db.exec("update lw_offer_events.offer_hold set expires_at=now()-interval '1 minute'");
 assert.equal(await release(2),false,'creation may have succeeded despite a lost response');
 assert.equal(await release(4),true,'never handed to provider');
 assert.equal(await release(1,{...proof,payment_status:'paid'}),false);
 assert.equal(await release(1,{...proof,client_reference_id:uuid(2)}),false);
 assert.equal(await release(1,proof),true);
 assert.equal((await db.query('select count(*)::int n from public.class_sessions')).rows[0].n,0);
});

test('an expired bound hold with exact terminal zero-money intent releases transactionally',async () => {
 const release=async p=>(await db.query('select lw_offer_events.release_expired_offer_hold($1,$2) ok',[uuid(2),p])).rows[0].ok;
 const bound=(await db.query('select lw_offer_events.bind_offer_checkout($1,$2) ok',[uuid(2),'cs_test_second2'])).rows[0].ok;
 assert.equal(bound,false,'late binding is durable but not returned to the browser');
 const payment_intent={id:'pi_ExpiredAttempt',object:'payment_intent',status:'canceled',
  livemode:false,amount:7500,currency:'usd',amount_received:0,amount_capturable:0};
 const proof={id:'cs_test_second2',status:'expired',payment_status:'unpaid',payment_intent,
   checkout_payment_intent_id:payment_intent.id,metadata:{landerware_order_id:uuid(2),landerware_offer_order_id:uuid(2)},
   mode:'payment',livemode:false,client_reference_id:uuid(2),amount_total:7500,currency:'usd'};
 for (const changes of [{status:'processing'},{amount_received:1},{amount_capturable:1},
  {amount:1},{currency:'cad'},{livemode:true},{id:'invalid'},{id:'pi_DifferentValidIntent'},{amount_received:'0'}]) {
  assert.equal(await release({...proof,payment_intent:{...payment_intent,...changes}}),false);
 }
 assert.equal(await release(proof),true);
 assert.equal(await release(proof),false,'a replay cannot re-release');
 assert.equal((await db.query('select count(*)::int n from public.class_sessions')).rows[0].n,0);
});

test.after(()=>db.close());
