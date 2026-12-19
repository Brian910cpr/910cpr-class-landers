import test from 'node:test';
import assert from 'node:assert/strict';
import {createHmac,randomBytes} from 'node:crypto';
import {createStripeSignedTestReceiver} from './stripe-signed-test-receiver.mjs';
const hold='cce15e24-9f0a-4b00-9600-000000000011',id='cs_test_scope1';
const key='whsec_'+randomBytes(24).toString('hex');
const now=1_796_303_400_000;
function payload(overrides={}){
 return {type:'checkout.session.completed',livemode:false,data:{object:{id,object:'checkout.session',mode:'payment',
 livemode:false,payment_status:'paid',client_reference_id:hold,metadata:{landerware_order_id:hold,landerware_offer_order_id:hold}}},...overrides};
}
const req=(body,t=Math.floor(now/1000),tamper=false)=>{
 const v=createHmac('sha256',key).update(t+'.').update(body).digest('hex');
 return new Request('http://127.0.0.1/webhooks/stripe/test-offer',{method:'POST',body:tamper?body+' ':body,
  headers:{'stripe-signature':`t=${t},v1=${'0'.repeat(64)},v1=${v}`}});
};
function setup(result={status:'confirmed'}){
 let calls=0;const route=createStripeSignedTestReceiver({signingSecret:key,now:()=>now,
 scope:async s=>s.checkoutId===id&&s.holdId===hold&&s.account===null,
 report:async c=>{assert.equal(c,id);calls++;return result;}});
 return [route,()=>calls];
}
test('signed raw body reaches the exact scoped test hold; rotated signing candidates work',async()=>{
 const [route,calls]=setup();const r=await route(req(JSON.stringify(payload())));
 assert.deepEqual(await r.json(),{ok:true,status:'confirmed'});assert.equal(calls(),1);
});
test('tampered, future-dated, stale, malformed, oversized, and live requests never write',async()=>{
 const [route,calls]=setup();const t=now/1000,b=JSON.stringify(payload());
 for(const invalid of [req(b,t,true),req(b,t+301),req(b,t-301),req('{',t),req('x'.repeat(270000),t),
   req(JSON.stringify(payload({livemode:true})),t)])assert.equal((await route(invalid)).status,400);
 assert.equal(calls(),0);
});
test('unrelated test events are ignored and transient provider read is retryable',async()=>{
 const [route,calls]=setup({status:'processing'});const e=payload();
 assert.equal((await route(req(JSON.stringify({...e,account:'acct_other'})))).status,200);assert.equal(calls(),0);
 assert.equal((await route(req(JSON.stringify(e)))).status,503);assert.equal(calls(),1);
});
