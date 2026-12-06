// Server side only. Calendar owns inventory, canonical price and hold lifetime.
// The payment adapter never searches for a class or recalculates availability.
const ORDER=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const SESSION=/^cs_(test|live)_[a-zA-Z0-9]+$/;
const INTENT=/^pi_[a-zA-Z0-9]+$/;
function binding(hold, session) {
  return !!hold && ORDER.test(hold.id) && Number.isSafeInteger(hold.final_cents) && hold.final_cents > 0 &&
    hold.currency === 'usd' && SESSION.test(session?.id || '') && session.mode === 'payment' &&
    session.client_reference_id === hold.id && session.amount_total === hold.final_cents &&
    session.currency === hold.currency && session.metadata?.landerware_offer_order_id === hold.id &&
    session.metadata?.landerware_order_id === hold.id && (!hold.checkout_id || session.id === hold.checkout_id);
}
// Adapters: beginCreation locks the hold, durably records a stable create
// intent, and rejects expired or terminal holds. If already attached it
// returns the existing exact provider ID. bindCheckout compares and sets
// under the same lock; an ambiguous/interrupted create stays protected.
export async function beginOfferPayment(orderId,{beginCreation,bindCheckout,stripe,siteOrigin}) {
  if (!ORDER.test(orderId)) throw Error('invalid_order');
  const u=new URL(siteOrigin);
  if (u.protocol!=='https:' || u.pathname!=='/' || u.search || u.hash ||
      u.username || u.password) throw Error('checkout_configuration');
  const hold=await beginCreation(orderId);
  if (!hold || hold.id !== orderId || hold.state !== 'held' ||
      !Number.isSafeInteger(hold.final_cents) || hold.final_cents <= 0 ||
      hold.currency !== 'usd') throw Error('hold_unavailable');
  const p = new URLSearchParams({
    mode:'payment',client_reference_id:hold.id,
    // The short calendar hold does not support delayed-settlement methods.
    'payment_method_types[0]':'card',
    'line_items[0][price_data][currency]':hold.currency,
    'line_items[0][price_data][unit_amount]':String(hold.final_cents),
    'line_items[0][price_data][product_data][name]':'910CPR class registration',
    'line_items[0][quantity]':'1',
    'metadata[landerware_offer_order_id]':hold.id,
    'metadata[landerware_order_id]':hold.id,
    // Return only a Stripe-issued session marker; no mutation or proof on redirect.
    success_url:u.origin+'/register/checkout/?payment=return&checkout={CHECKOUT_SESSION_ID}',
    cancel_url:u.origin+'/register/checkout/?payment=cancel'
  });
  const session=hold.checkout_id ? await stripe.retrieve(hold.checkout_id) :
    await stripe.create(p,'calendar-offer:'+hold.id);
  let checkout;
  try { checkout=new URL(session?.url); } catch { throw Error('checkout_unavailable'); }
  const linkedCheckoutId=/^\/[cg]\/pay\/(cs_(?:test|live)_[a-zA-Z0-9]+)\/?$/.exec(checkout.pathname)?.[1];
  if (!binding(hold,session) || session.status !== 'open' || session.payment_status !== 'unpaid' ||
      checkout.origin!=='https://checkout.stripe.com' || checkout.username || checkout.password ||
      linkedCheckoutId!==session.id)
    throw Error('checkout_not_bound');
  if (!await bindCheckout(hold.id,session.id)) throw Error('checkout_not_bound');
  // Stripe's session lifetime is separate: the calendar must expire it at the
  // hold deadline, then confirm closure before returning a seat to inventory.
  return {checkoutUrl:checkout.href};
}
// Call after normal Stripe webhook signature/account checks, or a private
// provider reconciliation wake. Never trust the callback payload as payment
// evidence. applyPaid must lock and attach one canonical class, seat the
// students, and invalidate the calendar in the same database transaction.
export async function reportOfferPayment(checkoutId,{stripe,loadHeldOrder,applyPaid}) {
  if (!SESSION.test(checkoutId)) throw Error('invalid_checkout');
  const session=await stripe.retrieve(checkoutId);
  if (session?.id!==checkoutId || !ORDER.test(session.client_reference_id || ''))
    throw Error('payment_not_bound');
  const hold=await loadHeldOrder(session.client_reference_id);
  if (!binding(hold,session) || hold.checkout_id!==checkoutId) throw Error('payment_not_bound');
  if (session.status!=='complete'||session.payment_status!=='paid'||
      !INTENT.test(session.payment_intent || '')) return {status:'processing'};
  if (!['held','paid','unpaid_released'].includes(hold.state)) throw Error('payment_not_bound');
  const result=await applyPaid({orderId:hold.id,checkoutId,paymentIntentId:session.payment_intent,
    amountCents:session.amount_total,currency:session.currency,
    providerEvidence:{id:session.id,mode:session.mode,status:session.status,payment_status:session.payment_status,
      client_reference_id:session.client_reference_id,amount_total:session.amount_total,currency:session.currency,
      payment_intent:session.payment_intent,metadata:{landerware_order_id:session.metadata.landerware_order_id,
        landerware_offer_order_id:session.metadata.landerware_offer_order_id}}});
  if (result?.status==='payment_review') return {status:'payment_review'};
  if (hold.state!=='unpaid_released' && result?.status==='paid' && ORDER.test(result.classSessionId||''))
    return {status:'confirmed'};
  // Unknown output is not a durable review receipt. Keep Stripe retrying.
  throw Error('settlement_not_confirmed');
}
