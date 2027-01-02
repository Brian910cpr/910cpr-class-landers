// Rehearsal contract only. Callers must build proof from trusted internal facts
// under the same transaction lock as promotion. Never pass inbox payloads here.
const SAFE_AGE_MS = 120_000;
const TZ_DATE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})$/;
const parse = v => typeof v === "string" && TZ_DATE.test(v) ? Date.parse(v) : NaN;
export function promotionDecision(session, proof, now = Date.now()) {
  const deny = reason => ({ eligible:false, reason });
  if (session?.source !== "confirmed_booking_intake" || session?.recordScope !== "operational" ||
      session?.status !== "scheduled" || session?.backend !== "landerware") return deny("outside_intake_scope");
  if (session.visibility === "public" && session.registrationStatus === "open") return deny("already_public");
  if (session.visibility !== "private" || session.registrationStatus !== "closed" ||
      proof?.privacyBasis !== "verified_regular_company_location" ||
      proof?.explicitlyPrivate !== false || proof?.onsiteAtClient !== false) return deny("privacy_not_verified");
  const begin = parse(session.startsAt), finish = parse(session.endsAt), observed = parse(proof.observedAt);
  if (![begin,finish,observed,now].every(Number.isFinite) ||
      begin >= finish || observed > now || now-observed > SAFE_AGE_MS) return deny("proof_or_timing_unavailable");
  if (begin <= now) return deny("class_already_started");
  if (!session.id || session.id !== proof.sessionId ||
      !session.revision || session.revision !== proof.revision || proof.workspaceExact !== true ||
      session.courseKey !== proof.courseKey || session.locationKey !== proof.locationKey ||
      session.instructorId !== proof.instructorId ||
      parse(proof.startsAt) !== begin || parse(proof.endsAt) !== finish) return deny("identity_changed");
  if (!session.courseKey || !session.locationKey || !session.instructorId ||
      proof.locationOwnedActive !== true || proof.roomVerified !== true ||
      proof.instructorEligible !== true || proof.noOverlap !== true ||
      proof.authorityCurrent !== true) return deny("schedule_not_verified");
  if (proof.seatCountVerified !== true ||
      !Number.isSafeInteger(proof.capacity) || !Number.isSafeInteger(proof.activeSeats) ||
      proof.activeSeats < 1 || proof.activeSeats >= proof.capacity ||
      proof.capacity !== session.capacity) return deny("no_verified_remaining_seat");
  // Public availability is a distinct, sanitized request route. No native
  // checkout implication and no emission of IDs, evidence, or customer data.
  return {eligible:true, requestOnly:true};
}
