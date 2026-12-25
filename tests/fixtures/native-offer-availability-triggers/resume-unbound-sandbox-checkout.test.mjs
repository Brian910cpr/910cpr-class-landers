import {test} from 'node:test';
import assert from 'node:assert/strict';
import {resumeUnboundSandboxCheckout} from './resume-unbound-sandbox-checkout.mjs';

const id='ee88f143-7a29-4ceb-aa8d-3ba8db50fef9',token='23b55501-eb5f-4f38-b730-ad341a230645';
const classId='23dfcfa7-4224-46ed-8d45-64d43d5425db';
function fixture() {
 const at=Date.now(),start=at-1000000,account='acct_Fixture',checkout='cs_test_Existing';
 const order={id,account,claimToken:token,livemode:false,currency:'usd',amount:19000,status:'held',
  createStartedAt:new Date(start).toISOString(),holdExpiresAt:new Date(at-1000).toISOString()};
 const session={object:'checkout.session',id:checkout,mode:'payment',amount_total:19000,currency:'usd',livemode:false,
  created:Math.floor(start/1000),status:'complete',payment_status:'paid',payment_intent:'pi_Fixture',client_reference_id:id,
  metadata:{landerware_order_id:id,landerware_offer_order_id:id}};
 const seen=[];
 let saved=null,state='held';
 const deps={account,now:at,list:async()=>({object:'list',has_more:false,data:[session]}),
  attachAndRead:async args=>{seen.push('bind');assert.deepEqual(args,{orderId:id,token,checkoutId:checkout});saved=checkout;return {orderId:id,checkoutId:saved};},
  payment:{account,loadBoundOrder:async key=>({id:key,state,checkout_id:saved,final_cents:19000,currency:'usd',quantity:2,snapshot:{course_id:classId}}),
   retrieve:async key=>{seen.push('read');assert.equal(key,checkout);return {account,session};},
   applyPaid:async proof=>{seen.push('seat');assert.equal(proof.orderId,id);assert.equal(proof.amountCents,19000);state='paid';return {status:'paid',classSessionId:classId};}}};
 return {order,deps,seen,session};
}
test('a recovered binding still needs fresh exact Stripe evidence; repeat does not reseat',async()=>{
 const {order,deps,seen}=fixture();
 assert.deepEqual(await resumeUnboundSandboxCheckout(order,deps),{status:'confirmed'});
 assert.deepEqual(await resumeUnboundSandboxCheckout(order,deps),{status:'already_settled'});
 assert.deepEqual(seen,['bind','read','seat','bind']);
});
test('ambiguity or a lost lease stops before payment processing',async()=>{
 const {order,deps,seen,session}=fixture();
 deps.list=async()=>({object:'list',has_more:false,data:[session,{...session,id:'cs_test_Second'}]});
 assert.deepEqual(await resumeUnboundSandboxCheckout(order,deps),{status:'review'});
 deps.list=async()=>({object:'list',has_more:false,data:[session]});
 deps.attachAndRead=async()=>null;
 assert.deepEqual(await resumeUnboundSandboxCheckout(order,deps),{status:'retry'});
 assert.deepEqual(seen,[]);
});
test('a wrong-account exact lookup after binding cannot seat anyone',async()=>{
 const {order,deps,seen,session}=fixture();
 deps.payment.retrieve=async()=>({account:'acct_Other',session});
 await assert.rejects(resumeUnboundSandboxCheckout(order,deps),/sandbox_notice_binding_changed/);
 assert.deepEqual(seen,['bind']);
});
