// Test-only one-shot orchestration. Invoke with connector closures scoped to the
// isolated Sites project and the authorized Stripe Sandbox account. No writes to
// a real provider; the finalizer adapter must point to a disposable roster.
import {createSandboxSiteReceiptReader} from './sandbox-site-receipt-reader.mjs';
import {settleSandboxIngressReceipt} from './settle-sandbox-ingress-receipt.mjs';
import {reportOfferPayment} from './offer-payment-bridge.mjs';

export async function runHostedSandboxSettlement({expected,projectId,readTable,retrieveStripe,loadHeldOrder,applyPaid}={}) {
 if(expected?.livemode!==false||!/^acct_[A-Za-z0-9]+$/.test(expected.account??'')||
    [retrieveStripe,loadHeldOrder,applyPaid].some(fn=>typeof fn!=='function'))
   throw Error('sandbox_scope_required');
 const loadReceipts=createSandboxSiteReceiptReader({projectId,readTable});
 return settleSandboxIngressReceipt({expected,loadReceipts,verifyAndFinalize:checkoutId=>
  reportOfferPayment(checkoutId,{loadHeldOrder,applyPaid,stripe:{
   retrieve:async key=>{
    if(key!==expected.checkoutId)throw Error('sandbox_provider_scope_mismatch');
    const wrapped=await retrieveStripe({account:expected.account,checkoutId:key,livemode:false});
    if(wrapped?.account!==expected.account||wrapped.session?.livemode!==false||
       wrapped.session.id!==key||wrapped.session.client_reference_id!==expected.orderId||
       wrapped.session.amount_total!==expected.amountCents)throw Error('sandbox_provider_scope_mismatch');
    return wrapped.session;
   }
  }})
 });
}

// Adapter for the authenticated Stripe connector. The caller supplies only the
// authorized Sandbox account context, not an API key or an unscoped fetch.
export function createStripeSandboxSessionReader({account,readStripe}={}) {
 if(!/^acct_[A-Za-z0-9]+$/.test(account??'')||typeof readStripe!=='function')
  throw Error('sandbox_provider_scope_mismatch');
 return async function retrieveStripe(scope) {
  if(scope?.account!==account||scope.livemode!==false||
     !/^cs_test_[A-Za-z0-9]{1,250}$/.test(scope.checkoutId??''))
   throw Error('sandbox_provider_scope_mismatch');
  const result=await readStripe({stripe_context:account,livemode:false,
   stripe_api_operation_id:'GetCheckoutSessionsSession',parameters:{id:scope.checkoutId}});
  const s=result?.structuredContent;
  if(result?.isError!==false||s?.object!=='checkout.session'||s.id!==scope.checkoutId||s.livemode!==false)
   throw Error('sandbox_provider_scope_mismatch');
  return {account,session:{
   id:s.id,livemode:false,mode:s.mode,status:s.status,payment_status:s.payment_status,
   client_reference_id:s.client_reference_id,amount_total:s.amount_total,currency:s.currency,
   payment_intent:s.payment_intent,metadata:{
    landerware_offer_order_id:s.metadata?.landerware_offer_order_id,landerware_order_id:s.metadata?.landerware_order_id
   }
  }};
 };
}
