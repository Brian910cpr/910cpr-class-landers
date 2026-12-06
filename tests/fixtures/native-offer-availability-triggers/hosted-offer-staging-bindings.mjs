// Isolated staging only. Pass the dedicated sandbox credential and a private
// query function that resolves after the statement commits. No production DSN
// discovery, public RPC, or automatic activation.
import {createHostedOfferCallback} from './hosted-offer-callback.mjs';
import {stripeTestModeClient} from './stripe-test-mode-client.mjs';

const READ_HOLD = 'select id, checkout_id, state, final_cents, currency, quantity, snapshot from lw_offer_events.offer_hold where id = $1::uuid';
const APPLY_PAID = 'select lw_offer_events.apply_offer_paid($1::uuid, $2::jsonb) as receipt';
export function createStagingOfferHandler({enabled, stripeAccount, sandboxKey, query, fetcher}) {
  const base={enabled, expectedLive:false, stripeAccount};
  if(enabled!==true || typeof query!=='function') return createHostedOfferCallback(base);
  let stripe;
  try { stripe=stripeTestModeClient(sandboxKey,fetcher); }
  catch { return createHostedOfferCallback(base); }
  return createHostedOfferCallback({
    ...base,
    retrieve:id=>stripe.retrieveForAccount(id,stripeAccount),
    loadHold:async id=>(await query(READ_HOLD,[id])).rows[0]??null,
    applyPaid:async ({orderId,providerEvidence})=>(await query(APPLY_PAID,[orderId,JSON.stringify(providerEvidence)])).rows[0]?.receipt
  });
}
