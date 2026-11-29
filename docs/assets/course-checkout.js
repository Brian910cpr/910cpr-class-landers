(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.CourseCheckout = api;
})(globalThis, function () {
  'use strict';
  const ID = /^[1-9]\d{0,15}$/;
  const SESSION = /^(?:[1-9]\d{0,18}|lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/;
  const timestamp = value => typeof value === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? Date.parse(value) : NaN;
  function choices(publication, courseId, now = Date.now()) {
    if (!ID.test(courseId)) return [];
    const rows = Array.isArray(publication) ? publication : publication?.sessions;
    if (!Array.isArray(rows)) return [];
    const count = new Map();
    for (const row of rows) {
      const id = String(row?.session_id ?? '');
      count.set(id, (count.get(id) || 0) + 1);
    }
    return rows.flatMap(row => {
      if (!row) return [];
      const id = String(row.session_id ?? '');
      const identifiers = [row.course_id, row.course_number].filter(x => x !== undefined && x !== null && x !== '').map(String);
      const start = timestamp(row.start_at), end = timestamp(row.end_at);
      const location = String(row.location_display || row.location_name || '').replace(/^[:\s]+/, '').trim();
      if (!SESSION.test(id) || count.get(id) !== 1 || !identifiers.length || !identifiers.every(x => x === courseId)
        || !['published', 'active'].includes(row.session_status)
        || row.public_direct_booking !== true || row.registration_status !== 'open'
        || (row.visibility && row.visibility !== 'public') || row.is_full === true
        || (row.available_seats != null && row.available_seats !== '' && !(Number(row.available_seats) > 0))
        || !location || !(start > now && end > start)) return [];
      return [{ id, courseId, name: String(row.course_name || '').trim(), startsAt: row.start_at, endsAt: row.end_at, location }];
    }).sort((a,b) => timestamp(a.startsAt) - timestamp(b.startsAt) || a.location.localeCompare(b.location) || a.id.localeCompare(b.id));
  }
  function verifiedSession(session, choice) {
    return !!session && !!choice && String(session.id) === choice.id && String(session.courseId) === choice.courseId
      && timestamp(session.startsAt) === timestamp(choice.startsAt) && timestamp(session.endsAt) === timestamp(choice.endsAt)
      && String(session.location || '').replace(/^[:\s]+/, '').trim() === choice.location
      && typeof session.price === 'number' && Number.isFinite(session.price) && session.price >= 0
      && String(session.currency).toLowerCase() === 'usd';
  }
  return { ID, choices, verifiedSession };
});
