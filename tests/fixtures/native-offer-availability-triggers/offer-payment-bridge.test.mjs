import test from 'node:test';
import assert from 'node:assert/strict';
import {beginOfferPayment,reportOfferPayment} from './offer-payment-bridge.mjs';
const id='cce15e24-9f0a-4b00-9600-000000000001',checkoutId='cs_test_mock790';
const order={id,final_cents:7500,currency:'usd',state:'held',checkout_id:null};
const checkout={id:checkoutId,mode:'payment',client_reference_id:id,amount_total:7500,currency:'usd',
  metadata:{landerware_offer_order_id:id,landerware_order_id:id},status:'open',payment_status:'unpaid',url:'https://checkout.stripe.com/c/pay/'+checkoutId};
test('shared checkout accepts the amount from the committed calendar hold',async()=>{
 let bound=null;const keys=[];
 const result=await beginOfferPayment(id,{siteOrigin:'https://www.910cpr.com',
  beginCreation:async()=>order,bindCheckout:async (o,c)=>{bound=[o,c];return true},
  stripe:{create:async (p,k)=>{keys.push(k);assert.equal(p.get('payment_method_types[0]'),'card');assert.equal(p.has('payment_method_types[1]'),false);assert.equal(p.get('line_items[0][price_data][unit_amount]'),'7500');assert.equal(p.get('metadata[landerware_order_id]'),id);return checkout}}});
 assert.deepEqual(bound,[id,checkoutId]);assert.deepEqual(keys,['calendar-offer:'+id]);
 assert.equal(result.checkoutUrl,checkout.url);
});
test('payment requires exact Stripe amount and recorded order binding',async()=>{
 const d={stripe:{retrieve:async()=>({...checkout,amount_total:7000})},
  loadHeldOrder:async()=>({...order,checkout_id:checkoutId}),applyPaid:async()=>{assert.fail('unbound payment')}};
 await assert.rejects(reportOfferPayment(checkoutId,d),/payment_not_bound/);
});
test('verified Stripe completion must produce an actual class before confirmation',async()=>{
 const paid={...checkout,status:'complete',payment_status:'paid',payment_intent:'pi_example1'};
 const d={stripe:{retrieve:async()=>paid},loadHeldOrder:async()=>({...order,checkout_id:checkoutId}),
  applyPaid:async p=>{assert.equal(p.orderId,id);assert.equal(p.amountCents,7500); assert.equal(p.providerEvidence.metadata.landerware_order_id,id);return {status:'paid'}}};
 await assert.rejects(reportOfferPayment(checkoutId,d),/settlement_not_confirmed/);
 d.applyPaid=async()=>({status:'paid',classSessionId:'cce15e24-9f0a-4b00-9600-000000000002'});
 assert.equal((await reportOfferPayment(checkoutId,d)).status,'confirmed');
 d.loadHeldOrder=async()=>({...order,checkout_id:checkoutId,state:'unpaid_released'});
 d.applyPaid=async({providerEvidence})=>{assert.equal(providerEvidence.payment_status,'paid');return {status:'payment_review'}};
 assert.equal((await reportOfferPayment(checkoutId,d)).status,'payment_review');
});
test('provider checkout handoff accepts familiar Stripe forms only for the exact Session ID',async()=>{
 let bound=0;
 const hooks={siteOrigin:'https://www.910cpr.com',beginCreation:async()=>order,bindCheckout:async()=>{bound++;return true;}};
 for (const route of ['c','g']){
   const url='https://checkout.stripe.com/'+route+'/pay/'+checkoutId+'#fixture';
   const x=await beginOfferPayment(id,{...hooks,stripe:{create:async()=>({...checkout,url})}});
   assert.equal(x.checkoutUrl,url);
 }
 for (const url of ['https://checkout.stripe.com/g/pay/cs_test_Other',
  'https://checkout.stripe.com/c/pay/cs_live_Mock',
  'https://checkout.stripe.com/marketing/'+checkoutId]){
   await assert.rejects(beginOfferPayment(id,{...hooks,stripe:{create:async()=>({...checkout,url})}}),/checkout_not_bound/);
 }
 assert.equal(bound,2);
});
