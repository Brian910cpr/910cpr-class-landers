// Review only. This module does not enable any course or reserve seats.
const courses = new Map([
  ['aha-acls-provider-initial','241108'],
  ['aha-acls-provider-renewal','209818'],
  ['aha-pals-provider','209805'],
  ['aha-pals-provider-renewal','251496']
]);
const numbers = new Set(courses.values());
const external = /^lw-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
export function advancedMarker(row) {
  return /^aha-(acls|pals)-/.test(row?.course_key || '') ||
    [row?.course_id,row?.course_number,row?.external_course_id,row?.enrollware_course_id]
      .some(value => numbers.has(String(value)));
}
export async function physicalCourse(row, session, enabled, rpc) {
  const c = row?.courses, number = courses.get(c?.course_key);
  if (!number) {
    if (!c?.course_key || advancedMarker(c)) throw Error('session_not_open');
    return c.enrollware_course_id;
  }
  if (enabled !== true || !external.test(session) || session !== 'lw-'+row.id ||
      row.external_class_id !== session || row.registration_backend !== 'landerware' ||
      row.visibility !== 'public' || row.registration_status !== 'open' ||
      !['scheduled','active'].includes(row.status) ||
      await rpc('native_advanced_checkout_identity',{p_session_id:row.id,p_require_ready:true}) !== number)
    throw Error('session_not_open');
  return number;
}
export function routeScheduled(m, enabled=false, now=Date.now()) {
  const id = m.packet.physicalCourseId;
  const key = m.view.profileKey;
  if (!numbers.has(String(id)) && !numbers.has(String(m.selection.course)) &&
      !String(key).startsWith('native_advanced_')) return 'reserve_native_checkout_order';
  const {capacity,remainingSeats,startsAt,endsAt} = m.session;
  if (enabled !== true || !numbers.has(id) || m.selection.course !== id ||
      key !== 'native_advanced_'+id+'_draft' || m.context !== '' || m.offer != null ||
      !external.test(m.selection.session) || !(Date.parse(startsAt)>now) ||
      !(Date.parse(endsAt)>Date.parse(startsAt)) || !Number.isInteger(capacity) ||
      capacity<1 || capacity>4 || !Number.isInteger(remainingSeats) ||
      remainingSeats<1 || remainingSeats>capacity) throw Error('native_registration_unavailable');
  return 'reserve_native_advanced_checkout_order';
}
