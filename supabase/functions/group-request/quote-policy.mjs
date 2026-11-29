// Calculation only. A live handler must load current rates and coverage on the
// server; never use prices, service-area assertions, or provider IDs from a browser.
const manual = reason => ({type: 'manual_quote', reason, booked: false});
const cents = value => Number.isSafeInteger(value) && value >= 0;

const BLS_GROUP = Object.freeze({courseKey:'aha-bls-group', durationMinutes:300, instructorCents:35000, cardsAndSuppliesUnitCents:2000});
// Approved BLS Group quote amounts. A current trusted catalog still has to
// attest the exact rate; a mismatch must stay manual instead of silently repricing.
const AHA_BLS_MATERIALS = Object.freeze({
  book:Object.freeze({sku:'25-1102',unitCents:2020}),
  heartcode:Object.freeze({sku:'25-3553',unitCents:3800}),
});

function configuredBlsGroup(input, rule, policy) {
  if (!Object.hasOwn(AHA_BLS_MATERIALS, input.materialOption)) return manual('material_selection');
  const {sku, unitCents} = AHA_BLS_MATERIALS[input.materialOption];
  const rates = Array.isArray(rule.materialRates) ? rule.materialRates.filter(rate => rate?.sku === sku) : [];
  if (rule.courseKey !== BLS_GROUP.courseKey || rule.durationMinutes !== BLS_GROUP.durationMinutes
      || rule.instructorCents !== BLS_GROUP.instructorCents
      || rule.cardsAndSuppliesUnitCents !== BLS_GROUP.cardsAndSuppliesUnitCents || !cents(rule.maxPeople) || rule.maxPeople < 1
      || rates.length !== 1 || rates[0].unitCents !== unitCents) {
    return manual('rates_unavailable');
  }
  if (input.headcount > rule.maxPeople) return manual('headcount_review');
  const materialsCents = input.headcount * rates[0].unitCents;
  const cardsAndSuppliesCents = input.headcount * BLS_GROUP.cardsAndSuppliesUnitCents;
  const subtotalCents = BLS_GROUP.instructorCents + cardsAndSuppliesCents + materialsCents;
  if (!cents(subtotalCents)) return manual('rates_unavailable');
  return {type:'estimate', booked:false, ...BLS_GROUP, subtotalCents, currency:'USD',
    headcount:input.headcount, provider:input.provider, family:input.family,
    materialOption:input.materialOption, materialSku:sku, materialUnitCents:rates[0].unitCents,
    materialsCents, cardsAndSuppliesCents, priceVersion:policy.version, expiresAtMs:policy.expiresAtMs};
}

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
  if (input.provider === 'aha' && input.family === 'bls') return configuredBlsGroup(input, r, policy);
  if (!cents(r.baseCents) || !cents(r.additionalPersonCents) || !cents(r.included)
      || !cents(r.maxPeople) || r.maxPeople < 1 || r.included > r.maxPeople) return manual('rates_unavailable');
  if (input.headcount > r.maxPeople) return manual('headcount_review');
  const subtotalCents = r.baseCents + Math.max(0, input.headcount - r.included) * r.additionalPersonCents;
  if (!cents(subtotalCents) || subtotalCents <= 0) return manual('rates_unavailable');
  // A missing/requested date may receive an estimate, never a reservation.
  return {type:'estimate', booked:false, subtotalCents, currency:'USD',
    headcount:input.headcount, provider:input.provider, family:input.family, priceVersion:policy.version, expiresAtMs:policy.expiresAtMs};
}
