import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import {localDate, localMidnight, demandRange} from '../_shared/scheduling-clock.ts';
export {localDate, localMidnight, demandRange} from '../_shared/scheduling-clock.ts';
import {registrationProof} from '../_shared/external-roster-proof.ts';

// Registration lifecycle state active represents a real occupied seat.
const ACTIVE = new Set(["registered", "confirmed", "completed", "active"]);
const ALLOWED_ORIGINS = new Set(["https://www.910cpr.com", "https://910cpr.com"]);

function response(origin: string, body: unknown, status = 200) {
  const headers: Record<string, string> = {
    "access-control-allow-headers": "content-type,x-hot-sync-admin-key",
    "access-control-allow-methods": "GET,OPTIONS",
    "cache-control": "private, no-store",
    "content-type": "application/json; charset=utf-8",
    vary: "Origin",
  };
  if (ALLOWED_ORIGINS.has(origin)) headers["access-control-allow-origin"] = origin;
  return new Response(status === 204 ? null : JSON.stringify(body), { status, headers });
}

function serviceConfig() {
  const url = Deno.env.get("SUPABASE_URL");
  const keys = Deno.env.get("SUPABASE_SECRET_KEYS");
  const key = keys ? JSON.parse(keys).default : Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!url || !key) throw new Error("Supabase service configuration is unavailable");
  return { url, key };
}

async function authorized(req: Request) {
  const key = req.headers.get("x-hot-sync-admin-key") || "";
  if (!key) return false;
  const result = await fetch("https://schedule.910cpr.com/admin/hot-sync", {
    headers: { "x-hot-sync-admin-key": key },
    signal: AbortSignal.timeout(10000), redirect: "error",
  });
  return result.ok;
}

const SEATED_PREVIEW_PROFILES = {
  "heartsaver-shipyard-v1": { courseId: "209809", courseKey: "aha-heartsaver-fa-cpr-aed",
    courseUuidVar: "SEATED_REQUEST_HEARTSAVER_COURSE_UUID", instructionMinutes: 120, cleanupMinutes: 30 },
  "bls-renewal-shipyard-v1": { courseId: "359474", courseKey: "aha-bls-provider-renewal",
    courseUuidVar: "SEATED_REQUEST_BLS_RENEWAL_COURSE_UUID", instructionMinutes: 120, cleanupMinutes: 0,
    exactStart: "2027-01-02T13:30:00Z" },
} as const;
type PreviewProfile = keyof typeof SEATED_PREVIEW_PROFILES;
type SeatedPreviewScope = { courseUuid: string; locationId: string; policy: typeof SEATED_PREVIEW_PROFILES[PreviewProfile] };

function isPreviewProfile(value: string | null): value is PreviewProfile {
  return value !== null && Object.hasOwn(SEATED_PREVIEW_PROFILES, value);
}

function configuredSeatedPreviewScope(profile: PreviewProfile): SeatedPreviewScope | null {
  const policy = SEATED_PREVIEW_PROFILES[profile];
  const courseUuid = Deno.env.get(policy.courseUuidVar) || "";
  const locationId = Deno.env.get("SEATED_REQUEST_SHIPYARD_LOCATION_UUID") || "";
  const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
  return uuid.test(courseUuid) && uuid.test(locationId) ? { courseUuid, locationId, policy } : null;
}

function projectSeatedRequest(row: any, demand: { active_registration_count: number | null; workspace_projection_status: string; count_available: boolean; lead_instructor_name: string | null }, now: number, scope: SeatedPreviewScope) {
  const { courseId, courseKey, instructionMinutes, cleanupMinutes } = scope.policy;
  const exactStart = "exactStart" in scope.policy ? scope.policy.exactStart : undefined;
  const acceptableNonSeats = new Set(["cancelled", "canceled", "rescheduled"]);
  const occupied = new Set(["registered", "confirmed", "completed", "active"]);
  const activeCount = demand.active_registration_count;
  const capacity = row.max_students;
  if (row.record_scope !== "operational" || row.source !== "manual" ||
      row.course_id !== scope.courseUuid || row.courses?.course_key !== courseKey ||
      row.courses?.enrollware_course_id !== courseId ||
      row.location_id !== scope.locationId ||
      row.locations?.location_key !== "910cpr-office-shipyard" || row.locations?.scheduling_status !== "active" ||
      row.external_class_id || row.external_course_id ||
      row.visibility !== "public" || row.registration_backend !== "landerware" ||
      row.registration_status !== "open" || !["scheduled", "active"].includes(row.status) ||
      demand.workspace_projection_status !== "current" ||
      demand.count_available !== true || !Array.isArray(row.registrations) ||
      !row.registrations.every((r: any) => occupied.has(r?.status) || acceptableNonSeats.has(r?.status)) ||
      activeCount === null || !Number.isSafeInteger(activeCount) || activeCount < 1 ||
      row.registrations.filter((r: any) => occupied.has(r.status)).length !== activeCount ||
      !Number.isSafeInteger(capacity) || activeCount >= capacity || !row.lead_instructor_id ||
      typeof demand.lead_instructor_name !== "string" || !demand.lead_instructor_name.trim()) return {};
  const [start, end, usedStart, usedEnd] = [row.start_at, row.end_at, row.consumption_start_at, row.consumption_end_at].map(v =>
      typeof v === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(v) ? Date.parse(v) : NaN);
  if (![now, start, end, usedStart, usedEnd].every(Number.isFinite) || start <= now ||
      (exactStart && start !== Date.parse(exactStart)) || end - start !== instructionMinutes * 60_000 || usedStart > start || usedEnd < end + cleanupMinutes * 60_000) return {};
  return {public_request_course_id: courseId, seated_request: {
    canonical_session_id: row.id, course_id: courseId, location_id: row.location_id,
    start_at: row.start_at, end_at: row.end_at, consumption_start_at: row.consumption_start_at,
    consumption_end_at: row.consumption_end_at, lead_instructor_name: demand.lead_instructor_name.trim(),
    available_seats: capacity - activeCount, public_request_only: true, public_direct_booking: false,
  }};
}

export function projectDemand(row: any, seatedPreview: PreviewProfile | null = null, now = new Date()) {
  const proof = registrationProof(row, now);
  const countAvailable = proof.count_available;
  const registrations = countAvailable ? row.registrations : [];
  const workspaces = row.landerware_sessions || [];
  const workspace = workspaces.length === 1 ? workspaces[0] : null;
  const workspaceStatus = !workspaces.length ? "missing" : !workspace
    || Date.parse(workspace.starts_at) !== Date.parse(row.start_at)
    || Date.parse(workspace.ends_at) !== Date.parse(row.end_at) ? "stale" : "current";
  const demand = {
    canonical_session_id: row.id,
    external_class_id: row.external_class_id || null,
    external_course_id: row.external_course_id || null,
    course_key: row.courses?.course_key || null,
    start_at: row.start_at,
    end_at: row.end_at,
    consumption_start_at: row.consumption_start_at,
    consumption_end_at: row.consumption_end_at,
    location_id: row.location_id,
    location_name: row.source_location_label || row.locations?.name || null,
    lead_instructor_id: row.lead_instructor_id,
    lead_instructor_name: row.source_instructor_label || row.people?.display_name || null,
    course_name: row.courses?.name || null,
    visibility: row.visibility,
    registration_backend: row.registration_backend,
    registration_status: row.registration_status,
    workspace_projection_status: workspaceStatus,
    workspace_session_id: workspace?.id || null,
    canonical_recorded_registration_count: Array.isArray(row.registrations)
      ? row.registrations.filter((item: any) => ACTIVE.has(item.status)).length : null,
    source: row.source,
    session_status: row.status,
    active_registration_count: countAvailable ? registrations.filter((item: any) => ACTIVE.has(item.status)).length : null,
    count_available: countAvailable,
    ...proof,
    demand_basis: countAvailable ? "canonical_active_registrations" : "unknown",
  };
  const scope = seatedPreview ? configuredSeatedPreviewScope(seatedPreview) : null;
  return scope ? { ...demand, ...projectSeatedRequest(row, demand, now.getTime(), scope) } : demand;
}

export async function loadDemand(start: string, stop: string, seatedPreview: PreviewProfile | null = null) {
  const { url, key } = serviceConfig();
  const select = [
    "id", "external_class_id", "external_course_id", "registration_backend", "external_reconciliation", "external_session_evidence", "source", "status", "start_at", "end_at", "location_id", "lead_instructor_id",
    "consumption_start_at", "consumption_end_at", "source_location_label", "source_instructor_label", "visibility", "registration_status",
    ...(seatedPreview ? [
      "course_id", "record_scope", "max_students",
      "courses!class_sessions_course_id_fkey(course_key,name,enrollware_course_id)",
      "locations!class_sessions_location_id_fkey(name,location_key,scheduling_status)",
    ] : [
      "courses!class_sessions_course_id_fkey(course_key,name)",
      "locations!class_sessions_location_id_fkey(name)",
    ]),
    "people!class_sessions_lead_instructor_id_fkey(display_name)",
    "landerware_sessions!landerware_sessions_class_session_id_fkey(id,starts_at,ends_at)",
    "registrations!registrations_class_session_id_fkey(status,external_registration_id,registration_source)",
  ].join(",");
  const params = new URLSearchParams({
    select, record_scope: "eq.operational", status: "in.(scheduled,active,completed)", order: "start_at.asc,id.asc", limit: "500",
  });
  params.append("start_at", `gte.${start}`);
  params.append("start_at", `lt.${stop}`);
  const sessions = [];
  for (let offset = 0; ; offset += 500) {
    params.set("offset", String(offset));
    const result = await fetch(`${url}/rest/v1/class_sessions?${params}`, {
      headers: { apikey: key, authorization: `Bearer ${key}` }, signal: AbortSignal.timeout(20000),
    });
    const body = await result.json();
    if (!result.ok || !Array.isArray(body)) throw new Error(`Database request failed (${result.status})`);
    sessions.push(...body.map((row: any) => projectDemand(row, seatedPreview)));
    if (body.length < 500) return sessions;
  }
}

// Export only the identity required to retire an obsolete legacy occurrence.
export async function loadRetiredSessionSources(start: string, stop: string) {
  const {url, key} = serviceConfig();
  const params = new URLSearchParams({
    select: "external_class_id,start_at,registrations!registrations_class_session_id_fkey(status)",
    record_scope: "eq.operational", status: "in.(cancelled,canceled)", registration_status: "eq.closed",
    external_class_id: "not.is.null", order: "start_at.asc,id.asc", limit: "500",
  });
  params.append("start_at", `gte.${start}`);
  params.append("start_at", `lt.${stop}`);
  const retired = [];
  for (let offset = 0; ; offset += 500) {
    params.set("offset", String(offset));
    const result = await fetch(`${url}/rest/v1/class_sessions?${params}`, {
      headers: { apikey: key, authorization: `Bearer ${key}` }, signal: AbortSignal.timeout(20000),
    });
    const body = await result.json();
    if (!result.ok || !Array.isArray(body)) throw new Error(`Retired sessions request failed (${result.status})`);
    for (const row of body) {
      if (!/^\d{1,12}$/.test(String(row.external_class_id)) || !Array.isArray(row.registrations)
          || row.registrations.some((item: any) => !["cancelled", "canceled", "rescheduled"].includes(item.status))) continue;
      retired.push({external_class_id: String(row.external_class_id), start_at: row.start_at});
    }
    if (body.length < 500) return retired;
  }
}

export async function loadNonSessionSources(start: string, stop: string) {
  const { url, key } = serviceConfig();
  const result = await fetch(`${url}/rest/v1/rpc/enrollware_reconciliation_health`, {
    method: "POST", headers: { apikey: key, authorization: `Bearer ${key}`, "content-type": "application/json" },
    body: JSON.stringify({ p_from: start, p_to: stop }), signal: AbortSignal.timeout(20000),
  });
  const body = await result.json();
  if (!result.ok || !Array.isArray(body?.sessions)) throw new Error(`Classification request failed (${result.status})`);
  if (body.sessions.some((row: any) => row.status === "non_session_conflicting_canonical_session")) {
    throw new Error("Non-session classification conflicts with a canonical session");
  }
  // The existing health RPC revalidates the owner's decision against the exact
  // latest source identity. Never export private ingest facts or registrations.
  return body.sessions.filter((row: any) => row.status === "classified_non_session").map((row: any) => ({
    external_class_id: row.external_class_id, start_at: row.start_at,
    classification: row.non_session_classification, reason: row.reason,
    source_observed_at: row.source_observed_at,
  }));
}

export async function handleRequest(req: Request) {
  const origin = req.headers.get("origin") || "";
  if (origin && !ALLOWED_ORIGINS.has(origin)) return response(origin, { error: "Origin is not allowed" }, 403);
  if (req.method === "OPTIONS") return response(origin, null, 204);
  if (req.method !== "GET") return response(origin, { error: "Method not allowed" }, 405);
  try {
    if (!(await authorized(req))) return response(origin, { error: "Unauthorized" }, 401);
    const query = new URL(req.url).searchParams;
    const range = demandRange(query);
    const requestedProfile = query.get("seated_request_preview");
    const seatedPreview = Deno.env.get("SEATED_REQUEST_PREVIEW_ENABLED") === "true" &&
      isPreviewProfile(requestedProfile) && configuredSeatedPreviewScope(requestedProfile)
      ? requestedProfile : null;
    return response(origin, {
      schema_version: "910cpr-canonical-scheduling-demand.v1",
      generated_at: new Date().toISOString(),
      active_registration_statuses: [...ACTIVE],
      ...(seatedPreview ? { seated_request_preview_profile: seatedPreview } : {}),
      sessions: await loadDemand(range.start, range.stop, seatedPreview),
      non_session_sources: await loadNonSessionSources(range.start, range.stop),
      retired_session_sources: await loadRetiredSessionSources(range.start, range.stop).catch(() => {
        // On an optional-source failure, retain legacy occupancy instead of guessing.
        console.warn(JSON.stringify({ event: "canonical_retired_sources_unavailable" }));
        return [];
      }),
    });
  } catch (error) {
    if (error instanceof RangeError) return response(origin, { error: error.message }, 400);
    console.error(JSON.stringify({ event: "canonical_scheduling_demand_error", message: String(error) }));
    return response(origin, { error: "Canonical scheduling demand is temporarily unavailable" }, 500);
  }
}

Deno.serve(handleRequest);
