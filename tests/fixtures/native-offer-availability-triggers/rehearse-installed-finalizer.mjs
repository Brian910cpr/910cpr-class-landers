import test from 'node:test';
import {DatabaseSync} from 'node:sqlite';
import {receiveSandboxDelivery} from './stripe-sandbox-https-ingress.mjs';
import {settleSandboxIngressReceipt} from './settle-sandbox-ingress-receipt.mjs';
import {stripTypeScriptTypes} from 'node:module';
import {overlaySource,createHostedOfferCallback} from './hosted-offer-overlay.mjs';
import {createStagingOfferHandler} from './hosted-offer-staging-bindings.mjs';
import {createOfferCheckoutTransport} from './offer-checkout-transport.mjs';
import {createStripeSignedTestReceiver} from './stripe-signed-test-receiver.mjs';
import {reportOfferPayment} from './offer-payment-bridge.mjs';
import {reconcileMissedSandboxNotice} from './reconcile-missed-sandbox-notice.mjs';
import {resumeUnboundSandboxCheckout} from './resume-unbound-sandbox-checkout.mjs';
import {runSandboxRecoveryTick} from './run-sandbox-recovery-tick.mjs';
import {stripeTestCliProvider} from './stripe-test-cli-provider.mjs';
import {previewQuote,startPreviewPayment} from './offer-123-preview.mjs';
import {bindLocalPreviewCheckout,createOfferPreviewSite,createSecureOfferBrowserPreviewSite} from './offer-123-preview-site.mjs';
import {startSecureOfferLoopback} from './secure-offer-loopback.mjs';
import {request as httpsRequest} from 'node:https';
import {execFileSync} from 'node:child_process';
import {createHostedOfferStagingSite} from './hosted-offer-staging-site.mjs';
import {createScopedOfferSqlReadAdapter} from './scoped-offer-sql-read-adapter.mjs';
import {createStagedHeartsaverSelectorAction} from './staged-heartsaver-selector.mjs';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {Readable} from 'node:stream';
import assert from 'node:assert/strict';
import {readFile, writeFile, mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {randomBytes, randomInt, createHmac, randomUUID} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {PGlite} from '@electric-sql/pglite';
const uuid=n=>'cce15e24-9f0a-4b00-9600-'+String(n).padStart(12,'0');
const offer=n=>'lw-offer-v2-'+String(n).padStart(64,'0');
// Optional real multi-connection rehearsal. Always create a new disposable
// loopback cluster; never take a user-supplied connection string or credential.
const embeddedModule=process.env.LW_EMBEDDED_POSTGRES_MODULE;
let db, cluster, client, probe, disposableRoot;
if(embeddedModule){
 const {default: EmbeddedPostgres}=await import(pathToFileURL(embeddedModule).href);
 disposableRoot=await mkdtemp(join(tmpdir(),'lw-isolated-postgres-'));
 cluster=new EmbeddedPostgres({
   databaseDir:join(disposableRoot,'db'), user:'lw_fixture_test', password:randomBytes(24).toString('hex'),
   port:randomInt(20000,60000), persistent:false, createPostgresUser:false, autoRehydrateSymlinks:true,
   postgresFlags:['-c','listen_addresses=127.0.0.1','-c','timezone=UTC','-c','unix_socket_directories='], onLog:()=>{},
 });
 test.after(async()=>{await probe?.end();await client?.end();try{await cluster.stop()}finally{await rm(disposableRoot,{recursive:true,force:true})}});
 await cluster.initialise();await cluster.start();
 client=cluster.getPgClient('postgres','127.0.0.1');await client.connect();
 probe=cluster.getPgClient('postgres','127.0.0.1');await probe.connect();
 await client.query("set statement_timeout='3s'");
 await probe.query("set statement_timeout='3s'");
 db={exec:sql=>client.query(sql),query:(sql,args)=>client.query(sql,args)};
} else db=new PGlite();
await db.exec(`
create role anon;create role authenticated;create role service_role;
create table public.class_sessions(id uuid primary key,course_id uuid,start_at timestamptz,end_at timestamptz,lead_instructor_id uuid,resource_id uuid,location_id uuid,visibility text,status text,registration_status text,registration_backend text,external_class_id text,max_students integer,price integer,consumption_start_at timestamptz,consumption_end_at timestamptz,source text,record_scope text,timezone text,source_offer_id text,advertised_duration_minutes integer,external_session_evidence jsonb);
alter table public.class_sessions alter column id set default gen_random_uuid();
create table public.people(id uuid primary key,display_name text,active boolean);
create table public.resources(id uuid primary key,location_id uuid,capacity integer,active boolean);
create table public.landerware_sessions(external_session_id text,class_session_id uuid,course_id text,course_name text,starts_at timestamptz,ends_at timestamptz,
 location_name text,instructor_id uuid,instructor_name text,provenance text,requirements_manifest jsonb,
 unique(external_session_id,course_id,starts_at));
create table public.courses(id uuid primary key,course_key text,registration_profile_key text,name text);
insert into public.courses values ('cce15e24-9f0a-4b00-9600-000000000013','aha-bls-provider','native_bls_209806_v1','AHA BLS Provider');
create table public.landerware_public_orders(id uuid primary key,class_session_id uuid,status text,hold_expires_at timestamptz,paid_at timestamptz,stripe_checkout_session_id text unique,stripe_payment_intent_id text,total integer,currency text,checkout_runtime_version text,
  idempotency_key text unique,external_class_id text,course_id text,payer_email text,payer_phone text,subtotal integer,discount integer,registration_profile_snapshot jsonb,payment_evidence jsonb,updated_at timestamptz,reconciliation_error text);
create table public.native_checkout_generated_sessions(class_session_id uuid,state text);
create table public.landerware_public_order_students(id uuid default gen_random_uuid(), order_id uuid, registration_id uuid, first_name text, last_name text, email text, phone text, unit_amount integer, selected_addons jsonb, discount integer, selected_options jsonb);
create table public.registrations(id uuid default gen_random_uuid() primary key,class_session_id uuid,status text,customer_id uuid,registration_source text,optional_survey jsonb);
create table public.customers(id uuid default gen_random_uuid() primary key,first_name text,last_name text,email text,phone text,updated_at timestamptz default now());
create table public.locations(id uuid primary key,name text,address_line1 text,address_line2 text,city text,state text,postal_code text,location_key text,scheduling_status text,public boolean);
insert into public.locations values('cce15e24-9f0a-4b00-9600-000000000014','Staging Test Location','123 Example St',null,'Wilmington','NC','00000','910cpr-office-shipyard','active',true);
create table public.product_inventory_units(id uuid default gen_random_uuid(),public_order_student_id uuid,product_id uuid,status text,reserved_for_registration_id uuid,exposed_at timestamptz,fulfilled_at timestamptz,public_order_hold_expires_at timestamptz,updated_at timestamptz);
create function public.landerware_public_seat_state(session_id uuid) returns jsonb language sql as $$
 select jsonb_build_object('remaining',max_students-(select count(*) from public.registrations where class_session_id=session_id))
 from public.class_sessions where id=session_id
$$;
create table public.landerware_messages(id uuid default gen_random_uuid(),template_key text,recipient text,subject text,body_text text,delivery_provider text,delivery_status text,idempotency_key text unique);
create view public.test_receipt as select distinct split_part(idempotency_key,':',2) id from public.landerware_messages;
create table public.test_control(mode text);
insert into public.test_control values ('good');
`);
for(const name of ['supabase/migrations/20261202162628_native_offer_availability_triggers.sql','publication.sql','calendar-hold-first.sql','calendar-provider-lifecycle.sql','calendar-checkout-intake.sql','calendar-paid-seating.sql','calendar-native-order-projection.sql','calendar-paid-canonical-session.sql','publish-heartsaver-pilot.sql','lookup-published-offer-checkout.sql','canonical-class-source-fence.sql','sandbox-receipt-proof.sql','sandbox-abandoned-recovery.sql','sandbox-unbound-checkout-binder.sql','sandbox-manual-option-snapshot.sql','sandbox-manual-option-hold.sql','sandbox-promo-redemption.sql','sandbox-promo-hold.sql'])
 await db.exec(await readFile(new URL(name,import.meta.url),'utf8'));
// Supply an operator-reviewed function definition from the exact target environment.
const finalizerPath=process.env.LW_VERIFIED_FINALIZER_SQL;
if(!finalizerPath) throw new Error('LW_VERIFIED_FINALIZER_SQL is required for this isolated rehearsal');
await db.exec(await readFile(finalizerPath,'utf8'));
const students=n=>Array.from({length:n},(_,i)=>({firstName:' Test '+i+' ',lastName:'Example',email:'TEST'+i+'@example.com',phone:'9105550101'}));
const claim=(n,roster,payer='PAYER@Example.com',amount=7500)=>db.query('select lw_offer_events.claim_offer_checkout_intake($1,$2,$3,$4,null,$5::jsonb)',[uuid(n),offer(n),amount,payer,JSON.stringify(roster)]);
async function publish(n){
 await db.query(`insert into lw_offer_events.bookable_offer values($1,0,$2,$3,$4,$5,$6,null,now()+interval '1 day',now()+interval '1 day 2 hour',now()+interval '1 day',now()+interval '1 day 2 hour',now()+interval '5 min',4,7500,'usd')`,[offer(n),uuid(13),uuid(14),uuid(20+n),uuid(30+n),'test-'+n]);
 await db.query(`update lw_offer_events.bookable_offer set source_revision=(select source_revision from lw_offer_events.publication) where offer_id=$1`,[offer(n)]);
 await db.exec(`update lw_offer_events.publication set published_revision=source_revision,valid_until=now()+interval '5 min'`);
}
async function setup(n,nSeats=2,heartsaver=false,bind=true){
 await publish(n);
 if(heartsaver) await db.query("update lw_offer_events.bookable_offer set course_id='23dfcfa7-4224-46ed-8d45-64d43d5425db',unit_cents=9500,occupied_until=ends_at+interval '30 minutes' where offer_id=$1",[offer(n)]);
 await db.query(`insert into public.people(id,display_name,active)
  select instructor_id,'Fixture Instructor',true from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query(`insert into public.resources(id,location_id,capacity,active)
  select resource_id,location_id,4,true from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query(`insert into lw_offer_events.promotion_grant
  select offer_id,course_id,location_id,instructor_id,resource_id,starts_at,ends_at,
   tstzrange(occupied_from,occupied_until,'[)'),4,null
   from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await claim(n,students(nSeats),'PAYER@Example.com',heartsaver?9500:7500);
 await db.query('select lw_offer_events.begin_offer_checkout($1)',[uuid(n)]);
 if(bind) await db.query('select lw_offer_events.bind_offer_checkout($1,$2)',[uuid(n),'cs_test_held'+n]);
 return {id:'cs_test_held'+n,payment_intent:'pi_paid'+n,mode:'payment',status:'complete',payment_status:'paid',client_reference_id:uuid(n),amount_total:(heartsaver?9500:7500)*nSeats,currency:'usd',metadata:{landerware_order_id:uuid(n),landerware_offer_order_id:uuid(n)}};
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
 const result=await settle(1,e);assert.equal(result.status,'paid');assert.notEqual(result.classSessionId,uuid(1));
 assert.equal((await db.query('select class_session_id from public.landerware_sessions')).rows[0].class_session_id,result.classSessionId);assert.equal(await count('registrations'),2);assert.equal(await count('test_receipt'),1);
 assert.deepEqual((await db.query('select first_name,email from public.landerware_public_order_students order by email')).rows,
 [{first_name:'Test 0',email:'test0@example.com'},{first_name:'Test 1',email:'test1@example.com'}]);
 assert.equal((await db.query("select count(*)::integer n from public.landerware_messages where template_key='retail-paid-confirmation-v3' and delivery_status='pending'")).rows[0].n,2);
 assert.equal((await settle(1,e)).idempotentReplay,true);assert.equal(await count('test_receipt'),1);
});
test('Heartsaver paid path fails closed without exact verified scope; then uses the same native writer',async()=>{
 await db.exec(`insert into public.courses values
    ('23dfcfa7-4224-46ed-8d45-64d43d5425db','aha-heartsaver-fa-cpr-aed','native_heartsaver_209809_draft','AHA Heartsaver First Aid CPR AED')`);
 const e=await setup(8,1,true);
 assert.equal((await settle(8,e)).status,'payment_review');
 assert.equal((await db.query('select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1',[uuid(8)])).rows[0].reason,'heartsaver_scope_not_installed');
 assert.equal(await count('class_sessions'),1,'unapproved payment cannot leave a class');
 // Synthetic authority only; matches the narrow interface to the separate
 // independently tested Heartsaver scope migration, not a go-live fixture.
 await db.exec(`
  create table public.instructor_qualifications(id uuid primary key,instructor_id uuid);
  create table public.native_heartsaver_full_course_policy(public_course_id text,course_id uuid,profile_key text,scope_id text,max_students integer,unit_amount integer,source_qualification_id uuid,enabled boolean,verified boolean,publication_enabled boolean,instruction_minutes integer,cleanup_minutes integer);
  create function public.native_heartsaver_full_course_ready(text,timestamptz) returns boolean language sql as $$select $1='209809' and $2>now()$$;
 `);
 await db.query('insert into public.instructor_qualifications values($1,$2)',[uuid(200),uuid(28)]);
 await db.query(`insert into public.native_heartsaver_full_course_policy values
  ('209809','23dfcfa7-4224-46ed-8d45-64d43d5425db','native_heartsaver_209809_draft','brian-shipyard-b.v1',4,9500,$1,true,true,false,120,30)`,[uuid(200)]);
 assert.equal((await settle(8,e)).status,'payment_review');
 assert.equal((await db.query('select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1',[uuid(8)])).rows[0].reason,'heartsaver_scope_not_verified');
 await db.exec('update public.native_heartsaver_full_course_policy set publication_enabled=true');
 const result=await settle(8,e);assert.equal(result.status,'paid');
 assert.deepEqual((await db.query('select course_id,total,status from public.landerware_public_orders where id=$1',[uuid(8)])).rows[0],{course_id:'209809',total:9500,status:'paid'});
 assert.equal((await db.query("select count(*)::integer n from public.landerware_messages where idempotency_key=$1 and subject like '%Heartsaver%'",['public-order-paid:'+uuid(8)+':test0@example.com'])).rows[0].n,1);
 assert.equal((await settle(8,e)).idempotentReplay,true);
});
test('a revoked grant holds the payment for review and writes no new class, seats or email',async()=>{
 const e=await setup(9,1,true);
 assert.equal((await db.query('select lw_offer_events.withdraw_heartsaver_pilot($1) as withdrew',[offer(9)])).rows[0].withdrew,true);
 assert.equal((await db.query('select lw_offer_events.withdraw_heartsaver_pilot($1) as withdrew',[offer(9)])).rows[0].withdrew,false);
 assert.equal((await settle(9,e)).status,'payment_review');
 assert.equal((await db.query('select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1',[uuid(9)])).rows[0].reason,'canonical_promotion_grant_not_current');
 assert.equal((await db.query('select count(*)::integer n from public.class_sessions where source_offer_id=$1',[offer(9)])).rows[0].n,0);
});
test('a newer overlapping class is detected without opening or replacing it',async()=>{
 const e=await setup(10,1,true);
 await db.query(`insert into public.class_sessions (course_id,start_at,end_at,lead_instructor_id,resource_id,location_id,visibility,status,registration_status,registration_backend,max_students,consumption_start_at,consumption_end_at,record_scope)
   select course_id,starts_at,ends_at,instructor_id,resource_id,location_id,'private','scheduled','closed','landerware',2,occupied_from,occupied_until,'operational'
   from lw_offer_events.bookable_offer where offer_id=$1`,[offer(10)]);
 assert.equal((await settle(10,e)).status,'payment_review');
 assert.equal((await db.query('select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1',[uuid(10)])).rows[0].reason,'canonical_promotion_grant_not_current');
});
test('calendar publishes the same selectable Heartsaver offer to web and CSV, then accepts that ID into a hold and pays to a roster',{timeout:270000},async t=>{
 const n=11, classStart=new Date(Date.now()+4*86400000).toISOString();
 await db.query('insert into public.people values($1,$2,true)',[uuid(21+n),'Fixture Instructor']);
 await db.query('insert into public.resources values($1,$2,4,true)',[uuid(31+n),uuid(14)]);
 // This case also runs by itself in the hosted operator command.
 await db.exec(`
  insert into public.courses values ('23dfcfa7-4224-46ed-8d45-64d43d5425db','aha-heartsaver-fa-cpr-aed','native_heartsaver_209809_draft','AHA Heartsaver First Aid CPR AED') on conflict (id) do nothing;
  create table if not exists public.instructor_qualifications(id uuid primary key,instructor_id uuid);
  create table if not exists public.native_heartsaver_full_course_policy(public_course_id text,course_id uuid,profile_key text,scope_id text,max_students integer,unit_amount integer,source_qualification_id uuid,enabled boolean,verified boolean,publication_enabled boolean,instruction_minutes integer,cleanup_minutes integer);
  create or replace function public.native_heartsaver_full_course_ready(text,timestamptz) returns boolean language sql as $$select $1='209809' and $2>now()$$;
 `);
 await db.query('insert into public.instructor_qualifications values($1,$2) on conflict (id) do update set instructor_id=excluded.instructor_id',[uuid(200),uuid(21+n)]);
 await db.query(`insert into public.native_heartsaver_full_course_policy
  select '209809','23dfcfa7-4224-46ed-8d45-64d43d5425db','native_heartsaver_209809_draft','brian-shipyard-b.v1',4,9500,$1::uuid,true,true,true,120,30
   where not exists (select 1 from public.native_heartsaver_full_course_policy where public_course_id='209809')`,[uuid(200)]);
 // Some operational entries have no separate consumption fields. They
 // still block their real appointment, never an unbounded time range.
 const privateStart=new Date(Date.now()+5*86400000).toISOString();
 await db.query(`insert into public.class_sessions(course_id,start_at,end_at,lead_instructor_id,
   resource_id,location_id,visibility,status,registration_status,record_scope)
   values ('23dfcfa7-4224-46ed-8d45-64d43d5425db',$1,$1::timestamptz+interval '2 hours',$2,$3,$4,
     'private','scheduled','closed','operational')`,[privateStart,uuid(21+n),uuid(31+n),uuid(14)]);
 const rev=(await db.query('select source_revision from lw_offer_events.publication')).rows[0].source_revision;
 const args=[rev,classStart,uuid(14),uuid(21+n),uuid(31+n)];
 const sql=`select lw_offer_events.publish_heartsaver_pilot($1,clock_timestamp(),clock_timestamp()+interval '10 min',$2,$3,$4,$5) as offer`;
 // Stale renderer cannot publish a plausible looking but unclaimable URL.
 assert.equal((await db.query(sql,[Number(rev)-1,...args.slice(1)])).rows[0].offer,null);
 assert.equal((await db.query(sql,[rev,privateStart,...args.slice(2)])).rows[0].offer,null);
 // A same-location room that fits the class must never be sold as Room B.
 await db.query('insert into public.resources values($1,$2,8,true)',[uuid(211),uuid(14)]);
 assert.equal((await db.query(sql,args)).rows[0].offer,null,'no room binding');
 await db.query(`insert into lw_offer_events.heartsaver_pilot_room_binding
   values ('brian-shipyard-b.v1',$1,$2,'fixture-only reviewed room',clock_timestamp()+interval '1 hour')`,[uuid(14),uuid(31+n)]);
 assert.equal((await db.query(sql,args)).rows[0].offer,null,'future room review');
 await db.exec("update lw_offer_events.heartsaver_pilot_room_binding set reviewed_at=clock_timestamp()");
 assert.equal((await db.query(sql,[...args.slice(0,4),uuid(211)])).rows[0].offer,null,'wrong room even with enough capacity');
 assert.equal((await db.query("select has_table_privilege('service_role','lw_offer_events.heartsaver_pilot_room_binding','UPDATE') as allowed")).rows[0].allowed,false);
 assert.equal((await db.query("select has_table_privilege('anon','lw_offer_events.heartsaver_pilot_room_binding','SELECT') as allowed")).rows[0].allowed,false);
 const scopedArgs=async()=>[(await db.query('select source_revision from lw_offer_events.publication')).rows[0].source_revision,...args.slice(1)];
 const currentBundle=async()=>(await db.query('select published_revision,web,csv,calendar from lw_offer_events.publication')).rows[0];
 for(const [makeIneligible,restore,reason] of [
   [()=>db.query("update public.resources set active=false where id=$1",[uuid(31+n)]),
    ()=>db.query("update public.resources set active=true where id=$1",[uuid(31+n)]),'inactive approved room'],
   [()=>db.query("update public.resources set capacity=3 where id=$1",[uuid(31+n)]),
    ()=>db.query("update public.resources set capacity=4 where id=$1",[uuid(31+n)]),'approved room below class capacity'],
   [()=>db.exec("update public.native_heartsaver_full_course_policy set publication_enabled=false where public_course_id='209809'"),
    ()=>db.exec("update public.native_heartsaver_full_course_policy set publication_enabled=true where public_course_id='209809'"),'disabled policy']
 ]){
  await makeIneligible();
  const before=await currentBundle();
  assert.equal((await db.query(sql,await scopedArgs())).rows[0].offer,null,reason);
  assert.deepEqual(await currentBundle(),before,'An ineligible room or policy cannot publish a partial bundle');
  await restore();
 }
 const offered=(await db.query(sql,await scopedArgs())).rows[0].offer;
 assert.match(offered,/^lw-offer-v2-[0-9a-f]{64}$/);
 const bundle=(await db.query('select web,csv,calendar from lw_offer_events.fresh_publication')).rows[0];
 assert.equal(bundle.web.offers[0].offerId,offered);
 assert.equal(bundle.web.offers[0].amountCents,9500);
 const publishedLink=new URL(bundle.web.offers[0].registrationUrl);
 assert.equal(publishedLink.pathname,'/register/');
 assert.deepEqual([...publishedLink.searchParams],[['session',offered]],'one public session query, never internal offer alias');
 assert.ok(bundle.csv.includes(bundle.web.offers[0].registrationUrl));
 assert.ok(bundle.calendar.replace(/\r\n /g,'').includes(bundle.web.offers[0].registrationUrl));
 // An operator pause after publication must fence the already-issued URL, not
 // merely prevent the next publication from advertising this room.
 const pause=async id=>(await db.query('select lw_offer_events.pause_heartsaver_pilot_room($1) as changed',[id])).rows[0].changed;
 const privateOfferReads=createScopedOfferSqlReadAdapter({query:(sql,args)=>db.query(sql,args)});
 const lookup=()=>privateOfferReads.lookupOffer(offered);
 assert.equal((await lookup()).offerId,offered);
 assert.equal(await pause(uuid(211)),false,'A different active room is not affected');
 assert.equal((await lookup()).offerId,offered);
 assert.equal(await pause(uuid(31+n)),true);
 assert.equal(await pause(uuid(31+n)),false,'Repeated pause is a no-op');
 assert.equal(await lookup(),null,'Old direct link cannot be admitted from a stale row');
 assert.equal((await db.query('select count(*)::int n from lw_offer_events.fresh_publication')).rows[0].n,0,'No stale web, calendar or CSV bundle');
 assert.equal((await db.query("select has_function_privilege('service_role','lw_offer_events.pause_heartsaver_pilot_room(uuid)','execute') as allowed")).rows[0].allowed,false);
 // Disposable fixture only: restore the approved room and regenerate the
 // authoritative bundle before continuing the ordinary hosted test.
 await db.query('update public.resources set active=true where id=$1',[uuid(31+n)]);
 assert.equal((await db.query(sql,await scopedArgs())).rows[0].offer,offered);
 // This disposable transaction demonstrates that an already-created intent
 // can no longer start a new provider session after the room pauses.
 await db.exec('begin');
 try{
  const intent=uuid(696);
  await db.query('select lw_offer_events.claim_calendar_offer($1,$2,1,9500)',[intent,offered]);
  assert.equal(await pause(uuid(31+n)),true);
  await assert.rejects(db.query('select lw_offer_events.begin_offer_checkout($1)',[intent]),/held_room_unavailable/);
 } finally {
  await db.exec('rollback');
 }
 assert.equal((await lookup()).offerId,offered);


 await db.exec('begin');
 try{
  const intent=uuid(697), checkout='cs_test_RoomPausedDuringCreate';
  await db.query('select lw_offer_events.claim_calendar_offer($1,$2,1,9500)',[intent,offered]);
  await db.query('select lw_offer_events.begin_offer_checkout($1)',[intent]);
  assert.equal(await pause(uuid(31+n)),true);
  const bind=async id=>(await db.query('select lw_offer_events.bind_offer_checkout($1,$2) as redirect',[intent,id])).rows[0].redirect;
  assert.equal(await bind(checkout),false,'Do not expose a redirect from a just-paused room');
  assert.equal(await bind(checkout),false,'An exact repeat is still not a redirect');
  assert.equal(await bind('cs_test_Other'),false,'Do not replace a bound checkout');
  const saved=(await db.query('select checkout_id,state from lw_offer_events.offer_hold where id=$1',[intent])).rows[0];
  assert.deepEqual(saved,{checkout_id:checkout,state:'held'},'Keep the Sandbox reference for exact reconciliation');
  const read=async resource=>(await db.query('select * from lw_offer_events.list_paused_room_sandbox_sessions($1,5)',[resource])).rows;
  assert.deepEqual(await read(uuid(211)),[]);
  assert.deepEqual(await read(uuid(31+n)),[{order_id:intent,checkout_id:checkout}]);
  assert.deepEqual(await read(uuid(31+n)),[{order_id:intent,checkout_id:checkout}],'Listing does not release or mutate the hold');
  await db.query("update lw_offer_events.offer_hold set payment_intent_id='pi_mock_already_paid' where id=$1",[intent]);
  assert.deepEqual(await read(uuid(31+n)),[],'Paid evidence is never an expiry candidate');

 } finally {
  await db.exec('rollback');
 }
 const siteOrigin='https://pilot.example.com', url=siteOrigin+'/api/offer-checkout/';
 // This option replays sanitized operator-captured test evidence only.
 // It does not assert network delivery, verify a provider signature here,
 // or call the provider. The checkout create adapter is still a fixture.
 const capturedPath=process.env.LW_CAPTURED_STRIPE_TEST_EVENT;
 const capture=capturedPath?JSON.parse(await readFile(capturedPath,'utf8')):null;
 if(capture){
   const c=capture.data?.object;
   assert.ok(/^evt_[a-zA-Z0-9]+$/.test(capture.id));
   assert.equal(capture.type,'checkout.session.completed');
   assert.equal(capture.livemode,false);assert.equal(c?.livemode,false);
   assert.ok(/^cs_test_[a-zA-Z0-9]+$/.test(c.id));
   assert.ok(/^pi_[a-zA-Z0-9]+$/.test(c.payment_intent));
   assert.equal(c.client_reference_id,uuid(n));
   assert.equal(c.metadata?.landerware_order_id,uuid(n));
   assert.equal(c.metadata?.landerware_offer_order_id,uuid(n));
   assert.equal(c.amount_total,9500);assert.equal(c.currency,'usd');
   assert.equal(c.status,'complete');assert.equal(c.payment_status,'paid');
 }
 // A sanitized server-side read of this exact test charge can rehearse
 // recovery with the webhook entirely disconnected. No provider key or
 // customer data belongs in this file or the repository.
 const recoveryPath=process.env.LW_SANDBOX_RECOVERY_PROOF;
 const recovery=recoveryPath?JSON.parse(await readFile(recoveryPath,'utf8')):null;
 const expectedAccount=process.env.LW_STRIPE_SANDBOX_ACCOUNT;
 if(recoveryPath){
   const s=recovery?.session;
   assert.match(expectedAccount??'',/^acct_[A-Za-z0-9]+$/);
   assert.equal(recovery?.account,expectedAccount);
   assert.equal(s?.object,'checkout.session');
   assert.equal(s?.livemode,false);
   assert.equal(s.status,'complete');assert.equal(s.payment_status,'paid');
   assert.equal(s.amount_total,19000);
   assert.match(s.client_reference_id??'',/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i);
 }
 const seatQuantity=capture?1:2;
 const expectedTotal=9500*seatQuantity;
 const forward=process.env.LW_STRIPE_FORWARD==='1';
 const intentId=forward?randomUUID():(recovery?.session.client_reference_id??uuid(n));
 if(Number(forward)+Number(Boolean(capture))+Number(Boolean(recovery))>1)
   throw Error('choose_only_one_sandbox_evidence_path');
 const port=forward?Number(process.env.LW_STRIPE_FORWARD_PORT||42723):0;
 const file=process.env.LW_STRIPE_TEST_URL_FILE;
 if(forward&&(!Number.isSafeInteger(port)||port<1024||port>65535||!file||!process.env.LW_STRIPE_FORWARD_SECRET))
   throw Error('missing_forwarding_test_configuration');
 const sourcePath=process.env.LW_EXACT_V16_SOURCE;
 const race=process.env.LW_RACE_STRIPE_RECOVERY==='1';
 if(race&&(!sourcePath||forward||capture||recovery))
   throw Error('race_requires_isolated_synthetic_order_and_installed_webhook');
 if(forward&&!sourcePath)throw Error('forwarding_requires_exact_installed_webhook_source');
 const installedSource=sourcePath&&!capture?
   stripTypeScriptTypes(overlaySource(await readFile(sourcePath,'utf8')).split('\n').filter(l=>!l.startsWith('import ')).join('\n')):null;
 const cliAccount=forward?process.env.LW_STRIPE_SANDBOX_ACCOUNT:null;
 const actual=forward?stripeTestCliProvider(process.env.LW_STRIPE_CLI_BINARY,process.env.LW_STRIPE_CLI_HOME,undefined,cliAccount):null;
 let checkoutId=recovery?.session.id??capture?.data.object.id??'cs_test_exactheart';
 let stripeCreates=0;
 const e=capture?.data.object??{id:checkoutId,object:'checkout.session',payment_intent:'pi_hsExact11',mode:'payment',status:'complete',payment_status:'paid',
   livemode:false,client_reference_id:intentId,amount_total:expectedTotal,currency:'usd',
   metadata:{landerware_order_id:intentId,landerware_offer_order_id:intentId}};
 const scalar=async(sql,args)=>Object.values((await db.query(sql,args)).rows[0])[0];
 const transport=createOfferCheckoutTransport({
   siteOrigin,admitRequest:async()=>true,
   lookupPublishedOffer:privateOfferReads.lookupOffer,
   claimIntake:body=>scalar('select lw_offer_events.claim_offer_checkout_intake($1,$2,$3,$4,null,$5::jsonb)',
     [body.intentId,body.offerId,body.seenUnitCents,body.payerEmail,JSON.stringify(body.students)]),
   beginCreation:v=>scalar('select to_jsonb(lw_offer_events.begin_offer_checkout($1))',[v]),
   bindCheckout:(v,id)=>scalar('select lw_offer_events.bind_offer_checkout($1,$2)',[v,id]),
   loadHeldOrder:v=>scalar('select to_jsonb(h) from lw_offer_events.offer_hold h where id=$1',[v]),
   applyPaid:x=>scalar('select lw_offer_events.apply_offer_paid($1,$2)',[intentId,x.providerEvidence]),
   verifyWebhook:async req=>{
     assert.equal(req.headers.get('stripe-signature'),'fixture-only');return capture??{livemode:false,type:'checkout.session.completed',data:{object:e}};
   },
   stripe:{mode:'test',create:async (params)=>{
     stripeCreates++;
     assert.equal(params.get('line_items[0][price_data][unit_amount]'),String(expectedTotal));
     if(actual){const checkout=await actual.create(params,'calendar-offer:'+intentId);checkoutId=checkout.id;return checkout;}
     return {...e,status:'open',payment_status:'unpaid',url:'https://checkout.stripe.com/c/pay/'+checkoutId};
   },retrieve:actual?actual.retrieve:async()=>e}
 });
 // Use the same quote builder and submit adapter as the actual 1-2-3 page.
 // Only map its own relative checkout route into this isolated transport.
 const hostedOrigin='https://pilot.example.test';
 let returnCookie;
 const makeHostedStage=origin=>createHostedOfferStagingSite({origin,
   readOfferFeed:privateOfferReads.readSnapshot,readOfferRevision:privateOfferReads.readCurrentRevision,
   checkout:req=>{
     const u=new URL(req.url);
     assert.equal(u.pathname,new URL(url).pathname);
     const headers=new Headers(req.headers);
     if(req.method==='POST')headers.set('origin',siteOrigin);
     return transport.handle(new Request(new URL(u.pathname+u.search,siteOrigin),{
       method:req.method,headers,...(req.method==='POST'?{body:req.body,duplex:'half'}:{})}));
   },
   persistProof:p=>scalar('select lw_offer_events.bind_sandbox_receipt_proof($1,$2,$3,$4)',
     [p.intentId,p.checkoutId,p.digest,p.expiresAt]),
   lookupProof:digest=>scalar('select lw_offer_events.read_sandbox_receipt_proof($1)',[digest])
 });
 const stagedSite=makeHostedStage(hostedOrigin);
 const captureCookie=async req=>{
   const out=await stagedSite(req);
   if(req.method==='POST'&&out.ok){
     const cookie=out.headers.get('set-cookie');
     assert.match(cookie??'',/^__Host-lw_preview_receipt=[0-9a-f]{64}; Path=\/; Secure; HttpOnly; SameSite=Lax; Max-Age=1200$/);
     returnCookie=cookie.split(';')[0];
   }
   return out;
 };
 const onHosted=async req=>{
   const target=new URL(req.url),headers=new Headers(req.headers);
   assert.equal(target.pathname,new URL(url).pathname);
   if(req.method==='POST')headers.set('origin',hostedOrigin);
   return captureCookie(new Request(new URL(target.pathname+target.search,hostedOrigin),{
     method:req.method,headers,...(req.method==='POST'?{body:req.body,duplex:'half'}:{})}));
 };
 const fromPreview=(path,init={})=>{
   const target=new URL(path,hostedOrigin);
   assert.equal(target.origin,hostedOrigin);
   assert.equal(target.pathname,new URL(url).pathname);
   const headers=new Headers(init.headers);
   if(init.method==='POST')headers.set('origin',hostedOrigin);
   return captureCookie(new Request(target,{...init,headers}));
 };
 const search=new URL(bundle.web.offers[0].registrationUrl,siteOrigin).search;
 const selector=createStagedHeartsaverSelectorAction({origin:hostedOrigin,
   request:(url,options)=>stagedSite(new Request(url,options))});
 const selected={...bundle.web.offers[0],kind:'dynamic_offer'};
 const fallback={mode:'schedule-email-request',href:'mailto:fixture@example.test',label:'Request This Session'};
 const stageAction=await selector(selected,fallback);
 assert.deepEqual(stageAction,{mode:'native',href:hostedOrigin+'/register/'+search,label:'Register',notice:''});
 assert.equal(await selector({...selected,location:'Wrong room'},fallback),fallback);
 const publishedPaths=['/offers.json','/landerware-sessions.ics','/go/live-offers'];
 const readStageFeed=path=>stagedSite(new Request(hostedOrigin+path));
 for(const path of publishedPaths){
   const view=await readStageFeed(path);
   assert.equal(view.status,200,path);
   assert.equal(view.headers.get('cache-control'),'no-store',path);
   assert.ok((await view.text()).replace(/\r\n /g,'').includes(hostedOrigin+'/register/'+search),path);
 }
 const registerSource=process.env.LW_REGISTER_SOURCE;
 if(registerSource&&capture)throw Error('use_two_student_preview_without_captured_replay');
 const checkoutStudents=students(seatQuantity).map(s=>registerSource?{...s,email:s.email.replace('@example.com','@example.test')}:s);
 async function quoteAndStart(request){
   const quote=await previewQuote(search,request);
   assert.equal(quote.offerId,offered);
   assert.equal(quote.amountCents,9500);
   assert.ok(quote.seatCount>=seatQuantity);
   assert.equal(await scalar('select count(*)::integer from lw_offer_events.offer_hold where offer_id=$1',[offered]),0);
   if(!forward&&!capture&&!recovery){
     const staleIntent=randomUUID();
     await assert.rejects(startPreviewPayment({...quote,amountCents:quote.amountCents-100},
       staleIntent,checkoutStudents,request),/offer_price_changed/);
     assert.equal(stripeCreates,0,'A stale customer review cannot start even a test checkout');
     assert.equal(await scalar('select count(*)::integer from lw_offer_events.offer_hold where offer_id=$1',[offered]),0);
     assert.equal(await scalar('select count(*)::integer from public.class_sessions where source_offer_id=$1',[offered]),0);
   }
   return startPreviewPayment(quote,intentId,checkoutStudents,request);
 }
 let checkoutUrl,fetchTls=null;
 if(process.env.LW_PREVIEW_TLS_FIXTURE==='1'){
   // This optional branch is strictly synthetic. It cannot contact Stripe.
   if(!registerSource||forward||capture||recovery||race||sourcePath)throw Error('synthetic_tls_fixture_required');
   const host='secure-heartsaver.example.test';
   const temp=await mkdtemp(join(tmpdir(),'lw-under-tls-'));
   let socket;
   t.after(async()=>{try{await socket?.close()}finally{await rm(temp,{recursive:true,force:true})}});
   const keyPath=join(temp,'key.pem'),certPath=join(temp,'cert.pem');
   execFileSync('openssl',['req','-x509','-newkey','rsa:2048','-noenc','-days','1','-subj','/CN='+host,
     '-addext','subjectAltName=DNS:'+host,'-keyout',keyPath,'-out',certPath],{stdio:'ignore',timeout:10000});
   const tls={key:await readFile(keyPath),cert:await readFile(certPath)};
   const register=await readFile(registerSource,'utf8');
   const module=await readFile(new URL('./offer-123-preview.mjs',import.meta.url),'utf8');
   socket=await startSecureOfferLoopback({hostname:host,tls,makeHandler:origin=>{
     const stage=makeHostedStage(origin);
     return createSecureOfferBrowserPreviewSite({origin,offerId:offered,registerSource:register,previewModule:module,
       readAsset:async()=>null,checkout:stage,readReturn:stage});
   }});
   fetchTls=(path,init={})=>new Promise((resolve,reject)=>{
     const headers=new Headers(init.headers);
     headers.set('host',new URL(socket.origin).host);
     if(init.method==='POST'){
       headers.set('origin',socket.origin);
       headers.set('content-length',String(Buffer.byteLength(init.body)));
     }
     const req=httpsRequest({hostname:'127.0.0.1',port:socket.port,servername:host,ca:tls.cert,
       method:init.method||'GET',path,headers:Object.fromEntries(headers)},res=>{
       const chunks=[];res.on('data',chunk=>chunks.push(chunk));res.on('end',()=>{
         const cookie=res.headers['set-cookie']?.[0];
         if(init.method==='POST'&&res.statusCode===200&&cookie)returnCookie=cookie.split(';')[0];
         resolve(new Response(Buffer.concat(chunks),{status:res.statusCode,headers:res.headers}));
       });
     });
     req.on('error',reject);req.end(init.body);
   });
   const rendered=await fetchTls('/register/'+search);
   assert.equal(rendered.status,200);
   assert.match(await rendered.text(),/Add other students/);
   assert.equal((await fetchTls('/register/offer-123-preview.mjs')).status,200);
   checkoutUrl=await quoteAndStart(fetchTls);
 }else if(registerSource){
   const register=await readFile(registerSource,'utf8');
   const module=await readFile(new URL('./offer-123-preview.mjs',import.meta.url),'utf8');
   let privateSite,privateOrigin;
   const listener=createServer(async (req,res)=>{
     try{
       if(!privateSite||req.headers.host!==new URL(privateOrigin).host||!req.url.startsWith('/')||req.url.startsWith('//')){
         res.writeHead(404).end();return;
       }
       const input=new Request(new URL(req.url,privateOrigin),{method:req.method,headers:req.headers,
         ...(req.method==='POST'?{body:Readable.toWeb(req),duplex:'half'}:{})});
       const out=await privateSite(input);
       res.writeHead(out.status,Object.fromEntries(out.headers));res.end(Buffer.from(await out.arrayBuffer()));
     }catch{res.writeHead(500).end();}
   }).listen(0,'127.0.0.1');
   try{
     await once(listener,'listening');
     privateOrigin='http://127.0.0.1:'+listener.address().port;
     privateSite=createOfferPreviewSite({origin:privateOrigin,registerSource:register,previewModule:module,readAsset:async()=>null,
       checkout:bindLocalPreviewCheckout({offerId:offered,virtualOrigin:siteOrigin,transport:onHosted})});
     const fetchLoopback=(path,init={})=>{
       const headers=new Headers(init.headers);
       if(init.method==='POST')headers.set('origin',privateOrigin);
       return fetch(new URL(path,privateOrigin),{...init,headers,redirect:'error'});
     };
     const rendered=await fetchLoopback('/register/'+search);
     assert.equal(rendered.status,200);
     assert.match(rendered.headers.get('content-security-policy'),/connect-src 'self'/);
     assert.match(await rendered.text(),/Test preview/);
     assert.equal((await fetchLoopback('/register/offer-123-preview.mjs')).status,200);
     checkoutUrl=await quoteAndStart(fetchLoopback);
   }finally{listener.closeAllConnections();await new Promise((ok,fail)=>listener.close(e=>e?fail(e):ok()));}
 }else checkoutUrl=await quoteAndStart(fromPreview);
 const held=(await db.query('select quantity,final_cents from lw_offer_events.offer_hold where id=$1',[intentId])).rows[0];
 assert.deepEqual(held,{quantity:seatQuantity,final_cents:expectedTotal});
 if(!forward)assert.equal(checkoutUrl,'https://checkout.stripe.com/c/pay/'+checkoutId);
 else{assert.equal(new URL(checkoutUrl).origin,'https://checkout.stripe.com');assert.equal(new URL(checkoutUrl).pathname.split('/').at(-1),checkoutId);}
 assert.equal(await scalar('select count(*)::integer from public.class_sessions where source_offer_id=$1',[offered]),0);
 assert.equal(await scalar('select count(*)::integer from lw_offer_events.fresh_publication',[]),0);
 // Once the hold changes the Calendar revision, a previously shared link
 // can't still display a purchasable quote from the stale public snapshot.
 assert.equal(await lookup(),null);
 for(const path of publishedPaths){
   const view=await readStageFeed(path);
   assert.equal(view.status,200,path);
   assert.ok(!(await view.text()).replace(/\r\n /g,'').includes(offered),path);
 }
 assert.equal(await selector(selected,fallback),fallback);
 const staleQuote=await fromPreview('/api/offer-checkout/?offer='+offered);
 assert.equal(staleQuote.status,409);
 assert.match((await staleQuote.json()).message,/no longer available/);
 assert.equal(await scalar('select count(*)::integer from lw_offer_events.offer_hold where offer_id=$1',[offered]),1);
 // Exercise the same read-only redirect projection before and after the
 // signed callback; do not infer a seat from Stripe's browser return.
 const readReceiptToken=randomBytes(32).toString('hex');
 const {createHash}=await import('node:crypto');
 const {createHostedOfferReceiptReader}=await import('./hosted-offer-receipt-reader.mjs');
 const receiptOrigin='https://receipt-preview.example.test';
 const receiptBegin=Date.now(), receiptExpiry=receiptBegin+1200000;
 const receiptHash=createHash('sha256').update(readReceiptToken).digest('hex');
 const holdDeadlineBefore=await scalar('select expires_at from lw_offer_events.offer_hold where id=$1',[intentId]);
 assert.equal(await scalar('select lw_offer_events.bind_sandbox_receipt_proof($1,$2,$3,$4)',
   [intentId,checkoutId,'f'.repeat(64),receiptBegin+22*60000]),false);

 assert.equal(await scalar('select lw_offer_events.bind_sandbox_receipt_proof($1,$2,$3,$4)',
   [intentId,'cs_live_NotTest',receiptHash,receiptExpiry]),false);
 assert.equal(await scalar('select lw_offer_events.bind_sandbox_receipt_proof($1,$2,$3,$4)',
   [intentId,checkoutId,receiptHash,receiptExpiry]),true);
 assert.deepEqual(await scalar('select expires_at from lw_offer_events.offer_hold where id=$1',[intentId]),holdDeadlineBefore);

 assert.equal(await scalar('select lw_offer_events.bind_sandbox_receipt_proof($1,$2,$3,$4)',
   [intentId,checkoutId,receiptHash,receiptExpiry]),false);
 const receiptReader=createHostedOfferReceiptReader({siteOrigin:receiptOrigin,lookup:digest=>
   scalar('select lw_offer_events.read_sandbox_receipt_proof($1)',[digest])});
 const receiptRequest=new Request(receiptOrigin+'/api/offer-receipt/',{headers:{
   authorization:'Bearer '+readReceiptToken,'x-offer-checkout-id':checkoutId
 }});
 assert.deepEqual(await (await receiptReader(receiptRequest)).json(),{status:'verifying'});
 const returnPath=hostedOrigin+'/register/checkout/?payment=return&checkout='+checkoutId;
 assert.ok(returnCookie);
 const paymentReturn=new Request(returnPath,{headers:{cookie:returnCookie}});
 assert.equal((await stagedSite(new Request(returnPath))).status,404);
 assert.match(await (await stagedSite(paymentReturn)).text(),/Checking your registration/);
 const tlsReturn='/register/checkout/?payment=return&checkout='+checkoutId;
 if(fetchTls){
   assert.equal((await fetchTls(tlsReturn)).status,404);
   assert.match(await (await fetchTls(tlsReturn,{headers:{cookie:returnCookie}})).text(),/Checking your registration/);
 }
 const secret=forward?process.env.LW_STRIPE_FORWARD_SECRET:'whsec_'+randomBytes(32).toString('hex');
 let delivered;
 const arrived=new Promise(resolve=>{delivered=resolve;});
 // Both handlers must reach the finalizer before either is allowed to write.
 // Use two independent connections when the optional socket-backed PG is on.
 let arrivals=0,openGate;
 const gate=new Promise(resolve=>{openGate=resolve;});
 const apply=async(x,connection=db)=>{
   if(race){
     arrivals++;
     if(arrivals===2)openGate();
     await gate;
   }
   return Object.values((await connection.query('select lw_offer_events.apply_offer_paid($1,$2)',[intentId,x.providerEvidence])).rows[0])[0];
 };
 const receiver=createStripeSignedTestReceiver({signingSecret:secret,
   scope:async scope=>scope.checkoutId===checkoutId&&scope.holdId===intentId&&scope.account===null,
   report:async id=>reportOfferPayment(id,{
     stripe:{retrieve:actual?actual.retrieve:async()=>e},
     loadHeldOrder:v=>scalar('select to_jsonb(h) from lw_offer_events.offer_hold h where id=$1',[v]),
     applyPaid:x=>scalar('select lw_offer_events.apply_offer_paid($1,$2)',[intentId,x.providerEvidence])
   })
 });
 // The exact installed source handles raw signatures before this private
 // adapter. Real forwarding requires it; only the synthetic case uses a fetch double.
 let installedHandler;
 if(installedSource){
   const account='acct_StagingFixture';
   const bindings=forward?createHostedOfferCallback({
     enabled:true,expectedLive:false,stripeAccount:cliAccount,
     retrieve:async id=>{
       if(id!==checkoutId)throw Error('forwarded_checkout_not_in_this_run');
       return {account:cliAccount,session:await actual.retrieve(id)};
     },
     loadHold:async id=>id===intentId?scalar('select to_jsonb(h) from lw_offer_events.offer_hold h where id=$1',[id]):null,
     applyPaid:x=>scalar('select lw_offer_events.apply_offer_paid($1,$2)',[intentId,x.providerEvidence])
   }):createStagingOfferHandler({enabled:true,stripeAccount:account,
     sandboxKey:['rk','test','fixture'].join('_'),query:(sql,args)=>db.query(sql,args),
     fetcher:async (url,opts)=>{
       assert.equal(opts.method,'GET');
       const path=new URL(url).pathname;
       assert.ok(['/v1/account','/v1/checkout/sessions/'+checkoutId].includes(path));
       return {ok:true,json:async()=>path==='/v1/account'?{id:account,object:'account'}:e};
     }});
   const callbackBinding=race?createHostedOfferCallback({
     enabled:true,expectedLive:false,stripeAccount:account,
     retrieve:async id=>{assert.equal(id,checkoutId);return {account,session:e};},
     loadHold:async id=>id===intentId?scalar('select to_jsonb(h) from lw_offer_events.offer_hold h where id=$1',[id]):null,
     applyPaid:apply
   }):bindings;
   const scopedBindings=forward?async event=>{
     const session=event?.data?.object;
     if(session?.id!==checkoutId || session?.client_reference_id!==intentId ||
       session?.metadata?.landerware_offer_order_id!==intentId)
       return {status:200,body:{ok:true,status:'ignored'}};
     return bindings(event);
   }:callbackBinding;
   const dbForSignature={from(table){
     assert.equal(table,'landerware_integration_secrets');
     return {select:()=>({eq:()=>({maybeSingle:async()=>({data:{secret_value:secret}})})})};
   }};
   Function('Deno','createClient','offerCallback',installedSource)(
     {serve:h=>{installedHandler=h},env:{get:()=>undefined}},()=>dbForSignature,scopedBindings);
   assert.equal(typeof installedHandler,'function');
 }
 let replaying=false, ownsOutputFile=false;
 const receiptDiagnostics={signedArrivals:0,accepted:0,ignored:0,rejected:0,receiverErrors:0};
 const server=createServer(async (req,res)=>{
   try{
     const request=new Request(new URL(req.url,'http://127.0.0.1'),{method:req.method,headers:req.headers,
       ...(req.method==='POST'?{body:Readable.toWeb(req),duplex:'half'}:{})});
     const captureForReplay=forward&&!replaying&&request.method==='POST'&&request.headers.has('stripe-signature')
       ?request.clone():null;
     if(request.method==='POST'&&request.headers.has('stripe-signature')) receiptDiagnostics.signedArrivals++;
     const raw=captureForReplay?.arrayBuffer();
     const result=await (installedHandler??receiver)(request);
     if(raw){
       const body=await raw;
       const verdict=await result.clone().json().catch(()=>null);
       if(result.ok&&verdict?.status==='confirmed'){
         receiptDiagnostics.accepted++;
         replaying=true;
         delivered({body,signature:captureForReplay.headers.get('stripe-signature')});
       } else if(result.ok&&verdict?.status==='ignored') receiptDiagnostics.ignored++;
       else receiptDiagnostics.rejected++;
     }
     res.writeHead(result.status,Object.fromEntries(result.headers));
     res.end(await result.text());
   }catch { receiptDiagnostics.receiverErrors++; res.writeHead(500).end(); }
 }).listen(port,'127.0.0.1');
 try{
   await once(server,'listening');
   const endpoint='http://127.0.0.1:'+server.address().port+'/webhooks/stripe/test-offer';
   if(race){
     const account='acct_StagingFixture';
     const body=JSON.stringify({livemode:false,type:'checkout.session.completed',data:{object:e}});
     const t=Math.floor(Date.now()/1000);
     const sig=createHmac('sha256',secret).update(t+'.').update(body).digest('hex');
     const callback=fetch(endpoint,{method:'POST',headers:{'stripe-signature':'t='+t+',v1='+sig},body,signal:AbortSignal.timeout(8000)});
     const reconcile=reconcileMissedSandboxNotice({
       account,loadBoundOrder:id=>scalar('select to_jsonb(h) from lw_offer_events.offer_hold h where id=$1',[id]),
       retrieve:async id=>{assert.equal(id,checkoutId);return {account,session:e};},
       applyPaid:x=>apply(x,probe??db)
     },intentId);
     let timer;
     try{
       const [response,proof]=await Promise.race([
         Promise.all([callback,reconcile]),
         new Promise((_,fail)=>{
           timer=setTimeout(()=>fail(Error('stripe_and_recovery_did_not_reach_writer')),7000);
           timer.unref();
         })
       ]);
       assert.equal(response.status,200);
       assert.equal((await response.json()).status,'confirmed');
       assert.deepEqual(proof,{status:'confirmed'});
       assert.equal(arrivals,2);
       assert.equal(receiptDiagnostics.signedArrivals,1);
     }finally{clearTimeout(timer);openGate();}
     console.log('Signed test callback and missing-notice recovery both reached the atomic roster writer.');
   } else if(recovery){
     // Keep the queue in this disposable database. No public endpoint,
     // webhook replay, scheduled production work, or browser-return write.
     await db.exec(`create temporary table pilot_recovery_queue(
       order_id uuid primary key, due_ms bigint not null,
       attempt integer not null default 0, state text not null default 'due',
       lease uuid, leased_until bigint, reason text
     )`);
     let now=Date.now(),reads=0,writes=0;
     await db.query(`insert into pilot_recovery_queue(order_id,due_ms)
       select id,$2 from lw_offer_events.offer_hold
       where id=$1 and state='held' and checkout_id=$3`,[intentId,now,checkoutId]);
     const payment={
       account:expectedAccount,
       loadBoundOrder:id=>scalar('select to_jsonb(h) from lw_offer_events.offer_hold h where id=$1',[id]),
       retrieve:async id=>{
         assert.equal(id,checkoutId);
         if(++reads===1)throw Error('fixture_provider_temporary_unavailability');
         return recovery;
       },
       applyPaid:x=>{writes++;return scalar('select lw_offer_events.apply_offer_paid($1,$2)',[intentId,x.providerEvidence]);}
     };
     const tick=()=>runSandboxRecoveryTick({enabled:true,account:expectedAccount,payment,clock:()=>now,
       claimDue:async ({now,leaseUntil,token,limit,maxAttempts})=>
         (await db.query(`with due as (select order_id from pilot_recovery_queue
           where state='due' and due_ms<=$1 and (leased_until is null or leased_until<=$1)
           and attempt<$5 order by due_ms,order_id limit $4 for update skip locked)
           update pilot_recovery_queue q set lease=$3,leased_until=$2,attempt=q.attempt+1
           from due where q.order_id=due.order_id returning q.order_id as "orderId", q.lease as token, q.attempt`,
           [now,leaseUntil,token,limit,maxAttempts])).rows,
       recordAttempt:async ({orderId,token,disposition,reason,at,nextAt})=>
         (await db.query(`update pilot_recovery_queue set state=case when $3='retry' then 'due' else $3 end,
           due_ms=coalesce($6,due_ms),reason=$4,lease=null,leased_until=null
           where order_id=$1 and lease=$2 and leased_until>$5 returning order_id`,
           [orderId,token,disposition,reason,at,nextAt])).rows.length===1
     });
     assert.deepEqual(await tick(),{status:'checked',attempts:['retry']});
     assert.equal(writes,0);
     assert.deepEqual(await tick(),{status:'checked',attempts:[]});
     now+=15000;
     assert.deepEqual(await tick(),{status:'checked',attempts:['done']});
     assert.deepEqual(await tick(),{status:'checked',attempts:[]});
     assert.equal(reads,2);assert.equal(writes,1);
     assert.equal(receiptDiagnostics.signedArrivals,0);
     console.log('Bound Sandbox recovery retried the provider read and confirmed both seats without a payment notice.');
   } else if(forward){
     await writeFile(file,JSON.stringify({checkoutUrl,checkoutId})+'\n',{mode:0o600,flag:'wx'});
     ownsOutputFile=true;
     let timer;try{
       const {body,signature}=await Promise.race([arrived,new Promise((_,fail)=>{timer=setTimeout(()=>fail(Error('sandbox_forwarding_timed_out '+JSON.stringify(receiptDiagnostics))),210000);})]);
       const replay=await fetch(endpoint,{method:'POST',headers:{'stripe-signature':signature},body});
       assert.equal(replay.status,200);
       assert.equal((await replay.json()).status,'confirmed');
       console.log('Forwarded signed test notice was accepted and replayed by the isolated installed webhook copy.');
     }finally{clearTimeout(timer);}
   }else{
   const body=JSON.stringify(capture??{livemode:false,type:'checkout.session.completed',data:{object:e}});
   const t=Math.floor(Date.now()/1000);
   const sig=createHmac('sha256',secret).update(t+'.').update(body).digest('hex');
   const notify=(raw=body)=>fetch(endpoint,{method:'POST',headers:{'stripe-signature':'t='+t+',v1='+sig},body:raw});
   assert.equal((await notify(body+' ')).status,400);
   assert.equal(await scalar('select count(*)::integer from public.class_sessions where source_offer_id=$1',[offered]),0);
   const firstPayment=await notify(); assert.equal(firstPayment.status,200); assert.equal((await firstPayment.json()).status,'confirmed');
   const repeatPayment=await notify(); assert.equal(repeatPayment.status,200); assert.equal((await repeatPayment.json()).status,'confirmed');
   if(installedHandler) console.log('Exact installed webhook confirmed through private checkout bindings and isolated PostgreSQL; replay did not add duplicate seats.');
   }
 }finally{
   await new Promise((resolve,reject)=>server.close(e=>e?reject(e):resolve()));
   if(forward){if(ownsOutputFile)await rm(file,{force:true});const s=await actual.retrieve(checkoutId);
     if(s.status==='open'&&s.payment_status==='unpaid')await actual.expire(checkoutId);}
 }
 assert.deepEqual(await (await receiptReader(receiptRequest)).json(),{status:'confirmed'});
 const notices=(await db.query('select recipient from public.landerware_messages where idempotency_key like $1 and delivery_status=$2 order by recipient',
   ['public-order-paid:'+intentId+':%','pending'])).rows;
 assert.deepEqual(notices,checkoutStudents.map(({email})=>({recipient:email.toLowerCase()})));
 assert.equal((await db.query('select count(*)::integer n from public.class_sessions where source_offer_id=$1',[offered])).rows[0].n,1);
 assert.equal(await scalar(`select count(*)::integer from public.registrations r
  join public.class_sessions s on s.id=r.class_session_id where s.source_offer_id=$1 and r.status in ('registered','confirmed','active')`,[offered]),seatQuantity);
 const paid=(await db.query('select total,status from public.landerware_public_orders where id=$1',[intentId])).rows[0];
 assert.deepEqual(paid,{total:expectedTotal,status:'paid'});
 // An order marked paid is not sufficient if even one intended registration
 // isn't active under that exact class. Restore the disposable row afterwards.
 const firstSeat=await scalar('select registration_id from public.landerware_public_order_students where order_id=$1 order by id limit 1',[intentId]);
 assert.ok(firstSeat);
 await db.query("update public.registrations set status='cancelled' where id=$1",[firstSeat]);
 assert.deepEqual(await (await receiptReader(receiptRequest)).json(),{status:'verifying'});
 await db.query("update public.registrations set status='registered' where id=$1",[firstSeat]);
 assert.deepEqual(await (await receiptReader(receiptRequest)).json(),{status:'confirmed'});
 assert.match(await (await stagedSite(paymentReturn)).text(),/Registration confirmed/);
 if(fetchTls)assert.match(await (await fetchTls(tlsReturn,{headers:{cookie:returnCookie}})).text(),/Registration confirmed/);
 const lateReceipt=clock=>createHostedOfferReceiptReader({siteOrigin:receiptOrigin,clock,
   lookup:digest=>scalar('select lw_offer_events.read_sandbox_receipt_proof($1)',[digest])});
 assert.deepEqual(await (await lateReceipt(()=>receiptBegin+12*60000)(receiptRequest)).json(),{status:'confirmed'});
 assert.equal((await lateReceipt(()=>receiptExpiry+1)(receiptRequest)).status,404);

 if(capture) console.log('Captured Stripe $95 paid sandbox event: one isolated Heartsaver class, one roster seat, one confirmation record after authenticated loopback HTTP delivery and duplicate replay.');

});

test('abandoned checkout reopens capacity only after exact provider expiry, without creating a class',async()=>{
 const n=90,intent=uuid(n),next=uuid(n+1);
 const snap={};
 for(const table of ['class_sessions','registrations','landerware_public_orders','landerware_messages'])
   snap[table]=await count(table);
 const paidShape=await setup(n);
 const expired={...paidShape,livemode:false,status:'expired',payment_status:'unpaid',payment_intent:null};
 const tokenHash='a'.repeat(64),expireMs=Date.now()+600000;
 const row=async(sql,args)=>Object.values((await db.query(sql,args)).rows[0])[0];
 assert.equal(await row('select lw_offer_events.bind_sandbox_receipt_proof($1,$2,$3,$4)',[intent,expired.id,tokenHash,expireMs]),true);
 assert.equal(await row('select lw_offer_events.release_sandbox_expiry_with_recovery($1,$2)',[intent,expired]),false);
 await db.query("update lw_offer_events.offer_hold set expires_at=now()-interval '1 second' where id=$1",[intent]);
 assert.equal(await row('select lw_offer_events.release_sandbox_expiry_with_recovery($1,$2)',[intent,{...expired,id:'cs_test_Wrong'}]),false);
 assert.equal(await row('select lw_offer_events.release_sandbox_expiry_with_recovery($1,$2)',[intent,{...expired,status:'open'}]),false);
 assert.equal(await row('select lw_offer_events.release_sandbox_expiry_with_recovery($1,$2)',[intent,{...expired,livemode:true}]),false);
 assert.equal(await row('select lw_offer_events.release_sandbox_expiry_with_recovery($1,$2)',[intent,expired]),true);
 assert.equal(await row('select lw_offer_events.release_sandbox_expiry_with_recovery($1,$2)',[intent,expired]),false);
 assert.equal(await row('select count(*)::integer from lw_offer_events.sandbox_abandoned_recovery_candidate where order_id=$1',[intent]),1);
 assert.equal(await row('select state from lw_offer_events.offer_hold where id=$1',[intent]),'unpaid_released');
 const receipt=await row('select lw_offer_events.read_sandbox_receipt_proof($1)',[tokenHash]);
 assert.equal(receipt.status,'expired');
 assert.equal(receipt.paymentVerified,false);
 assert.equal(receipt.rosterCommitted,false);
 for(const [t,v] of Object.entries(snap))assert.equal(await count(t),v,t);
 const before=await row('select source_revision from lw_offer_events.publication where singleton');
 await db.query('update lw_offer_events.bookable_offer set source_revision=$2 where offer_id=$1',[offer(n),before]);
 await db.exec("update lw_offer_events.publication set published_revision=source_revision,valid_until=now()+interval '5 minutes'");
 const newHold=(await db.query('select (lw_offer_events.claim_calendar_offer($1,$2,$3,$4)).id',[next,offer(n),4,7500])).rows[0].id;
 assert.equal(newHold,next);
 for(const [t,v] of Object.entries(snap))assert.equal(await count(t),v,t);
 // Late paid evidence suppresses the earlier recovery event; no real sender
 // or worker is involved in this isolated test.
 assert.equal((await settle(n,paidShape)).status,'payment_review');
 assert.equal(await row('select count(*)::integer from lw_offer_events.sandbox_abandoned_recovery_candidate where order_id=$1',[intent]),0);
 for(const [t,v] of Object.entries(snap))assert.equal(await count(t),v,t);
});
test.after(()=>db.close?.());
test('operational blocker fences an in-flight publication without touching unrelated grants; rollback restores the fence',async()=>{
 const n=70;
 await publish(n);
 const revision=async()=>(await db.query('select source_revision from lw_offer_events.publication')).rows[0].source_revision;
 const before=await revision();
 await db.exec('begin');
 await db.query(`insert into public.class_sessions(id,course_id,start_at,end_at,lead_instructor_id,resource_id,location_id,
   visibility,status,registration_status,consumption_start_at,consumption_end_at,record_scope)
   select $2,course_id,starts_at,ends_at,instructor_id,resource_id,location_id,'private','scheduled','closed',
    occupied_from,occupied_until,'operational' from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n),uuid(n)]);
 assert.notEqual(await revision(),before);
 assert.equal((await db.query(`select lw_offer_events.commit_publication($1,now(),now()+interval '5 min','{}','test','test') as committed`,[before])).rows[0].committed,false);
 await db.exec('rollback');
 assert.equal(await revision(),before);
 assert.equal((await db.query('select count(*)::integer n from public.class_sessions where id=$1',[uuid(n)])).rows[0].n,0);
 await db.query(`insert into public.class_sessions(id,record_scope,status) values($1,'historical','scheduled')`,[uuid(n)]);
 assert.equal(await revision(),before);
});
test('real PostgreSQL: an admin writer cannot deadlock with a paid completion, and retry seats once',
 {skip:!embeddedModule},async()=>{
 const n=71, e=await setup(n);
 await probe.query('begin');
 try{
   // The concurrent writer owns the class table lock. The callback stores the
   // paid evidence for review and does not wait for the reverse lock edge.
   await probe.query('lock table public.class_sessions in row exclusive mode');
   const busy=await settle(n,e);
   assert.equal(busy.status,'payment_review');
   assert.equal((await db.query('select reason from lw_offer_events.paid_offer_reconciliation where order_id=$1',[uuid(n)])).rows[0].reason,'canonical_promotion_concurrent_schedule_write');
   assert.equal((await db.query('select count(*)::integer n from public.landerware_public_orders where id=$1',[uuid(n)])).rows[0].n,0);
 }finally{await probe.query('rollback')}
 const result=await settle(n,e);
 assert.equal(result.status,'paid');
 assert.equal((await settle(n,e)).idempotentReplay,true);
 assert.equal((await db.query('select count(*)::integer n from public.registrations where class_session_id=$1',[result.classSessionId])).rows[0].n,2);
});
test('real PostgreSQL: committed blocker invalidates a worker revision from another connection',
 {skip:!embeddedModule},async()=>{
 const n=72, e=await setup(n);
 const before=(await db.query('select source_revision from lw_offer_events.publication')).rows[0].source_revision;
 await probe.query('begin');
 try{
   await probe.query(`insert into public.class_sessions(id,course_id,start_at,end_at,lead_instructor_id,resource_id,location_id,
     visibility,status,registration_status,consumption_start_at,consumption_end_at,record_scope)
     select $2,course_id,starts_at,ends_at,instructor_id,resource_id,location_id,'private','scheduled','closed',
       occupied_from,occupied_until,'operational' from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n),uuid(n)]);
   assert.equal((await db.query('select source_revision from lw_offer_events.publication')).rows[0].source_revision,before);
   await probe.query('commit');
 }catch(err){await probe.query('rollback');throw err}
 assert.equal((await db.query(`select lw_offer_events.commit_publication($1,now(),now()+interval '5 min','{}','test','test') as committed`,[before])).rows[0].committed,false);
 assert.equal((await settle(n,e)).status,'payment_review');
 assert.equal((await db.query('select count(*)::integer n from public.landerware_public_orders where id=$1',[uuid(n)])).rows[0].n,0);
});


test('calendar transaction freezes each session price and creates no hold for a stale quote',async()=>{
 const n1=180,n2=181;
 for(const n of [n1,n2])await publish(n);
 await db.query(`update lw_offer_events.bookable_offer set unit_cents=11000,
   starts_at=starts_at+interval '3 hours',ends_at=ends_at+interval '3 hours',
   occupied_from=occupied_from+interval '3 hours',occupied_until=occupied_until+interval '3 hours' where offer_id=$1`,[offer(n2)]);
 await assert.rejects(claim(n2,students(1),'payer@example.test',7500),/calendar_offer_price_changed/);
 assert.equal((await db.query('select count(*)::integer n from lw_offer_events.offer_hold where id=$1',[uuid(n2)])).rows[0].n,0);
 await claim(n1,students(1),'payer@example.test',7500);
 // Refresh the independent later offer after the first hold invalidates the fixture bundle.
 await db.query('update lw_offer_events.bookable_offer set source_revision=(select source_revision from lw_offer_events.publication) where offer_id=$1',[offer(n2)]);
 await db.exec("update lw_offer_events.publication set published_revision=source_revision,valid_until=now()+interval '5 minutes'");
 await claim(n2,students(2),'payer@example.test',11000);
 const charges=(await db.query(`select final_cents, (snapshot->>'unit_cents')::integer as unit,
   snapshot->>'course_id' as course from lw_offer_events.offer_hold where id in ($1,$2) order by id`,[uuid(n1),uuid(n2)])).rows;
 assert.equal(charges[0].course,charges[1].course);
 assert.deepEqual(charges.map(row=>[row.unit,row.final_cents]),[[7500,7500],[11000,22000]]);
});

test('recovered Stripe binding seats two through the isolated installed finalizer',async()=>{
 const n=92, id=uuid(n), token=randomUUID(), account='acct_Fixture';
 // Install synthetic pilot authority explicitly so this test can run on its own.
 await db.exec(`
  insert into public.courses values ('23dfcfa7-4224-46ed-8d45-64d43d5425db','aha-heartsaver-fa-cpr-aed','native_heartsaver_209809_draft','AHA Heartsaver First Aid CPR AED') on conflict (id) do nothing;
  create table if not exists public.instructor_qualifications(id uuid primary key,instructor_id uuid);
  create table if not exists public.native_heartsaver_full_course_policy(public_course_id text,course_id uuid,profile_key text,scope_id text,max_students integer,unit_amount integer,source_qualification_id uuid,enabled boolean,verified boolean,publication_enabled boolean,instruction_minutes integer,cleanup_minutes integer);
  create or replace function public.native_heartsaver_full_course_ready(text,timestamptz) returns boolean language sql as $$select $1='209809' and $2>now()$$;
 `);
 await db.query('insert into public.instructor_qualifications values($1,$2)',[uuid(292),uuid(20+n)]);
 await db.exec("delete from public.native_heartsaver_full_course_policy where public_course_id='209809'");
 await db.query(`insert into public.native_heartsaver_full_course_policy values
  ('209809','23dfcfa7-4224-46ed-8d45-64d43d5425db','native_heartsaver_209809_draft','brian-shipyard-b.v1',4,9500,$1,true,true,true,120,30)`,[uuid(292)]);
 const paid=await setup(n,2,true,false);
 const begun=new Date(Date.now()-120000), expires=new Date(Date.now()-60000);
 await db.query("update lw_offer_events.offer_hold set checkout_create_started_at=$2,expires_at=$3 where id=$1",[id,begun.toISOString(),expires.toISOString()]);
 await db.query("insert into lw_offer_events.sandbox_unbound_checkout_lease values ($1,$2,now()+interval '5 minutes')",[id,token]);
 const session={...paid,object:'checkout.session',livemode:false,created:Math.floor(+begun/1000)};
 const loadBoundOrder=async key=>(await db.query("select to_jsonb(h) v from lw_offer_events.offer_hold h where id=$1",[key])).rows[0]?.v;
 let writes=0;
 const payment={account,loadBoundOrder,retrieve:async key=>{assert.equal(key,paid.id);return {account,session};},
   applyPaid:async proof=>{writes++;return settle(n,proof.providerEvidence);}};
 const claim={id,claimToken:token,account,livemode:false,currency:'usd',amount:19000,status:'held',
   createStartedAt:begun.toISOString(),holdExpiresAt:expires.toISOString()};
 const deps={account,now:Date.now(),payment,list:async()=>({object:'list',has_more:false,data:[session]}),
   attachAndRead:async ({orderId,token,checkoutId})=>
     (await db.query('select lw_offer_events.attach_recovered_sandbox_checkout($1,$2,$3) v',[orderId,token,checkoutId])).rows[0].v};
 assert.equal((await loadBoundOrder(id)).checkout_id,null);
 assert.deepEqual(await resumeUnboundSandboxCheckout(claim,deps),{status:'confirmed'});
 assert.deepEqual(await reconcileMissedSandboxNotice(payment,id),{status:'already_settled'});
 assert.equal(writes,1);
 assert.equal((await db.query('select count(*)::integer n from public.class_sessions where source_offer_id=$1',[offer(n)])).rows[0].n,1);
 assert.equal((await db.query('select count(*)::integer n from public.registrations r join public.class_sessions s on s.id=r.class_session_id where s.source_offer_id=$1',[offer(n)])).rows[0].n,2);
 assert.equal((await db.query("select count(*)::integer n from public.landerware_messages where idempotency_key like $1 and delivery_status='pending'",['public-order-paid:'+id+':%'])).rows[0].n,2);
});

test('exact installed finalizer preserves a manual book for only its paid student',async()=>{
 const n=93,id=uuid(n),checkout='cs_test_manual93',total=16800;
 const roster=students(2).map(s=>({...s,firstName:s.firstName.trim(),email:s.email.toLowerCase()}));
 await publish(n);
 const add={key:'fixture-manual-book',display_name:'Fixture manual book',inventory_required:false,unit_cents:1800};
 const projection={total,profileSnapshot:{offerId:offer(n),profileVersion:1,profileKey:'native_bls_209806_v1',inputs:roster.map(s=>({fields:{email:s.email}}))},students:[
   {unit_amount:9300,selected_addons:[add],selected_options:{clientIndex:0}},
   {unit_amount:7500,selected_addons:[],selected_options:{clientIndex:1}}]};
 await db.query(`insert into public.people(id,display_name,active) select instructor_id,'Manual Test Instructor',true from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query(`insert into public.resources(id,location_id,capacity,active) select resource_id,location_id,4,true from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query(`insert into lw_offer_events.promotion_grant select offer_id,course_id,location_id,instructor_id,resource_id,starts_at,ends_at,
  tstzrange(occupied_from,occupied_until,'[)'),4,null from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query('select lw_offer_events.claim_sandbox_manual_option_hold($1,$2,2,7500,$3)',[id,offer(n),projection]);
 await db.query('insert into lw_offer_events.offer_checkout_intake(order_id,payer_email,students) values($1,$2,$3)',[id,'payer@example.com',JSON.stringify(roster)]);
 await db.query('select lw_offer_events.begin_offer_checkout($1)',[id]);
 await db.query('select lw_offer_events.bind_offer_checkout($1,$2)',[id,checkout]);
 const e={id:checkout,payment_intent:'pi_fixturebook93',mode:'payment',status:'complete',payment_status:'paid',client_reference_id:id,
  amount_total:total,currency:'usd',metadata:{landerware_order_id:id,landerware_offer_order_id:id}};
 const paid=await settle(n,e);assert.equal(paid.status,'paid');
 assert.equal((await settle(n,e)).idempotentReplay,true);
 assert.equal((await db.query('select count(*)::integer n from public.registrations where class_session_id=$1',[paid.classSessionId])).rows[0].n,2);
 const messages=(await db.query("select body_text,delivery_status from public.landerware_messages where idempotency_key=$1",['public-order-fulfillment:'+id])).rows;
 assert.equal(messages.length,1); assert.equal(messages[0].delivery_status,'pending');
 assert.match(messages[0].body_text,/Test 0 Example: Fixture manual book/);
 assert.doesNotMatch(messages[0].body_text,/Test 1 Example/);
 assert.deepEqual((await db.query("select email,unit_amount,selected_addons from public.landerware_public_order_students where order_id=$1 order by email",[id])).rows,
  [{email:roster[0].email,unit_amount:9300,selected_addons:[add]},{email:roster[1].email,unit_amount:7500,selected_addons:[]}]);
});


test('installed finalizer seats two and retains the retail promo on its chosen student only',async()=>{
 const n=94,id=uuid(n),checkout='cs_test_promo94',total=14063;
 const roster=students(2).map(s=>({...s,firstName:s.firstName.trim(),email:s.email.toLowerCase()}));
 await publish(n);
 await db.query(`insert into public.people(id,display_name,active) select instructor_id,'Promo Test Instructor',true from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query(`insert into public.resources(id,location_id,capacity,active) select resource_id,location_id,4,true from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query(`insert into lw_offer_events.promotion_grant select offer_id,course_id,location_id,instructor_id,resource_id,starts_at,ends_at,
  tstzrange(occupied_from,occupied_until,'[)'),4,null from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.query(`insert into lw_offer_events.sandbox_promo_grant select 'fixture-promo-94','r1',course_id,true,now()-interval '1 day',now()+interval '1 day',1 from lw_offer_events.bookable_offer where offer_id=$1`,[offer(n)]);
 await db.exec("insert into lw_offer_events.sandbox_promo_price_rule values('fixture-promo-94','r1','basis-points',1250)");
 await db.query("select lw_offer_events.claim_sandbox_retail_promo_hold($1,$2,2,7500,'fixture-promo-94','r1',array[1])",[id,offer(n)]);
 await db.query('insert into lw_offer_events.offer_checkout_intake(order_id,payer_email,students) values($1,$2,$3)',[id,'payer@example.com',JSON.stringify(roster)]);
 await db.query('select lw_offer_events.begin_offer_checkout($1)',[id]);
 await db.query('select lw_offer_events.bind_offer_checkout($1,$2)',[id,checkout]);
 const e={id:checkout,payment_intent:'pi_fixturepromo94',mode:'payment',status:'complete',payment_status:'paid',client_reference_id:id,
  amount_total:total,currency:'usd',metadata:{landerware_order_id:id,landerware_offer_order_id:id}};
 const paid=await settle(n,e);assert.equal(paid.status,'paid');
 assert.equal((await settle(n,e)).idempotentReplay,true);
 assert.equal((await db.query('select count(*)::integer n from public.registrations where class_session_id=$1',[paid.classSessionId])).rows[0].n,2);
 assert.deepEqual((await db.query("select subtotal,discount,total from public.landerware_public_orders where id=$1",[id])).rows,[{subtotal:15000,discount:937,total}]);
 assert.deepEqual((await db.query("select email,unit_amount,discount from public.landerware_public_order_students where order_id=$1 order by email",[id])).rows,
  [{email:roster[0].email,unit_amount:7500,discount:0},{email:roster[1].email,unit_amount:7500,discount:937}]);
});

test('signed Sandbox receipt seats two Heartsaver students once through the installed finalizer',async()=>{
 const n=95, orderId=uuid(n), account='acct_ReceiptFixture';
 await db.exec(`
  insert into public.courses values ('23dfcfa7-4224-46ed-8d45-64d43d5425db','aha-heartsaver-fa-cpr-aed','native_heartsaver_209809_draft','AHA Heartsaver First Aid CPR AED') on conflict (id) do nothing;
  create table if not exists public.instructor_qualifications(id uuid primary key,instructor_id uuid);
  create table if not exists public.native_heartsaver_full_course_policy(public_course_id text,course_id uuid,profile_key text,scope_id text,max_students integer,unit_amount integer,source_qualification_id uuid,enabled boolean,verified boolean,publication_enabled boolean,instruction_minutes integer,cleanup_minutes integer);
  create or replace function public.native_heartsaver_full_course_ready(text,timestamptz) returns boolean language sql as $$select $1='209809' and $2>now()$$;
 `);
 await db.query('insert into public.instructor_qualifications values($1,$2)',[uuid(295),uuid(20+n)]);
 await db.exec("delete from public.native_heartsaver_full_course_policy where public_course_id='209809'");
 await db.query(`insert into public.native_heartsaver_full_course_policy values
  ('209809','23dfcfa7-4224-46ed-8d45-64d43d5425db','native_heartsaver_209809_draft','brian-shipyard-b.v1',4,9500,$1,true,true,true,120,30)`,[uuid(295)]);
 const s={...(await setup(n,2,true)),livemode:false};
 const now=Date.now(), stamp=Math.floor(now/1000), secret='whsec_fixture_seating_95';
 const payload=JSON.stringify({id:'evt_ReceiptProof95',account,livemode:false,type:'checkout.session.completed',data:{object:s}});
 const header='t='+stamp+',v1='+createHmac('sha256',secret).update(stamp+'.'+payload).digest('hex');
 const ingress=()=>new Request('https://fixture.example.test/webhooks/stripe/sandbox-delivery',
   {method:'POST',headers:{'stripe-signature':header},body:payload});
 const receiptDb=new DatabaseSync(':memory:');
 try{
  receiptDb.exec(await readFile(new URL('./stripe-sandbox-https-receipts.sql',import.meta.url),'utf8'));
  const env={STRIPE_SANDBOX_ENABLED:'true',STRIPE_SANDBOX_EXPIRES_MS:String(now+900000),
   STRIPE_SANDBOX_SIGNING_SECRET:secret,STRIPE_SANDBOX_SESSION:s.id,STRIPE_SANDBOX_ORDER:orderId,
   STRIPE_SANDBOX_ACCOUNT:account,STRIPE_SANDBOX_AMOUNT:'19000',RECEIPTS:{
    prepare:sql=>({bind:(...args)=>({run:()=>{receiptDb.prepare(sql).run(...args);return {success:true};}})})
   }};
  let reads=0;
  const tick=()=>settleSandboxIngressReceipt({
   expected:{livemode:false,checkoutId:s.id,orderId,amountCents:19000},
   loadReceipts:async ({sessionId,orderId,limit})=>receiptDb.prepare(
    'SELECT event_id,session_id,order_id,amount_cents FROM stripe_sandbox_receipt WHERE session_id=? AND order_id=? LIMIT ?'
   ).all(sessionId,orderId,limit),
   verifyAndFinalize:id=>reportOfferPayment(id,{
    stripe:{retrieve:async key=>{assert.equal(key,s.id);reads++;return s;}},
    loadHeldOrder:async key=>(await db.query("select to_jsonb(h) v from lw_offer_events.offer_hold h where id=$1",[key])).rows[0]?.v,
    applyPaid:proof=>settle(n,proof.providerEvidence)
   })
  });
  const roster=async()=>(await db.query('select count(*)::integer n from public.registrations r join public.class_sessions s on s.id=r.class_session_id where s.source_offer_id=$1',[offer(n)])).rows[0].n;
  const confirmations=async()=>(await db.query(
   "select recipient,delivery_status,template_key from public.landerware_messages where idempotency_key like $1 order by recipient",
   ['public-order-paid:'+orderId+':%'])).rows;
  const expectedConfirmations=students(2).map(s=>({
   recipient:s.email.toLowerCase(),delivery_status:'pending',template_key:'retail-paid-confirmation-v3'
  }));
  assert.deepEqual(await tick(),{status:'awaiting_delivery'});
  assert.deepEqual(await confirmations(),[], 'Missing provider receipt cannot queue enrollment mail');
  assert.equal(reads,0);assert.equal(await roster(),0);
  for(let i=0;i<2;i++){
   assert.equal((await receiveSandboxDelivery(ingress(),env,now)).status,200);
   assert.deepEqual(await tick(),{status:'confirmed'});
   assert.equal(await roster(),2);
   assert.deepEqual(await confirmations(),expectedConfirmations,'Exact students only, once each, including after replay');
  }
  assert.equal(receiptDb.prepare('select count(*) n from stripe_sandbox_receipt').get().n,1);
  assert.equal((await db.query('select count(*)::integer n from public.class_sessions where source_offer_id=$1',[offer(n)])).rows[0].n,1);
  assert.equal((await db.query("select count(*)::integer n from public.landerware_messages where idempotency_key like $1 and delivery_status='pending'",['public-order-paid:'+orderId+':%'])).rows[0].n,2);
 }finally{receiptDb.close();}
});
