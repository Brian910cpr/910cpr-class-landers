// Read-only, single-session availability probe. No customer data or sales.
export const JAN2_RENEWAL_PATH = "/public/renewal-2027-01-02";
const UPSTREAM = "https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/canonical-scheduling-demand?from=2027-01-02&to=2027-01-03&seated_request_preview=bls-renewal-shipyard-v1";
const START = Date.parse("2027-01-02T13:30:00Z");
const END = Date.parse("2027-01-02T15:30:00Z");
const ORIGINS = new Set(["https://www.910cpr.com", "https://910cpr.com"]);

async function readBoundedJson(response) {
  const reader = response.body?.getReader();
  if (!reader) throw new Error("missing body");
  const decoder = new TextDecoder();
  let s = "", size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 128 * 1024) throw new Error("body too large");
      s += decoder.decode(value, { stream: true });
    }
    return JSON.parse(s + decoder.decode());
  } finally {
    await reader.cancel();
  }
}

function isExact(row) {
  return row?.course_key === "aha-bls-provider-renewal" &&
    Date.parse(row.start_at) === START && Date.parse(row.end_at) === END &&
    row.location_name === "910CPR Office - Shipyard Blvd";
}

function hasVerifiedSeat(row) {
  const seat = row.seated_request;
  return row.source === "manual" && row.public_request_course_id === "359474" &&
    row.visibility === "public" && row.registration_status === "open" &&
    row.registration_backend === "landerware" && row.workspace_projection_status === "current" &&
    ["scheduled", "active"].includes(row.session_status) && row.count_available === true &&
    row.demand_basis === "canonical_active_registrations" &&
    Number.isSafeInteger(row.active_registration_count) && row.active_registration_count > 0 &&
    Boolean(row.canonical_session_id && row.location_id) &&
    seat?.canonical_session_id === row.canonical_session_id && seat?.location_id === row.location_id &&
    seat.course_id === "359474" && Date.parse(seat.start_at) === START &&
    Date.parse(seat.end_at) === END && seat.public_request_only === true &&
    seat.public_direct_booking === false && Number.isSafeInteger(seat.available_seats) &&
    seat.available_seats > 0;
}

export function createJan2AvailabilityHandler({ fetchImpl = fetch, clock = Date.now } = {}) {
  // One fixed, nonpersonal answer per isolate. Keep HTTP responses uncached.
  const cacheMs = 10_000;
  const freshnessMs = 60_000;
  let cached = null;
  let refreshing = false;
  return async function jan2RenewalAvailability(request, env) {
    const origin = request.headers.get("Origin");
    const headers = {
      "Cache-Control": "no-store",
      "Content-Type": "application/json; charset=utf-8",
      "Vary": "Origin",
    };
    if (ORIGINS.has(origin)) headers["Access-Control-Allow-Origin"] = origin;
    const respond = (available, status) => new Response(JSON.stringify({ available }), { status, headers });
    if (origin && !ORIGINS.has(origin)) return respond(false, 403);
    if (request.method !== "GET") return respond(false, 405);
    if (new URL(request.url).search || env.JAN2_RENEWAL_AVAILABILITY_ENABLED !== "true") return respond(false, 404);
    if (clock() >= START) return respond(false, 200);
    if (!env.HOT_SYNC_ADMIN_KEY) return respond(false, 503);

    const instant = clock();
    if (!cached || instant >= cached.until) {
      // Workers cannot share a request's network I/O with a different invocation.
      if (refreshing) return respond(false, 503);
      refreshing = true;
      try {
        const proof = await loadAvailability(env);
        cached = { ...proof, until: Math.min(clock() + cacheMs, START, proof.until) };
      } catch {
        // Briefly dampen repeated failures while always failing closed.
        cached = { available: false, status: 503, until: Math.min(clock() + cacheMs, START) };
      } finally {
        refreshing = false;
      }
    }
    const now = clock();
    if (now >= START) return respond(false, 200);
    if (!cached || now >= cached.until) return respond(false, 503);
    return respond(cached.available, cached.status);
  };

  async function loadAvailability(env) {
    const upstream = await fetchImpl(UPSTREAM, {
      method: "GET", redirect: "error", cache: "no-store", signal: AbortSignal.timeout(4500),
      headers: { "Accept": "application/json", "X-Hot-Sync-Admin-Key": env.HOT_SYNC_ADMIN_KEY },
    });
    if (!upstream.ok) throw new Error("unavailable");
    const packet = await readBoundedJson(upstream), now = clock();
    const generated = Date.parse(packet?.generated_at);
    if (packet?.schema_version !== "910cpr-canonical-scheduling-demand.v1" ||
        packet.seated_request_preview_profile !== "bls-renewal-shipyard-v1" ||
        !Array.isArray(packet.sessions) || !Number.isFinite(generated) ||
        generated > now || now - generated >= freshnessMs) throw new Error("invalid proof");
    const matches = packet.sessions.filter(isExact);
    return {
      available: matches.length === 1 && hasVerifiedSeat(matches[0]),
      status: 200,
      until: generated + freshnessMs,
    };
  }
}

export const jan2RenewalAvailability = createJan2AvailabilityHandler();
