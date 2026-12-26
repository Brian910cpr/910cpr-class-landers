/** First-party blended package data, strictly distinct from skills-only.
 * Read by a future reviewed release adapter; no checkout route imports it yet.
 * Prices are the current 910CPR package totals; SKUs are the AHA online course,
 * not paperwork, eCards, eBooks, or a link to buy the course again.
 */
const packageData = (key, publicCourseId, totalCents, onlineSku, onlineLabel) =>
  Object.freeze({key, publicCourseId, totalCents, onlineSku, onlineLabel});
export const HEARTSAVER_BLENDED_PACKAGES = Object.freeze({
  'heartsaver-first-aid-cpr-aed-blended': packageData('heartsaver-first-aid-cpr-aed-blended','329495',9500,'25-1440','AHA Heartsaver Total First Aid CPR AED Online'),
  'heartsaver-cpr-aed-blended': packageData('heartsaver-cpr-aed-blended','209808',8000,'25-1401','AHA Heartsaver CPR AED Online'),
  'heartsaver-pediatric-blended': packageData('heartsaver-pediatric-blended','251545',9500,'25-1404','AHA Heartsaver Pediatric First Aid CPR AED Online'),
});
const FIRST_RELEASE = 'heartsaver-first-aid-cpr-aed-blended';

export function resolveHeartsaverBlendedPackage(selection, release = null, inventory = null, students = 1) {
  const item = Object.hasOwn(HEARTSAVER_BLENDED_PACKAGES, selection?.packageKey)
    ? HEARTSAVER_BLENDED_PACKAGES[selection.packageKey] : null;
  if (!item || item.key !== FIRST_RELEASE || selection.path !== 'blended_package'
      || selection.publicCourseId !== item.publicCourseId
      || release?.enabled !== true || release.packageKey !== item.key
      || release.courseBindingVerified !== true || release.signedSandboxFulfillmentVerified !== true
      || release.currency !== 'usd' || release.configuredPackageCents !== item.totalCents
      || !Number.isSafeInteger(students) || students < 1 || students > 10
      || !release.productId || inventory?.productId !== release.productId
      || inventory.sku !== item.onlineSku || inventory.active !== true
      || inventory.fulfillmentMode !== 'digital_code' || inventory.customerDeliveryVerified !== true
      || inventory.exactConfiguration !== true || !Number.isSafeInteger(inventory.availableUnits)
      || inventory.availableUnits < students) return null;
  return {packageKey:item.key, publicCourseId:item.publicCourseId, currency:'usd',
    unitTotalCents:item.totalCents, totalCents:item.totalCents*students,
    included:[{key:'included_online_course', label:item.onlineLabel, information:'Included', notice:'Online course included; 910CPR sends access separately after payment.', additionalCents:0}]};
}

/** Nonsecret metadata for existing private fulfillment queue after payment.
 * Redemption secrets/URLs are intentionally not accepted or returned here.
 * SQL must reserve the exact units atomically with the seat, not here.
 */
export function buildPaidBlendedFulfillment({verifiedPaid, trustedBound, orderTotalCents, students, reservations}) {
  const item = trustedBound && Object.hasOwn(HEARTSAVER_BLENDED_PACKAGES, trustedBound.packageKey)
    ? HEARTSAVER_BLENDED_PACKAGES[trustedBound.packageKey] : null;
  if (verifiedPaid !== true || !item || item.key !== FIRST_RELEASE || !trustedBound.productId
      || trustedBound.expectedSku !== item.onlineSku || trustedBound.currency !== 'usd'
      || !Array.isArray(students) || students.length === 0
      || !Array.isArray(reservations) || reservations.length !== students.length
      || orderTotalCents !== students.length*item.totalCents
      || new Set(students.map(s=>s?.registrationId)).size !== students.length) return null;
  const byStudent = new Map(reservations.map(r=>[r?.registrationId,r]));
  const used = new Set();
  const out = [];
  for (const student of students) {
    const r = byStudent.get(student?.registrationId);
    if (!student?.registrationId || !r?.unitId || used.has(r.unitId)
        || r.productId !== trustedBound.productId || r.sku !== trustedBound.expectedSku
        || r.state !== 'reserved_for_paid_registration') return null;
    used.add(r.unitId);
    out.push({registrationId:student.registrationId, unitId:r.unitId,
      productId:r.productId, templateKey:'retail-addon-fulfillment-v2',
      delivery:'manual_internal', idempotencyKey:'heartsaver-online:'+student.registrationId});
  }
  return out;
}
