import test from 'node:test';
import assert from 'node:assert/strict';
import {runHostedSandboxSettlement,createStripeSandboxSessionReader} from './run-hosted-sandbox-settlement.mjs';
const projectId='appgprj_fixture',checkoutId='cs_test_Receipt',orderId='10000000-0000-4000-8000-000000000000',account='acct_SandboxFixture';
const expected={account,checkoutId,orderId,amountCents:19000,livemode:false};
const columns=['event_id','session_id','order_id','amount_cents'];
const e={event_id:'evt_Receipt',session_id:checkoutId,order_id:orderId,amount_cents:19000};
const session={id:checkoutId,livemode:false,mode:'payment',status:'complete',payment_status:'paid',
 amount_total:19000,currency:'usd',payment_intent:'pi_Fixture',client_reference_id:orderId,
 metadata:{landerware_offer_order_id:orderId,landerware_order_id:orderId}};
const read=async query=>({...query,columns,has_more:false,rows:[e],
  model_projection:{next_offset:null,truncated:false,truncated_values:0,omitted_rows:0,omitted_columns:0}});
const never=async()=>assert.fail('not called for unverified evidence');
const base={expected,projectId,readTable:read,retrieveStripe:never,loadHeldOrder:never,applyPaid:never};

test('no receipt no provider read or finalizer; exact Sandbox receipt settles only after scoped provider re-fetch',async()=>{
 assert.deepEqual(await runHostedSandboxSettlement({...base,readTable:async q=>({...await read(q),rows:[]})}),{status:'awaiting_delivery'});
 const calls=[];
 const result=await runHostedSandboxSettlement({...base,
  retrieveStripe:async input=>{calls.push('provider');assert.deepEqual(input,{account,checkoutId,livemode:false});return {account,session};},
  loadHeldOrder:async key=>{calls.push('hold');assert.equal(key,orderId);return {id:orderId,checkout_id:checkoutId,state:'held',final_cents:19000,currency:'usd'};},
  applyPaid:async p=>{calls.push('roster');assert.equal(p.amountCents,19000);return {status:'paid',classSessionId:orderId};}
 });
 assert.deepEqual(result,{status:'confirmed'});
 assert.deepEqual(calls,['provider','hold','roster']);
});
test('wrong provider account, live response, or mismatched paid amount never reaches the roster',async()=>{
 for(const answer of [{account:'acct_Other',session},{account,session:{...session,livemode:true}},
  {account,session:{...session,amount_total:18999}},
  {account,session:{...session,client_reference_id:'not_the_order'}}]){
   await assert.rejects(runHostedSandboxSettlement({...base,retrieveStripe:async()=>answer}),/sandbox_provider_scope_mismatch/);
 }
 await assert.rejects(runHostedSandboxSettlement({...base,expected:{...expected,livemode:true}}),/sandbox_scope_required/);
});

test('private provider lookup pins Stripe account and strips unrelated checkout fields',async()=>{
 const scope={account,checkoutId,livemode:false};
 let reads=0;
 const reader=createStripeSandboxSessionReader({account,readStripe:async query=>{
  reads++;
  assert.deepEqual(query,{stripe_context:account,livemode:false,stripe_api_operation_id:'GetCheckoutSessionsSession',parameters:{id:checkoutId}});
  return {isError:false,structuredContent:{...session,object:'checkout.session',customer_details:{email:'omit@example.invalid'},
    metadata:{...session.metadata,unneeded:'omit'}}};
 }});
 assert.deepEqual(await reader(scope),{account,session});
 await assert.rejects(reader({...scope,account:'acct_Wrong'}),/sandbox_provider_scope_mismatch/);
 await assert.rejects(reader({...scope,checkoutId:'cs_live_Wrong'}),/sandbox_provider_scope_mismatch/);
 assert.equal(reads,1);
 const wrong=createStripeSandboxSessionReader({account,readStripe:async()=>({
   isError:false,structuredContent:{object:'checkout.session',...session,livemode:true}
 })});
 await assert.rejects(wrong(scope),/sandbox_provider_scope_mismatch/);
});
