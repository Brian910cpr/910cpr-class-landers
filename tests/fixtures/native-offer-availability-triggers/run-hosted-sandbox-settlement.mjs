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
