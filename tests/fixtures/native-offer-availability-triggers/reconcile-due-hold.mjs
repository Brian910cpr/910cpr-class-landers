// Called by a private expiration worker, never by a browser or webhook payload.
// Adapter supplies an exclusive, durable worker claim with a fencing token,
// Stripe account context and transactional compare-and-set finalization/release.
// Payment webhook uses the same order lock; releaseUnpaid must recheck local paid evidence.
export async function reconcileDueHold(order, { now, getCheckout, expireCheckout, finalizePaid, releaseUnpaid }) {
  if (!order?.claimToken || !order.checkoutId || !Number.isSafeInteger(order.amount) ||
      order.amount <= 0 || typeof order.currency !== 'string' || typeof order.livemode !== 'boolean' ||
      typeof order.id !== 'string' || !order.id ||
      !(order.livemode ? /^cs_live_[A-Za-z0-9]+$/ : /^cs_test_[A-Za-z0-9]+$/).test(order.checkoutId) ||
      !['held','checkout_open'].includes(order.status) ||
      !Number.isFinite(Date.parse(order.holdExpiresAt)) ||
      !Number.isFinite(now) || Date.parse(order.holdExpiresAt) > now) return 'not_eligible';
  const sameCheckout = result => result?.id === order.checkoutId &&
    result.amount_total === order.amount && result.currency === order.currency &&
    result.client_reference_id === order.id && result.mode === 'payment' && result.livemode === order.livemode &&
    result.metadata?.landerware_order_id === order.id && result.metadata?.landerware_offer_order_id === order.id;
  let checkout;
  try { checkout = await getCheckout(order.checkoutId); } catch { return 'retry'; }
  if (!sameCheckout(checkout)) return 'reconcile';
  if (checkout.status === 'open' && checkout.payment_status === 'unpaid' && checkout.payment_intent === null) {
    // A payment can win between retrieving and expiring. Never infer expiry
    // from a failed request; confirm exact current provider state instead.
    try { await expireCheckout(order.checkoutId); } catch { /* reread below */ }
    try { checkout = await getCheckout(order.checkoutId); } catch { return 'retry'; }
    if (!sameCheckout(checkout)) return 'reconcile';
  }
  if (checkout.status === 'complete' && checkout.payment_status === 'paid' &&
      typeof checkout.payment_intent === 'string' && checkout.payment_intent) {
    return await finalizePaid(order, checkout) ? 'finalized' : 'retry';
  }
  if (checkout.status === 'expired' && checkout.payment_status === 'unpaid' && checkout.payment_intent === null) {
    return await releaseUnpaid(order, checkout) ? 'released' : 'retry';
  }
  return 'wait';
}
