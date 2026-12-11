/**
 * Pure, preview-only Heartsaver proof. The caller supplies an authenticated
 * canonical row and server-owned scope; this module handles no HTTP or writes.
 * Calendar conflict and closure proof must still be checked by the publisher.
 */
const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const OCCUPIED = new Set(["registered", "confirmed", "completed", "active"]);
const NON_SEAT = new Set(["cancelled", "canceled", "rescheduled"]);
const COURSE = "209809";
const COURSE_KEY = "aha-heartsaver-fa-cpr-aed";
const parse = (s) => typeof s === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(s) ? Date.parse(s) : NaN;

export function projectHeartsaverSeatedRequest(row, demand, scope, now) {
  if (scope?.enabled !== true || typeof scope.courseUuid !== "string" ||
      typeof scope.locationUuid !== "string" || !UUID.test(scope.courseUuid) ||
      !UUID.test(scope.locationUuid) || typeof row?.id !== "string" || !UUID.test(row.id) ||
      row.course_id !== scope.courseUuid || row.location_id !== scope.locationUuid ||
      row.courses?.course_key !== COURSE_KEY || row.courses?.enrollware_course_id !== COURSE ||
      row.locations?.location_key !== "910cpr-office-shipyard" || row.locations?.scheduling_status !== "active" ||
      row.source !== "manual" || row.record_scope !== "operational" || row.status !== "scheduled" ||
      row.visibility !== "public" || row.registration_backend !== "landerware" ||
      row.registration_status !== "open" || row.external_class_id || row.external_course_id ||
      !row.lead_instructor_id || demand?.workspace_projection_status !== "current" ||
      demand.count_available !== true || demand.demand_basis !== "canonical_active_registrations") return {};

  const workspace = Array.isArray(row.landerware_sessions) && row.landerware_sessions.length === 1
    ? row.landerware_sessions[0] : null;
  const workspaceCourse = workspace?.course_id;
  if (!workspace || ![scope.courseUuid, COURSE, COURSE_KEY].includes(workspaceCourse) ||
      typeof demand.lead_instructor_name !== "string" || !demand.lead_instructor_name.trim()) return {};

  const count = demand.active_registration_count;
  if (!Array.isArray(row.registrations) ||
      !row.registrations.every((r) => OCCUPIED.has(r?.status) || NON_SEAT.has(r?.status)) ||
      !Number.isSafeInteger(count) || count < 1 || !Number.isSafeInteger(row.max_students) ||
      count >= row.max_students || row.registrations.filter((r) => OCCUPIED.has(r.status)).length !== count) return {};

  const [start, end, usedStart, usedEnd] = [
    row.start_at, row.end_at, row.consumption_start_at, row.consumption_end_at,
  ].map(parse);
  if (![now, start, end, usedStart, usedEnd].every(Number.isFinite) || start <= now ||
      start !== parse(workspace.starts_at) || end !== parse(workspace.ends_at) ||
      end - start !== 120 * 60000 || usedStart > start || usedEnd < end + 30 * 60000) return {};

  return {public_request_course_id: COURSE, seated_request: {
    canonical_session_id: row.id, course_id: COURSE, location_id: row.location_id,
    start_at: row.start_at, end_at: row.end_at,
    consumption_start_at: row.consumption_start_at, consumption_end_at: row.consumption_end_at,
    lead_instructor_name: demand.lead_instructor_name.trim(),
    available_seats: row.max_students - count, public_request_only: true, public_direct_booking: false,
  }};
}
