// Calculation only. A live handler must load current rates and coverage on the
// server; never use prices, service-area assertions, or provider IDs from a browser.
const manual = reason => ({type: 'manual_quote', reason, booked: false});
const cents = value => Number.isSafeInteger(value) && value >= 0;

export function calculateGroupQuote(input, policy, nowMs) {
  if (!Number.isSafeInteger(nowMs) || !Number.isSafeInteger(policy?.expiresAtMs)
      || policy.expiresAtMs <= nowMs || typeof policy?.version !== 'string'
      || !policy.version || policy.currency !== 'USD' || !Array.isArray(policy.rules)) return manual('rates_unavailable');
  const autoFamilies = new Map([['aha', ['bls', 'heartsaver']],
    ['arc', ['bls', 'cpr-aed']], ['hsi', ['bls', 'cpr-aed']]]);
  if (!autoFamilies.get(input?.provider)?.includes(input.family)) return manual('custom_program');
  if (!['facility', 'bus'].includes(input?.setting) || input?.verifiedServiceZone !== true)
    return manual('location_review');
  if (!Number.isSafeInteger(input.headcount) || input.headcount <= 0 || input.headcount > 10000)
    return manual('headcount_review');
  const matches = policy.rules.filter(rule => rule?.provider === input.provider && rule.family === input.family && rule?.setting === input.setting);
  if (matches.length !== 1) return manual('package_review');
  const r = matches[0];
  if (!cents(r.baseCents) || !cents(r.additionalPersonCents) || !cents(r.included)
      || !cents(r.maxPeople) || r.maxPeople < 1 || r.included > r.maxPeople) return manual('rates_unavailable');
  if (input.headcount > r.maxPeople) return manual('headcount_review');
  const subtotalCents = r.baseCents + Math.max(0, input.headcount - r.included) * r.additionalPersonCents;
  if (!cents(subtotalCents) || subtotalCents <= 0) return manual('rates_unavailable');
  // A missing/requested date may receive an estimate, never a reservation.
  return {type:'estimate', booked:false, subtotalCents, currency:'USD',
    headcount:input.headcount, provider:input.provider, family:input.family, priceVersion:policy.version, expiresAtMs:policy.expiresAtMs};
}
