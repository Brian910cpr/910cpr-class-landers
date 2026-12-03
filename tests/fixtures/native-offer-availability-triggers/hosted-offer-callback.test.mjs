import test from 'node:test';
import assert from 'node:assert/strict';
import {createHostedOfferCallback} from './hosted-offer-callback.mjs';

const id='12345678-a123-4567-b123-0123456789ab';
const course='23dfcfa7-4224-46ed-8d45-64d43d5425db';
const account='acct_SandboxFixture';
const sid='cs_test_Fixture123';
const mk=()=>({id:sid,object:'checkout.session',mode:'payment',status:'complete',payment_status:'paid',
  livemode:false,client_reference_id:id,amount_total:9500,currency:'usd',payment_intent:'pi_Fixture123',
  metadata:{landerware_order_id:id,landerware_offer_order_id:id}});
const ev=()=>({type:'checkout.session.completed',livemode:false,data:{object:mk()}});
const base=(extra={})=>({enabled:true,expectedLive:false,stripeAccount:account,
  retrieve:async()=>({account,session:mk()}),
  loadHold:async()=>({id,checkout_id:sid,state:'held',final_cents:9500,currency:'usd',quantity:1,snapshot:{course_id:course}}),
  applyPaid:async()=>({status:'paid',classSessionId:id}),...extra});
test('feature disabled catches offer payment without touching legacy, retail or skills',async()=>{
  const route=createHostedOfferCallback(base({enabled:false,retrieve:()=>assert.fail()}));
  assert.equal((await route(ev())).status,503);
  for(const m of [{landerware_order_id:id},{skills_session:'509474'},{}]){
    const e=ev(); e.data.object.metadata=m; assert.equal(await route(e),null);
  }
});
test('enabled authenticated sandbox event only settles exact paid binding',async()=>{
  const route=createHostedOfferCallback(base({applyPaid:async p=>{
    assert.equal(p.orderId,id); assert.equal(p.checkoutId,sid); assert.equal(p.amountCents,9500);
    return {status:'paid',classSessionId:id};
  }}));
  assert.equal((await route(ev())).body.status,'confirmed');
});
test('unknown mode, connected account mismatch, wrong provider account or live response cannot seat',async()=>{
  const no=()=>assert.fail();
  assert.equal((await createHostedOfferCallback(base({expectedLive:true,applyPaid:no}))(ev())).status,503);
  assert.equal((await createHostedOfferCallback(base({applyPaid:no}))({...ev(),account:'acct_Other'})).status,400);
  for(const proof of [{account:'acct_Other',session:mk()},{account,session:{...mk(),livemode:true}}])
    assert.equal((await createHostedOfferCallback(base({retrieve:async()=>proof,applyPaid:no}))(ev())).status,503);
});
test('out-of-scope course, changed totals and wrong checkout never settle or fall through',async()=>{
  for(const h of [{snapshot:{course_id:id}},{quantity:2},{checkout_id:'cs_test_Other'}]){
    const original=base(); const route=createHostedOfferCallback(base({loadHold:async()=>({...await original.loadHold(),...h}),
      applyPaid:()=>assert.fail()}));
    assert.equal((await route(ev())).status,503);
  }
});
test('acknowledges durable review; storage failure leaves Stripe retrying',async()=>{
  assert.equal((await createHostedOfferCallback(base({applyPaid:async()=>({status:'payment_review'})}))(ev())).body.status,'payment_review');
  assert.equal((await createHostedOfferCallback(base({applyPaid:async()=>{throw Error('write failed')}}))(ev())).status,503);
  for (const receipt of [null, {}, {status:'paid'}, {status:'paid',classSessionId:'invalid'}])
    assert.equal((await createHostedOfferCallback(base({applyPaid:async()=>receipt}))(ev())).status,503);
});
