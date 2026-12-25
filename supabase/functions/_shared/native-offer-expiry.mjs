// Draft adapter boundary; no production route or Stripe client is configured here.
// read/expire must be bound to the same authenticated Stripe sandbox account.
export async function resolveNativeOfferExpiry({hold, now, read, expire}) {
  const result = (action, reason) => ({action, reason});
  const pending = (reason) => result('protect_hold',reason);
  if (!Number.isSafeInteger(now) || !Number.isSafeInteger(hold?.expires) ||
      !Number.isSafeInteger(hold?.subtotal) || hold.subtotal <= 0 ||
      typeof hold.currency !== 'string' || !/^cs_test_[A-Za-z0-9]+$/.test(hold.provider ?? ''))
    return pending('invalid_binding');
  if (now < hold.expires) return pending('not_due');
  // Only provider-controlled fields from authenticated retrieval/expiration
  // are authoritative. Recovery links and Payment Links are not supported.
  function classify(s) {
    if (s?.object !== 'checkout.session' || s.id !== hold.provider ||
        s.livemode !== false || s.mode !== 'payment' ||
        s.amount_total !== hold.subtotal || s.currency !== hold.currency ||
        s.payment_link !== null || s.recovered_from !== null ||
        !(s.after_expiration === null || s.after_expiration?.recovery?.enabled === false))
      return pending('provider_mismatch');
    if (s.status === 'complete' && s.payment_status === 'paid')
      return result('verify_settlement','provider_reports_paid');
    if (s.status === 'expired' && s.payment_status === 'unpaid')
      return result('release_unpaid','provider_expired_unpaid');
    if (s.status === 'open' && s.payment_status === 'unpaid')
      return pending('provider_open');
    return pending('provider_not_terminal_unpaid');
  }
  async function retrieve() {
    try { return classify(await read(hold.provider)); }
    catch { return pending('provider_unavailable'); }
  }
  const first=await retrieve();
  if (first.reason !== 'provider_open') return first;
  let second;
  try { second=classify(await expire(hold.provider)); }
  catch { return retrieve(); } // Lost response or payment beat Expire.
  if (second.action !== 'protect_hold') return second;
  return retrieve(); // Ambiguous responses never authorize a release alone.
}
