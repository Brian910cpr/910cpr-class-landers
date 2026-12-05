import {test} from 'node:test';
import assert from 'node:assert/strict';
import {reconcileMissedSandboxNotice as reconcile} from './reconcile-missed-sandbox-notice.mjs';
const order='3da27151-1b58-4bb2-9426-6c831bbd0990';
const session='cs_test_AlwaysSandbox';
const account='acct_fixture';
const course='23dfcfa7-4224-46ed-8d45-64d43d5425db';
function fixture(change={}){
 let state={id:order,checkout_id:session,state:'held',quantity:2,final_cents:19000,currency:'usd',snapshot:{course_id:course},...change.hold};
 const flags={reads:0,writes:0,seats:0,review:0};
 const deps={
  account,
  loadBoundOrder:async id=>id===order&&state?{...state}:null,
  retrieve:async id=>{
   flags.reads++;
   assert.equal(id,session);
   if(change.releaseDuringRead)state={...state,state:'unpaid_released'};
   if(change.rebind)state={...state,checkout_id:'cs_test_Rebound'};
   return {account:change.account??account,session:{id:session,mode:'payment',livemode:false,status:'complete',
      payment_status:'paid',payment_intent:'pi_fixture',client_reference_id:order,amount_total:19000,currency:'usd',
      metadata:{landerware_order_id:order,landerware_offer_order_id:order},...change.provider}};
  },
  applyPaid:async x=>{
   assert.equal(x.checkoutId,session);assert.equal(x.amountCents,19000);
   flags.writes++;
   if(state.state==='unpaid_released'){flags.review++;return {status:'payment_review'}}
   if(state.state!=='paid'){state={...state,state:'paid'};flags.seats+=2}
   return {status:'paid',classSessionId:order};
  }
 };
 return [deps,flags];
}
test('one missed notice can settle exactly its already-bound Sandbox payment; replay is a no-op',async()=>{
 const [d,f]=fixture();
 assert.deepEqual(await reconcile(d,order),{status:'confirmed'});
 assert.deepEqual(await reconcile(d,order),{status:'already_settled'});
 assert.deepEqual(f,{reads:1,writes:1,seats:2,review:0});
});
test('reject wrong provider account, live mode, altered amount, customer intent and changed binding',async()=>{
 for(const opt of [{account:'acct_wrong'},{provider:{livemode:true}},{provider:{amount_total:19001}},
   {provider:{client_reference_id:'aaaaaaaa-1111-4444-8888-aaaaaaaaaaaa'}},{rebind:true}]){
   const [d,f]=fixture(opt);
   await assert.rejects(reconcile(d,order),/binding_changed|payment_not_bound/);
   assert.equal(f.writes,0);
 }
});
test('unpaid does not release a hold; late paid goes to review; wrong course is not queried',async()=>{
 const [d1,f1]=fixture({provider:{status:'open',payment_status:'unpaid',payment_intent:null}});
 assert.deepEqual(await reconcile(d1,order),{status:'processing'});assert.equal(f1.writes,0);
 const [d2,f2]=fixture({hold:{state:'unpaid_released'}});
 assert.deepEqual(await reconcile(d2,order),{status:'payment_review'});assert.equal(f2.seats,0);
 const [d3,f3]=fixture({hold:{snapshot:{course_id:'other'}}});
 assert.deepEqual(await reconcile(d3,order),{status:'not_eligible'});assert.equal(f3.reads,0);
});

test('recovery routes paid checkout to review if the hold releases during the provider read',async()=>{
 const [d,f]=fixture({releaseDuringRead:true});
 assert.deepEqual(await reconcile(d,order),{status:'payment_review'});
 assert.deepEqual(f,{reads:1,writes:1,seats:0,review:1});
});
