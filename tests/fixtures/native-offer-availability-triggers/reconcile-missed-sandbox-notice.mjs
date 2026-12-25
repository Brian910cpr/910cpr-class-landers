// Private staging fallback for bound checkouts only. No provider-wide scan,
// no expiry, refunds, production writes, or redirect-triggered fulfillment.
import {reportOfferPayment} from './offer-payment-bridge.mjs';
const ACCOUNT=/^acct_[A-Za-z0-9]{1,120}$/;
const SESSION=/^cs_test_[A-Za-z0-9]{1,250}$/;
const ORDER=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const HEARTSAVER='23dfcfa7-4224-46ed-8d45-64d43d5425db';

export async function reconcileMissedSandboxNotice({account,loadBoundOrder,retrieve,applyPaid},orderId) {
 if(!ACCOUNT.test(account??'')||!ORDER.test(orderId??'')||
    [loadBoundOrder,retrieve,applyPaid].some(f=>typeof f!=='function'))throw Error('invalid_sandbox_reconciliation');
 const bound=await loadBoundOrder(orderId);
 if(bound?.id!==orderId||!SESSION.test(bound.checkout_id??'')||
    !['held','unpaid_released','paid'].includes(bound.state)||bound.snapshot?.course_id!==HEARTSAVER||
    !Number.isSafeInteger(bound.quantity)||bound.quantity<1||bound.quantity>10||
    bound.final_cents!==9500*bound.quantity||bound.currency!=='usd')return {status:'not_eligible'};
 if(bound.state==='paid')return {status:'already_settled'};
 const checkoutId=bound.checkout_id;
 // reportOfferPayment's writer keeps seat and payment idempotency. Reload
 // the exact binding after Stripe responds to catch changes while in flight.
 return reportOfferPayment(checkoutId,{
   stripe:{retrieve:async id=>{
     if(id!==checkoutId)throw Error('sandbox_notice_binding_changed');
     const proof=await retrieve(id);
     if(proof?.account!==account||proof.session?.livemode!==false||proof.session.id!==checkoutId)
       throw Error('sandbox_notice_binding_changed');
     return proof.session;
   }},
   loadHeldOrder:async id=>{
     if(id!==orderId)return null;
     const fresh=await loadBoundOrder(id);
     return fresh?.id===orderId&&fresh.checkout_id===checkoutId&&fresh.snapshot?.course_id===HEARTSAVER&&
       fresh.quantity===bound.quantity&&fresh.final_cents===bound.final_cents ? fresh : null;
   },
   applyPaid
 });
}
