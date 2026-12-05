// Private Sandbox fixture. Only verified receipts from the isolated receiver are eligible.
// Supply the same scoped adapter used by the checkout test run to re-fetch proof
// from Stripe Sandbox and finalize on the isolated LanderWare roster.
export async function settleSandboxIngressReceipt({expected,loadReceipts,verifyAndFinalize}){
 if(expected?.livemode!==false||!/^cs_test_[A-Za-z0-9]{1,250}$/.test(expected.checkoutId??'')||
    !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(expected.orderId??'')||
    expected.amountCents!==19000||typeof loadReceipts!=='function'||typeof verifyAndFinalize!=='function')
   throw Error('sandbox_scope_required');
 // Storage does not supply an API key or determine the expected session/order.
 const rows=await loadReceipts({sessionId:expected.checkoutId,orderId:expected.orderId,limit:2});
 if(!Array.isArray(rows)||rows.length>2)throw Error('sandbox_receipt_read_required');
 if(!rows.length)return {status:'awaiting_delivery'};
 if(rows.some(r=>!/^evt_[A-Za-z0-9]{1,240}$/.test(r?.event_id??'')||r.session_id!==expected.checkoutId||
     r.order_id!==expected.orderId||r.amount_cents!==expected.amountCents))throw Error('sandbox_receipt_scope_mismatch');
 const result=await verifyAndFinalize(expected.checkoutId);
 if(!['confirmed','processing','payment_review'].includes(result?.status))throw Error('sandbox_settlement_not_verified');
 return {status:result.status};
}
