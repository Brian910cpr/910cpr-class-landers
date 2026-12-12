import test from 'node:test';
import assert from 'node:assert/strict';
import {dispatchVerifiedOfferEvent} from './offer-webhook-dispatch.mjs';
import {reportOfferPayment} from './offer-payment-bridge.mjs';
const id='12345678-a123-4567-b123-0123456789ab';
const eid='cs_test_HS209809';
const session=()=>({id:eid,object:'checkout.session',mode:'payment',status:'complete',payment_status:'paid',
 livemode:false,client_reference_id:id,amount_total:9500,currency:'usd',payment_intent:'pi_HeartSaver209809',
 metadata:{landerware_offer_order_id:id,landerware_order_id:id}});
const event=()=>({type:'checkout.session.completed',livemode:false,data:{object:session()}});
test('offer callback uses trusted hold before any old order lookup and seats once upon retry',async()=>{
 const record={id,checkout_id:eid,state:'held',final_cents:9500,currency:'usd'};
 let seatCount=0,oldPaths=0;
 const report=checkoutId=>reportOfferPayment(checkoutId,{
  stripe:{retrieve:async()=>session()},
  loadHeldOrder:async()=>record,
  applyPaid:async p=>{assert.equal(p.amountCents,9500);assert.equal(p.orderId,id);if(record.state==='held'){seatCount++;record.state='paid';}return {status:'paid',classSessionId:id};}});
 const webhook=async e=>(await dispatchVerifiedOfferEvent(e,{expectedLive:false,report}))??(++oldPaths);
 assert.equal((await webhook(event())).body.status,'confirmed');
 const duplicate=event();duplicate.type='checkout.session.async_payment_succeeded';
 assert.equal((await webhook(duplicate)).body.status,'confirmed');
 assert.equal(seatCount,1);assert.equal(oldPaths,0);
 const legacy=event();delete legacy.data.object.metadata.landerware_offer_order_id;
 assert.equal(await webhook(legacy),1);
 const retail=event();retail.data.object.metadata={landerware_order_id:'retail'};
 assert.equal(await webhook(retail),2);
});
test('early callback before binding or before provider readback retries, never falls through',async()=>{
 for(const report of [async()=>{throw Error('not bound');},async()=>({status:'processing'})])
  assert.equal((await dispatchVerifiedOfferEvent(event(),{expectedLive:false,report})).status,503);
 const r=await dispatchVerifiedOfferEvent(event(),{expectedLive:false,report:async()=>({status:'payment_review'})});
 assert.equal(r.status,200);assert.equal(r.body.status,'payment_review');
});
test('wrong or empty offer identity and wrong mode never fall through',async()=>{
 for(const updates of [{metadata:{landerware_offer_order_id:''}},{client_reference_id:'different'},
 {livemode:true},{id:'cs_live_Wrong'},{mode:'setup'}]){
  const e=event();Object.assign(e.data.object,updates);
  assert.equal((await dispatchVerifiedOfferEvent(e,{expectedLive:false,report:()=>assert.fail()})).status,400);
 }
});
test('unpaid, expired and failed events do not seat or release the hold',async()=>{
 for(const type of ['checkout.session.completed','checkout.session.expired','checkout.session.async_payment_failed']){
  const e=event();e.type=type;e.data.object.payment_status='unpaid';
  const r=await dispatchVerifiedOfferEvent(e,{expectedLive:false,report:()=>assert.fail()});
  assert.equal(r.status,200);assert.notEqual(r.body.status,'confirmed');
 }
});
