import test from 'node:test';
import {Worker} from 'node:worker_threads';
import assert from 'node:assert/strict';
import {mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {openFixture} from './helpers/offer-lifecycle-fixture.mjs';
import {offerRef} from '../supabase/functions/_shared/native-offer-admission.mjs';
const now=Date.parse('2026-11-28T23:00:00Z'), start=Date.parse('2026-12-01T15:00:00Z');
const locationId='11111111-2222-4333-8444-555555555555',clientId='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
async function admitted(edits={}){
 const a={course:'210549',clientId,locationId,room:'Room-B',instructor:'fixture-qualified',start,
  occupiedFrom:start,occupiedUntil:start+60*60_000,priceCents:5500,seatLimit:2,holdUntil:now+15*60_000,...edits};
 return {...a, offerRef:await offerRef(a)};
}
function fixture(t) {
 const d=mkdtempSync(join(tmpdir(),'lw-hold-'));
 const f=openFixture(join(d,'fixture.db')), other=openFixture(join(d,'fixture.db'));
 t.after(()=>{f.db.close();other.db.close();rmSync(d,{recursive:true,force:true});});
 const tally=(table)=>f.db.prepare('SELECT COUNT(*) AS count FROM '+table).get().count;
 return {...f,other,tally,filename:join(d,'fixture.db')};
}
const order=(intent,seats=1)=>({intent,seats,now});
const paid=(provider,event='evt-'+provider)=>({provider,event,verified:true,status:'paid',amount:5500,currency:'usd'});
function payable(f, intent, provider) {f.bindProvider(intent,provider,f.startProvider(intent,now));}

test('UUID-keyed offer holds capacity without a class, then two paid seats share one class',async t=>{
 const f=fixture(t), a=await admitted();
 assert.match(a.offerRef,/^lw-offer-v2-[0-9a-f]{64}$/);
 f.reserve(a,order('one')); f.other.reserve(a,order('two'));
 assert.equal(f.tally('session'),0); assert.equal(f.tally('enrollment'),0); assert.equal(f.tally('outbox'),0);
 assert.throws(()=>f.other.reserve(a,order('three')),/capacity/);
 payable(f,'one','cs_1'); payable(f.other,'two','cs_2');
 assert.deepEqual(f.finalize('one',paid('cs_1')),f.other.finalize('one',paid('cs_1')));
 f.other.finalize('two',paid('cs_2'));
 assert.equal(f.tally('session'),1); assert.equal(f.tally('enrollment'),2); assert.equal(f.tally('outbox'),4);
});
test('same room or instructor conflicts across clients, including while provider can still collect',async t=>{
 const f=fixture(t), a=await admitted();
 const b=await admitted({clientId:'another-tenant',locationId:'GE-ACE',room:'another-room'});
 const c=await admitted({clientId:'another-tenant',locationId:'GE-ACE',instructor:'another-instructor'});
 f.reserve(a,order('one')); payable(f,'one','cs_1');
 for(const plan of [b,c])assert.throws(()=>f.other.reserve({...plan,holdUntil:now+17*60_000},{...order('two'),now:now+16*60_000}),/conflicting_offer/);
 assert.throws(()=>f.closeUnpaid('one',{now:now+16*60_000}),/payment_may_still_arrive/);
 f.finalize('one',paid('cs_1'));
 assert.equal(f.tally('session'),1);
});
test('unopened hold expiry and conclusively unpaid provider timeout leave no class',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one',2));
 const expired=now+16*60_000;
 f.closeUnpaid('one',{now:expired});
 assert.equal(f.held('one').state,'released');
 f.reserve({...a,holdUntil:expired+60000},{...order('two'),now:expired});
 const key=f.startProvider('two',expired);
 assert.throws(()=>f.closeUnpaid('two',{now:expired+120000}),/payment_may_still_arrive/);
 f.bindProvider('two','cs_2',key);
 f.closeUnpaid('two',{now:expired+120000,verified:true,status:'expired_unpaid',provider:'cs_2'});
 assert.throws(()=>f.finalize('two',paid('cs_2')),/payment_reconciliation/);
 for(const name of ['session','enrollment','outbox'])assert.equal(f.tally(name),0);
});
test('wrong amount, provider, or unverified payment cannot finalize; changed intent cannot reuse a hold',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one'));
 assert.throws(()=>f.reserve(a,order('one',2)),/idempotency_conflict/);
 assert.equal(f.reserve(a,order('one')).intent,'one');
 payable(f,'one','cs_1');
 for(const proof of [paid('cs_2'),{...paid('cs_1'),amount:1},{...paid('cs_1'),verified:false}])
   assert.throws(()=>f.finalize('one',proof),/wrong_payment/);
 assert.equal(f.tally('session'),0);
});
test('two separate concurrent writers cannot both hold the same constrained room',async t=>{
 const f=fixture(t);
 const fixtures=new URL('./helpers/offer-lifecycle-fixture.mjs',import.meta.url).href;
 const source=`
  import {workerData,parentPort} from 'node:worker_threads';
  import {openFixture} from ${JSON.stringify(fixtures)};
  const f=openFixture(workerData.filename);
  parentPort.postMessage('ready');
  parentPort.once('message',()=>{
    try{f.reserve(workerData.offer,workerData.order);parentPort.postMessage('held')}
    catch(e){parentPort.postMessage(e.message)}
    finally{f.db.close()}
  });
 `;
 const a=await admitted(), b=await admitted({course:'209806',instructor:'alternate'});
 const workers=[a,b].map((offer,i)=>new Worker(new URL('data:text/javascript,'+encodeURIComponent(source)),
  {workerData:{filename:f.filename,offer,order:order('race-'+i)}}));
 t.after(async()=>{await Promise.all(workers.map(w=>w.terminate()));});
 function receive(w){return new Promise((resolve,reject)=>{w.once('message',resolve);w.once('error',reject);});}
 assert.deepEqual(await Promise.all(workers.map(receive)),['ready','ready']);
 const results=Promise.all(workers.map(receive));
 workers.forEach(w=>w.postMessage('run'));
 assert.deepEqual((await results).sort(),['conflicting_offer','held']);
 assert.equal(f.tally('session'),0);assert.equal(f.tally('hold'),1);
});

test('alternate verified paid events are recorded but never redeliver enrollment or outbox',async t=>{
 const f=fixture(t), a=await admitted();
 for (const id of ['one','two']) {
   f.reserve(a,order(id));
   payable(f,id,'cs_'+id);
 }
 const first=f.finalize('one',paid('cs_one','evt_first'));
 assert.deepEqual(f.other.finalize('one',paid('cs_one','evt_later')),first);
 assert.equal(f.tally('session'),1);
 assert.equal(f.tally('enrollment'),1);
 assert.equal(f.tally('outbox'),2);
 assert.equal(f.tally('event'),2);
 assert.throws(()=>f.finalize('two',paid('cs_two','evt_later')),/duplicate_event_conflict/);
 assert.equal(f.held('two').state,'payable');
 f.finalize('two',paid('cs_two','evt_two'));
 assert.equal(f.tally('session'),1);
 assert.equal(f.tally('enrollment'),2);
 assert.equal(f.tally('outbox'),4);
});

test('failed instructor outbox insert rolls back class and payment event; provider retry completes once',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one'));
 payable(f,'one','cs_1');
 f.db.exec(`CREATE TRIGGER fail_instructor BEFORE INSERT ON outbox
   WHEN NEW.kind='instructor' BEGIN SELECT RAISE(ABORT,'fixture_outbox_failure'); END;`);
 assert.throws(()=>f.finalize('one',paid('cs_1')),/fixture_outbox_failure/);
 for(const name of ['session','event','enrollment','outbox']) assert.equal(f.tally(name),0);
 assert.equal(f.other.held('one').state,'payable');
 f.db.exec('DROP TRIGGER fail_instructor');
 assert.deepEqual(f.other.finalize('one',paid('cs_1')),f.finalize('one',paid('cs_1')));
 assert.equal(f.tally('event'),1);
 assert.equal(f.tally('session'),1);
 assert.equal(f.tally('enrollment'),1);
 assert.equal(f.tally('outbox'),2);
});

test('verified payment after an independently imported conflicting class requires reconciliation',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one')); payable(f,'one','cs_1');
 // Represents a commitment from a different source that did not use reserve().
 f.other.db.prepare('INSERT INTO session VALUES(?,?,?,?,?,?)').run('external-class',a.room,'other-instructor',a.occupiedFrom,a.occupiedUntil,2);
 assert.throws(()=>f.finalize('one',paid('cs_1')),/payment_reconciliation/);
 assert.equal(f.held('one').state,'payable');
 assert.equal(f.tally('session'),1);
 for(const name of ['event','enrollment','outbox']) assert.equal(f.tally(name),0);
 // After the independent commitment is explicitly resolved, provider retry is safe.
 f.other.db.prepare('DELETE FROM session WHERE ref=?').run('external-class');
 assert.equal(f.finalize('one',paid('cs_1')).seats,1);
 assert.equal(f.tally('session'),1);assert.equal(f.tally('enrollment'),1);assert.equal(f.tally('outbox'),2);
});

test('independent same-occurrence roster addition cannot silently oversell protected seats',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one'));payable(f,'one','cs_1');
 f.other.db.prepare('INSERT INTO session VALUES(?,?,?,?,?,?)').run(a.offerRef,a.room,a.instructor,a.occupiedFrom,a.occupiedUntil,2);
 // Simulate an independent enrollment on the same class, outside the hold path.
 f.other.db.exec("INSERT INTO hold SELECT 'external-order',ref,room,instructor,starts,ends,max_seats,2,11000,currency,expires,'external-provider','paid' FROM hold WHERE intent='one'");
 f.other.db.prepare('INSERT INTO enrollment VALUES(?,?,?)').run('external-order',a.offerRef,2);
 assert.throws(()=>f.finalize('one',paid('cs_1')),/payment_reconciliation/);
 assert.equal(f.held('one').state,'payable');
 assert.equal(f.tally('session'),1);assert.equal(f.tally('enrollment'),1);
 assert.equal(f.tally('event'),0);assert.equal(f.tally('outbox'),0);
});

test('provider timeout reuses the persisted retry key; stale openings never initiate a new request',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one')); f.reserve(a,order('two'));
 const key=f.startProvider('one',now);
 const secondKey=f.other.startProvider('two',now);
 assert.notEqual(key,secondKey);
 assert.equal(f.other.startProvider('one',now+60_000),key);
 assert.throws(()=>f.other.bindProvider('one','cs_one',secondKey),/wrong_payment/);
 assert.throws(()=>f.other.startProvider('one',a.holdUntil),/not_held/);
 assert.throws(()=>f.closeUnpaid('one',{now:a.holdUntil}),/payment_may_still_arrive/);
 // An exact response from the original request can still be reconciled.
 f.other.bindProvider('one','cs_one',key);
 f.bindProvider('one','cs_one',key);
 assert.throws(()=>f.bindProvider('one','cs_wrong',key),/not_opening/);
 f.finalize('one',paid('cs_one'));
 f.other.bindProvider('one','cs_one',key);
 assert.equal(f.tally('session'),1);
 assert.equal(f.tally('enrollment'),1);
 assert.equal(f.tally('outbox'),2);
});

test('early verified paid event waits for authoritative provider binding and can replay exactly once',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one'));
 const proof=paid('cs_1');
 const key=f.startProvider('one',now);
 assert.throws(()=>f.other.finalize('one',{...proof,verified:false}),/wrong_payment/);
 assert.throws(()=>f.other.finalize('one',{...proof,amount:1}),/wrong_payment/);
 assert.throws(()=>f.other.finalize('one',proof),/provider_binding_pending/);
 for(const table of ['session','event','enrollment','outbox'])assert.equal(f.tally(table),0);
 assert.equal(f.held('one').state,'opening');
 assert.throws(()=>f.closeUnpaid('one',{now:a.holdUntil}),/payment_may_still_arrive/);
 f.bindProvider('one','cs_1',key);
 assert.throws(()=>f.other.finalize('one',paid('cs_unrelated')),/wrong_payment/);
 assert.deepEqual(f.other.finalize('one',proof),f.finalize('one',proof));
 assert.equal(f.tally('event'),1);
 assert.equal(f.tally('session'),1);
 assert.equal(f.tally('enrollment'),1);
 assert.equal(f.tally('outbox'),2);
});
test('repeat checkout request cannot mutate a held offer with the same public identity',async t=>{
 const f=fixture(t), a=await admitted();
 f.reserve(a,order('one'));
 for(const edits of [{occupiedUntil:a.occupiedUntil+60000},{room:'Room-C'},{instructor:'alternate'},{seatLimit:3}]) {
   const changed=await admitted(edits);
   assert.equal(changed.offerRef,a.offerRef);
   assert.throws(()=>f.other.reserve(changed,order('one')),/idempotency_conflict/);
 }
 const replay=f.other.reserve({...a,holdUntil:a.holdUntil+30000},order('one'));
 assert.equal(replay.expires,a.holdUntil);
 assert.equal(replay.ends,a.occupiedUntil);
 assert.equal(f.tally('hold'),1);
});


test('15-minute cutoff expires exact Stripe checkout before reopening inventory',async t=>{
 const f=fixture(t), a=await admitted();
 const id='cs_test_FixtureOne', hold=()=>f.held('one');
 f.reserve(a,order('one'));payable(f,'one',id);
 const {resolveNativeOfferExpiry}=await import('../supabase/functions/_shared/native-offer-expiry.mjs');
 const s={object:'checkout.session',id,livemode:false,mode:'payment',amount_total:5500,currency:'usd',
    payment_link:null,recovered_from:null,after_expiration:null,status:'open',payment_status:'unpaid'};
 const calls=[];
 const read=async key=>{calls.push(['read',key]);return s;};
 const expire=async key=>{calls.push(['expire',key]);return {...s,status:'expired'};};
 assert.equal((await resolveNativeOfferExpiry({hold:hold(),now:a.holdUntil-1,read,expire})).reason,'not_due');
 assert.deepEqual(calls,[]);
 const verdict=await resolveNativeOfferExpiry({hold:hold(),now:a.holdUntil,read,expire});
 assert.deepEqual(verdict,{action:'release_unpaid',reason:'provider_expired_unpaid'});
 assert.deepEqual(calls,[['read',id],['expire',id]]);
 f.closeUnpaid('one',{now:a.holdUntil,verified:true,status:'expired_unpaid',provider:id});
 assert.equal(f.held('one').state,'released');
 assert.equal(f.tally('session'),0); assert.equal(f.tally('enrollment'),0); assert.equal(f.tally('outbox'),0);
 const b=await admitted({course:'209806',holdUntil:a.holdUntil+900000});
 f.other.reserve(b,{intent:'replacement',now:a.holdUntil,seats:1});
});

test('expiry protects pending payment or broken provider binding, handles lost expiry response',async()=>{
 const {resolveNativeOfferExpiry}=await import('../supabase/functions/_shared/native-offer-expiry.mjs');
 const id='cs_test_FixtureTwo', args={hold:{provider:id,subtotal:5500,currency:'usd',expires:100},now:100};
 const s={object:'checkout.session',id,livemode:false,mode:'payment',amount_total:5500,currency:'usd',
    payment_link:null,recovered_from:null,after_expiration:null,status:'open',payment_status:'unpaid'};
 for(const override of [{livemode:true},{id:'cs_test_Other'},{amount_total:5400},{currency:'cad'},
     {after_expiration:{recovery:{enabled:true}}},{recovered_from:'cs_test_Other'},
     {payment_link:'plink_other'},{status:'complete'},{status:'expired',payment_status:'paid'}]){
   let attempted=false;
   const verdict=await resolveNativeOfferExpiry({...args,read:async()=>({...s,...override}),expire:async()=>{attempted=true;}});
   assert.equal(verdict.action,'protect_hold');assert.equal(attempted,false);
 }
 for(const [snapshot,expected] of [[{...s,status:'expired'},'release_unpaid'],
      [{...s,status:'complete',payment_status:'paid'},'verify_settlement'],
      [{...s,status:'complete'},'protect_hold'],[s,'protect_hold'],[null,'protect_hold']]){
   let count=0;
   assert.equal((await resolveNativeOfferExpiry({...args,
      read:async()=>{if(++count===1)return s;if(!snapshot)throw Error('timeout');return snapshot;},
      expire:async()=>{throw Error('ambiguous response');}})).action,expected);
   assert.equal(count,2);
 }
});
