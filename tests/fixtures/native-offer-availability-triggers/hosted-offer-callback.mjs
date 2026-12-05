// Candidate Edge adapter. Stage against the installed webhook source; do not deploy this fixture.
import { dispatchVerifiedOfferEvent } from './offer-webhook-dispatch.mjs';
import { reportOfferPayment } from './offer-payment-bridge.mjs';

const COURSE = '23dfcfa7-4224-46ed-8d45-64d43d5425db';
const BLOCKED = {status:503,body:{ok:false,error:'Offer payment reconciliation pending'}};
const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const SESSION = /^cs_test_[a-zA-Z0-9]{1,250}$/;

export function createHostedOfferCallback({enabled, expectedLive, stripeAccount, retrieve, loadHold, applyPaid}) {
  // Call solely after the installed handler verifies Stripe's raw signature.
  // Unknown, disabled or failed offer handling is never a legacy/retail event.
  return async event => {
    const metadata = event?.data?.object?.metadata;
    if (!metadata || !Object.hasOwn(metadata,'landerware_offer_order_id')) return null;
    if (enabled !== true || expectedLive !== false || !/^acct_[a-zA-Z0-9]{1,120}$/.test(stripeAccount??'') ||
        [retrieve,loadHold,applyPaid].some(fn=>typeof fn!=='function')) return BLOCKED;
    if (event.account != null && event.account !== stripeAccount) {
      return {status:400,body:{ok:false,error:'Invalid offer payment evidence'}};
    }
    return dispatchVerifiedOfferEvent(event,{expectedLive:false,report: checkoutId=>reportOfferPayment(checkoutId,{
      stripe:{retrieve: async id=>{
        if (!SESSION.test(id)) throw Error('payment_not_bound');
        // Adapter must authenticate and verify which Stripe account served the session.
        const proof = await retrieve(id);
        if (proof?.account !== stripeAccount || proof.session?.livemode !== false || proof.session?.id !== id)
          throw Error('payment_not_bound');
        return proof.session;
      }},
      loadHeldOrder: async id=>{
        if (!UUID.test(id)) return null;
        const h = await loadHold(id);
        if (h?.snapshot?.course_id !== COURSE || h.checkout_id !== checkoutId ||
            !Number.isSafeInteger(h.quantity) || h.quantity < 1 || h.final_cents !== h.quantity * 9500) return null;
        return h;
      },
      applyPaid
    })});
  };
}
