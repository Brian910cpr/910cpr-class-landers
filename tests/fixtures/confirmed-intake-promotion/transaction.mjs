import {promotionDecision} from "./promotion.mjs";

// Contract fixture: production must implement a real DB transaction, including
// the same schedule/resource locks used for conflicting edits and roster changes.
// Trusted proof comes from the locked session, never from caller payloads.
export async function applyReviewedPromotion({sessionId,expectedRevision}, {withLockedSession,clock=Date.now}) {
  if (typeof sessionId !== "string" || !sessionId || typeof expectedRevision !== "string" || !expectedRevision ||
      typeof withLockedSession !== "function") return {status:"invalid_request"};
  return withLockedSession(sessionId, async tx => {
    const current = await tx.readSession();
    if (!current || current.id !== sessionId) return {status:"not_found"};
    if (current.revision !== expectedRevision) return {status:"revision_changed"};
    const proof = await tx.readTrustedReview();
    const decision = promotionDecision(current, proof, clock());
    if (!decision.eligible) return {status:decision.reason};
    if (typeof proof.authorityRevision !== "string" || !proof.authorityRevision) return {status:"authority_revision_missing"};
    // A roster edit can happen without changing the class row's revision.
    // Commit also requires the same roster count, capacity and schedule proof.
    const committed = await tx.compareAndSet({
      id:sessionId, revision:expectedRevision, expectVisibility:"private", expectRegistrationStatus:"closed",
      expectAuthorityRevision:proof.authorityRevision,
      expectSeatCount:proof.activeSeats, expectCapacity:proof.capacity, expectStartsAt:current.startsAt,
      changes:{visibility:"public"},
      requestGrant:{channel:"email_only",nativeCheckout:false},
      audit:{eventType:"public_request_reviewed",requestedRoute:"email_only"},
    });
    return {status:committed === true ? "request_open" : "revision_changed"};
  });
}
