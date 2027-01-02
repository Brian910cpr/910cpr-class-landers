import {test} from 'node:test';
import assert from 'node:assert/strict';
import {recoverSandboxCheckoutBinding as recover} from './recover-sandbox-checkout-binding.mjs';

const now=Date.parse('2026-12-04T19:50:00Z');
const order={id:'db99350f-2b8a-4025-84d4-e5fc9a8a53a5',claimToken:'693c8bb8-0940-4e25-88ae-52fbfb7465fd',
  amount:19000,currency:'usd',account:'acct_Fixture',livemode:false,status:'held',
  createStartedAt:'2026-12-04T19:34:59.500Z',holdExpiresAt:'2026-12-04T19:49:59.500Z'};
const pay={object:'checkout.session',id:'cs_test_Fixture',status:'complete',payment_status:'paid',
 mode:'payment',amount_total:19000,currency:'usd',livemode:false,client_reference_id:order.id,
 payment_intent:'pi_Paid',metadata:{landerware_order_id:order.id,landerware_offer_order_id:order.id},
 created:Math.floor(Date.parse(order.createStartedAt)/1000)};
const results=data=>({object:'list',has_more:false,data});
const attempt=(response=results([pay]),attachAndRead=()=>assert.fail('must not attach'),i=order)=>
 recover(i,{account:order.account,now,list:async q=>{
   assert.deepEqual(q,{account:order.account,livemode:false,limit:25,created:{gte:pay.created,lte:now/1000}});
   return response;
 },attachAndRead});
test('a unique already-paid session after a lost response is attached without settlement',async()=>{
 const res=await attempt(results([pay]),async ({orderId,token,checkoutId})=>{
   assert.equal(token,order.claimToken);return {orderId,checkoutId};
 });
 assert.equal(res,'bound_for_reconciliation');
});
test('zero results cannot reopen a hold; two matches or partial pages stop for review',async()=>{
 assert.equal(await attempt(results([])),'wait');
 assert.equal(await attempt(results([pay,{...pay,id:'cs_test_Other'}])),'review');
 assert.equal(await attempt({...results([pay]),has_more:true}),'review');
});
test('wrong Stripe mode, total, metadata, or old creation time is rejected',async()=>{
 for(const row of [{...pay,livemode:true},{...pay,amount_total:18999},
  {...pay,metadata:{landerware_order_id:order.id}},{...pay,created:pay.created-1}])
  assert.equal(await attempt(results([row])),'review');
});
test('a lost worker lease cannot be counted as attached',async()=>{
 assert.equal(await attempt(results([pay]),async()=>null),'retry');
});
