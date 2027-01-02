import {test} from 'node:test';
import assert from 'node:assert/strict';
import {runSandboxRecoveryTick as run} from './run-sandbox-recovery-tick.mjs';
const account='acct_testfixture',order='3da27151-1b58-4bb2-9426-6c831bbd0990',checkout='cs_test_OnlyThisOrder';
const now=1796397000000;
const hold={id:order,checkout_id:checkout,state:'held',quantity:2,final_cents:19000,currency:'usd',
 snapshot:{course_id:'23dfcfa7-4224-46ed-8d45-64d43d5425db'}};
function testDeps({attempt=1,leaseSaved=true,override={},provider='paid'}={}){
 const states=[],calls={read:0,write:0};
 const deps={enabled:true,account,clock:()=>now,
   claimDue:async lease=>{assert.equal(lease.limit,3);return [{orderId:order,token:lease.token,attempt,...override}];},
   recordAttempt:async info=>{states.push(info);return leaseSaved;},
   payment:{account,loadBoundOrder:async id=>id===order?hold:null,
     retrieve:async id=>{
       assert.equal(id,checkout);calls.read++;
       if(provider==='offline')throw Error('credential and details should not be emitted');
       const mode=provider==='live';
       return {account,session:{id:checkout,livemode:mode,mode:'payment',status:'complete',payment_status:provider==='pending'?'unpaid':'paid',
         payment_intent:'pi_fixture',amount_total:19000,currency:'usd',client_reference_id:order,
         metadata:{landerware_order_id:order,landerware_offer_order_id:order}}};
     },
     applyPaid:async ()=>{calls.write++;return {status:'paid',classSessionId:order};}
   }
 };
 return {deps,states,calls};
}
test('worker is disabled by default and rejects a foreign lease before payment inspection',async ()=>{
 assert.deepEqual(await run(),{status:'disabled',attempts:[]});
 const f=testDeps({override:{token:'other'}});
 await assert.rejects(run(f.deps),/invalid_sandbox_recovery_leases/);
 assert.deepEqual(f.calls,{read:0,write:0});
});
test('transient upstream faults are retried with bounded delay then parked for review',async ()=>{
 for(const [attempt,outcome,nextAt] of [[1,'retry',now+15000],[2,'retry',now+30000],[5,'review',null]]){
   const f=testDeps({provider:'offline',attempt});
   assert.deepEqual(await run(f.deps),{status:'checked',attempts:[outcome]});
   assert.equal(f.states[0].nextAt,nextAt);
   assert.doesNotMatch(JSON.stringify(f.states),/credential/);
   assert.deepEqual(f.calls,{read:1,write:0});
 }
});
test('only a bound test payment can seat; unpaid is retried and a live result goes to review',async ()=>{
 for(const [provider,outcome,writes] of [['pending','retry',0],['live','review',0],['paid','done',1]]){
   const f=testDeps({provider});
   assert.deepEqual(await run(f.deps),{status:'checked',attempts:[outcome]});
   assert.equal(f.calls.write,writes);
 }
});
test('a stale lease cannot record a successful attempt as acknowledged',async ()=>{
 const f=testDeps({leaseSaved:false});
 assert.deepEqual(await run(f.deps),{status:'checked',attempts:['lease_lost']});
});
