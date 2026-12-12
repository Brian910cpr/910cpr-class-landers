import { test } from 'node:test';
import assert from 'node:assert/strict';
import { reconcileDueHold } from './reconcile-due-hold.mjs';
const hold = {id:'order',checkoutId:'cs_test_RosterHold',livemode:false,claimToken:'worker',amount:7500,currency:'usd',status:'checkout_open',holdExpiresAt:'2026-12-02T16:15:00Z'};
const now=Date.parse(hold.holdExpiresAt);
const valid={id:hold.checkoutId,client_reference_id:hold.id,amount_total:hold.amount,currency:hold.currency,mode:'payment',livemode:false,metadata:{landerware_order_id:hold.id,landerware_offer_order_id:hold.id}};
const open={...valid,status:'open',payment_status:'unpaid',payment_intent:null};
const expired={...open,status:'expired'};
const paid={...valid,status:'complete',payment_status:'paid',payment_intent:'pi_test'};
const fixture=(snapshots,{fail=false,cas=true}={})=>{
  const trace=[];
  return {trace,now, getCheckout:async()=>{trace.push('get');let v=snapshots.shift();if(v instanceof Error)throw v;return v},
    expireCheckout:async()=>{trace.push('expire'); if(fail)throw Error('not open');},
    finalizePaid:async()=>{trace.push('finalize');return cas},
    releaseUnpaid:async()=>{trace.push('release');return cas}};
};
for(const [label,snapshots,opts,expected,trace] of [
 ['abandoned hold closes first',[open,expired],{},'released',['get','expire','get','release']],
 ['complete but unpaid must neither seat nor release',[{...open,status:'complete',payment_intent:'pi_pending'}],{},'wait',['get']],
 ['payment wins expiration race',[open,paid],{fail:true},'finalized',['get','expire','get','finalize']],
 ['provider timeout leaves hold intact',[open,new Error('timeout')],{},'retry',['get','expire','get']],
 ['wrong customer order or amount never changes availability',[{...expired,amount_total:6500}],{},'reconcile',['get']],
 ['mode mismatch cannot release',[{...expired,livemode:true}],{},'reconcile',['get']],
 ['missing mode cannot release',[{...expired,livemode:undefined}],{},'reconcile',['get']],
 ['mode mismatch after expiry cannot release',[open,{...expired,livemode:true}],{},'reconcile',['get','expire','get']],
 ['mismatched offer metadata cannot release',[{...expired,metadata:{...valid.metadata,landerware_offer_order_id:'wrong'}}],{},'reconcile',['get']],
 ['stale worker cannot announce release',[expired],{cas:false},'retry',['get','release']],
])test(label,async()=>{const f=fixture([...snapshots],opts);assert.equal(await reconcileDueHold(hold,f),expected);assert.deepEqual(f.trace,trace);});
test('not due does not call payment provider',async()=>{const f=fixture([]);f.now--;assert.equal(await reconcileDueHold(hold,f),'not_eligible');assert.deepEqual(f.trace,[]);});

test('order missing verified mode does not call provider',async()=>{const f=fixture([]);assert.equal(await reconcileDueHold({...hold,livemode:undefined},f),'not_eligible');assert.deepEqual(f.trace,[]);});

test('paid without a PaymentIntent neither seats nor releases',async()=>{
  const f=fixture([{...paid,payment_intent:null}]);
  assert.equal(await reconcileDueHold(hold,f),'wait');
  assert.deepEqual(f.trace,['get']);
});
test('post-expiry response for a different session or currency cannot release a hold',async()=>{
  for(const mutation of [{id:'cs_test_DifferentSession'},{currency:'cad'}]){
    const f=fixture([open,{...expired,...mutation}]);
    assert.equal(await reconcileDueHold(hold,f),'reconcile');
    assert.deepEqual(f.trace,['get','expire','get']);
  }
});
test('stale worker cannot announce paid seating when its write is refused',async()=>{
  const f=fixture([open,paid],{cas:false});
  assert.equal(await reconcileDueHold(hold,f),'retry');
  assert.deepEqual(f.trace,['get','expire','get','finalize']);
});

test('hold remains protected when provider closure lacks explicit no-payment-intent evidence',async()=>{
 for(const payment_intent of [undefined,'pi_PendingCapture',{id:'pi_PendingCapture'}]){
  for(const snapshot of [open,expired]){
   const f=fixture([{...snapshot,payment_intent}]);
   assert.equal(await reconcileDueHold(hold,f),'wait');
   assert.deepEqual(f.trace,['get'],'Do not expire a possibly settling payment or release it');
  }
  const crossed=fixture([open,{...expired,payment_intent}]);
  assert.equal(await reconcileDueHold(hold,crossed),'wait');
  assert.deepEqual(crossed.trace,['get','expire','get'],'A contradictory terminal read cannot release the hold');
 }
});

const terminalIntent = Object.freeze({id:'pi_ExpiredAttempt',object:'payment_intent',status:'canceled',
  livemode:false,amount:hold.amount,currency:hold.currency,amount_received:0,amount_capturable:0});
test('expired unpaid checkout releases only after its exact terminal intent is verified',async()=>{
 const f=fixture([{...expired,payment_intent:terminalIntent.id}]);
 f.getPaymentIntent=async id=>{assert.equal(id,terminalIntent.id);f.trace.push('get-intent');return {...terminalIntent,client_secret:'do-not-pass'}};
 f.releaseUnpaid=async (_,proof)=>{f.trace.push('release');assert.deepEqual(proof.payment_intent,terminalIntent);assert.equal(proof.checkout_payment_intent_id,terminalIntent.id);return true};
 assert.equal(await reconcileDueHold(hold,f),'released');
 assert.deepEqual(f.trace,['get','get-intent','release']);
});
test('missing, mismatched, processing, or funded intent evidence cannot release',async()=>{
 for (const [delta,answer] of [[{id:'pi_Other'},'reconcile'],[{livemode:true},'reconcile'],
  [{amount:1},'reconcile'],[{currency:'cad'},'reconcile'],[{status:'processing'},'wait'],
  [{amount_received:1},'wait'],[{amount_capturable:1},'wait'],[{amount_received:undefined},'wait']]) {
  const f=fixture([{...expired,payment_intent:terminalIntent.id}]);
  f.getPaymentIntent=async()=>{f.trace.push('get-intent');return {...terminalIntent,...delta}};
  assert.equal(await reconcileDueHold(hold,f),answer);
  assert.deepEqual(f.trace,['get','get-intent']);
 }
});
