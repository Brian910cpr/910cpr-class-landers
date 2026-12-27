export function hasSelfBoundManualCheckout(row: any) {
  const workspaces = row.landerware_sessions;
  const w = Array.isArray(workspaces) && workspaces.length === 1 ? workspaces[0] : null;
  const start = Date.parse(row.start_at), end = Date.parse(row.end_at);
  return row.source === "manual" && row.registration_backend === "landerware"
    && row.visibility === "public" && row.registration_status === "open"
    && ["scheduled","active"].includes(row.status)
    && typeof row.id === "string" && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(row.id)
    && row.external_class_id === `lw-${row.id}` && w != null && w.external_session_id === row.external_class_id && end > start
    && Date.parse(w.starts_at) === start && Date.parse(w.ends_at) === end;
}

export function manualCheckoutProof(row: any, seat: any) {
  const active = new Set(["registered", "confirmed", "completed", "active"]);
  const activeCount = Array.isArray(row.registrations)
    ? row.registrations.filter((registration: any) => active.has(registration?.status)).length : null;
  if (!hasSelfBoundManualCheckout(row) || !seat ||
      (Array.isArray(row.registrations) && row.registrations.some((registration: any) => active.has(registration?.status) && registration.canceled_at != null)) ||
      [seat.registered, seat.nativeRegistered, seat.externallyRegistered, seat.holds, seat.capacity, seat.remaining]
        .some(n => !Number.isSafeInteger(n) || n < 0) ||
      activeCount !== seat.registered || seat.externallyRegistered !== 0 || seat.nativeRegistered !== seat.registered ||
      seat.capacity < 1 || !Number.isSafeInteger(row.max_students) || seat.capacity > row.max_students ||
      seat.remaining !== seat.capacity - seat.registered - seat.holds) return null;
  return { count_available: true, demand_status: "current", active_registration_count: seat.registered, native_manual_seat_proof: true,
    source_observed_at: null, reconciled_at: null, source_sha256: null, freshness_minutes: null };
}

