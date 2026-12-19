import test from 'node:test';import assert from 'node:assert/strict';
import {settleSandboxIngressReceipt as settle} from './settle-sandbox-ingress-receipt.mjs';
const expected={livemode:false,checkoutId:'cs_test_Exact01',orderId:'ee88f143-7a29-4ceb-aa8d-3ba8db50fef9',amountCents:19000};
const exact={event_id:'evt_Exact01',session_id:expected.checkoutId,order_id:expected.orderId,amount_cents:19000};
test('no hosted receipt does not pull payment or touch the roster',async()=>{
 const result=await settle({expected,loadReceipts:async scope=>{assert.deepEqual(scope,{sessionId:expected.checkoutId,orderId:expected.orderId,limit:2});return [];},verifyAndFinalize:()=>assert.fail('premature finalization')});
 assert.deepEqual(result,{status:'awaiting_delivery'});
});
test('exact receipt invokes the scoped Stripe and roster proof once per tick',async()=>{
 let calls=0;const result=await settle({expected,loadReceipts:async()=>[exact,{...exact,event_id:'evt_Exact02'}],
 verifyAndFinalize:async id=>{assert.equal(id,expected.checkoutId);calls++;return {status:'confirmed'};}});
 assert.equal(calls,1);assert.deepEqual(result,{status:'confirmed'});
});
test('scope conflicts, wrong account mode or unverified settlement fail closed',async()=>{
 let mutations=0;
 const base={expected,loadReceipts:async()=>[{...exact,amount_cents:1}],verifyAndFinalize:()=>{mutations++;return {status:'confirmed'};}};
 await assert.rejects(settle(base),/sandbox_receipt_scope_mismatch/);
 await assert.rejects(settle({...base,expected:{...expected,livemode:true}}),/sandbox_scope_required/);assert.equal(mutations,0);
 await assert.rejects(settle({...base,loadReceipts:async()=>[exact],verifyAndFinalize:async()=>({})}),/sandbox_settlement_not_verified/);
});
