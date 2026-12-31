export function hasSelfBoundManualCheckout(row: any) {
  const workspaces = row.landerware_sessions;
  const w = Array.isArray(workspaces) && workspaces.length === 1 ? workspaces[0] : null;
  const start = Date.parse(row.start_at), end = Date.parse(row.end_at);
  // A confirmed email seat keeps its source. It must be a self-bound
  // Shipyard class, not merely an accepted invitation or a calendar block.
  const intake = ["confirmed_booking_intake", "verified_email_reschedule"].includes(row.source)
    && row.location_id === "fd44e20f-af86-4198-ab7c-fa13dad6a7fd"
    && ["aha-bls-provider", "aha-bls-provider-renewal", "aha-heartsaver-fa-cpr-aed"].includes(row.courses?.course_key)
    && !!row.lead_instructor_id;
  return (row.source === "manual" || intake) && row.registration_backend === "landerware"
    && row.visibility === "public" && row.registration_status === "open"
    && ["scheduled","active"].includes(row.status)
    && typeof row.id === "string" && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(row.id)
    && row.external_class_id === `lw-${row.id}` && w != null && end > start
    && Date.parse(w.starts_at) === start && Date.parse(w.ends_at) === end;
}

export function manualCheckoutProof(row: any, seat: any) {
  const active = new Set(["registered", "confirmed", "completed", "active"]);
  const activeCount = Array.isArray(row.registrations)
    ? row.registrations.filter((registration: any) => active.has(registration?.status)).length : null;
  if (row.source !== "manual" && !activeCount) return null;
  if (!hasSelfBoundManualCheckout(row) || !seat ||
      [seat.registered, seat.nativeRegistered, seat.externallyRegistered, seat.holds, seat.capacity, seat.remaining]
        .some(n => !Number.isSafeInteger(n) || n < 0) ||
      activeCount !== seat.registered || seat.externallyRegistered !== 0 || seat.nativeRegistered !== seat.registered ||
      seat.capacity < 1 || !Number.isSafeInteger(row.max_students) || seat.capacity > row.max_students ||
      seat.remaining !== seat.capacity - seat.registered - seat.holds) return null;
  return { count_available: true, demand_status: "current", active_registration_count: seat.registered, native_manual_seat_proof: true,
    source_observed_at: null, reconciled_at: null, source_sha256: null, freshness_minutes: null };
}

