// Test-only shared boundary for calendar -> checkout. Not a route or a hold store.
import { admitNativeOffer, offerRef, OFFER } from './native-offer-admission.mjs';

const SITE = 'https://www.910cpr.com';
const deny = reason => ({ ok: false, reason });

export function offerCheckoutURL(ref, activation) {
  if (activation !== 'test' || typeof ref !== 'string' || !OFFER.test(ref)) return null;
  // This describes the protected integration contract only. No live handler is wired.
  return '/register/?offer=' + ref;
}

export function checkoutOfferSelection(value) {
  let u;
  try { u = new URL(value, SITE); } catch { return null; }
  if (u.origin !== SITE || u.pathname !== '/register/' || u.username || u.password || u.hash) return null;
  const q = [...u.searchParams];
  if (q.length !== 1 || q[0][0] !== 'offer' || !OFFER.test(q[0][1])) return null;
  return q[0][1];
}

// resolveCurrent must query the server's current canonical index within its
// capacity/occupancy transaction when used for reservation. No browser-supplied
// price, course, start, room, instructor, session or source hash is authoritative.
export async function resolveCheckoutOffer({ activation, selection, resolveCurrent, authorizedClientId, now }) {
  if (activation !== 'test') return deny('disabled');
  const ref = checkoutOfferSelection(selection);
  if (!ref || typeof resolveCurrent !== 'function') return deny('invalid_offer');
  const row = await resolveCurrent(ref);
  if (!row || !authorizedClientId || row.offer?.clientId !== authorizedClientId ||
      row.public !== true || typeof row.courseLabel !== 'string' ||
      !row.courseLabel.trim() || typeof row.locationLabel !== 'string' || !row.locationLabel.trim() ||
      !['usd'].includes(row.currency) || await offerRef(row.offer) !== ref) return deny('offer_unavailable');
  const result = await admitNativeOffer({activation, offer:row.offer, requestedRef:ref,
    evidence:row.evidence, lockedRevision:row.lockedRevision, now});
  if (!result.ok) return result;
  const a = result.admission;
  // The customer review view deliberately has no instructor/resource IDs, room
  // technical identifiers, evidence, active order, selection type, or class ID.
  return {ok:true, quote:{
    offerId:ref, course:row.courseLabel, location:row.locationLabel,
    startsAt:new Date(a.startsAt).toISOString(), endsAt:new Date(a.endsAt).toISOString(),
    priceCents:a.priceCents, currency:row.currency,
    paymentReady:false,
  }};
}
