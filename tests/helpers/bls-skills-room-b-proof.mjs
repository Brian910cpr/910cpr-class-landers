// Server-side only. Reuses native Room B offer proof without widening any agency context.
// Upstream must fetch the public artifact itself, never accept an artifact from a customer.
export function blsSkillsProof(payload, selection, now = Date.now(), policy = {}) {
  const {date,startTime,instructor,location,course,skillsContext} = selection || {};
  const fmt = new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const venue='Wilmington; Shipyard Blvd';
  if (policy.enabled !== true || policy.scope !== 'brian-shipyard-b.v1' ||
      course !== '210549' || skillsContext !== 'bls-skills' ||
      !/^\d{4}-\d{2}-\d{2}$/.test(date||'') || !/^\d{2}:\d{2}$/.test(startTime||'') ||
      instructor !== 'Brian Ennis' || location !== venue) return null;
  const generated=Date.parse(payload?.generatedAt), expiry=Date.parse(payload?.validUntil);
  const guard=payload?.liveAvailabilityGuard;
  if (payload?.pageKey !== 'bls' || payload.publicPage !== 'docs/bls.html' ||
      payload.schemaVersion !== 'selector-resolved-availability.v1' ||
      guard?.enabled !== true || !guard.renderedDates?.includes(date) ||
      !Number.isFinite(generated) || generated>now || now-generated>900000 ||
      !Number.isFinite(expiry) || expiry<=now || expiry>generated+900000) return null;
  const rows=(payload.dates||[]).filter(d=>d.date===date).flatMap(d=>(d.startTimes||[])
    .filter(t=>t.startTime===startTime).flatMap(t=>t.courses||[]));
  const visible=c=>c?.offerType==='dynamic_appointment' && c.courseFamily==='BLS' &&
      c.date===date && c.startTime===startTime && c.instructor===instructor &&
      c.resource===venue && c.location===venue && c.publicSelectable!==false &&
      !c.isPrivate && !c.isFull && c.publicVisible!==false &&
      Boolean(c.availabilityBlockId) && guard.sourceBlocksUsed?.includes(c.availabilityBlockId);
  const skills=rows.filter(c=>c.courseId==='210549' && visible(c) &&
    c.durationMinutes===45 && c.cleanupBufferMinutes===15 && c.setupBufferMinutes===0 &&
    c.schedulerConsumptionMinutes===60 &&
    Date.parse(c.validUntil)>now);
  if (skills.length!==1) return null;
  const s=skills[0];
  const start=Date.parse(s.occupiedUntil)-3600000;
  if (!Number.isFinite(start) || start<=now) return null;
  const eastern=Object.fromEntries(fmt.formatToParts(new Date(start)).map(p=>[p.type,p.value]));
  if (eastern.year+'-'+eastern.month+'-'+eastern.day!==date || eastern.hour+':'+eastern.minute!==startTime) return null;
  const witnesses=rows.filter(c=>['209806','359474'].includes(c.courseId) && visible(c) &&
    c.authority==='native-full-course.v2' && c.nativeScopeId===policy.scope &&
    c.availabilityBlockId===s.availabilityBlockId && c.publicSelectable===true &&
    Array.isArray(c.sourceSessionIds) && /^native-full:[a-f0-9]{64}$/.test(c.selectionId||'') &&
    Date.parse(c.occupiedUntil)>=start+3600000 &&
    Date.parse(c.proofObservedAt)<=generated && now-Date.parse(c.proofObservedAt)<900000 &&
    Date.parse(c.validUntil)>now && Date.parse(c.validUntil)<=Date.parse(c.proofObservedAt)+900000);
  if (!witnesses.length) return null;
  const witness=witnesses[0];
  return {kind:'dynamic',offerType:'dynamic_appointment',sourceSessionId:null,courseNumber:'509474',context:'bls-skills',
    selectionId:'skills:'+encodeURIComponent(JSON.stringify(['509474','bls-skills',date+'T'+startTime,instructor,venue,s.availabilityBlockId])),
    localStart:date+'T'+startTime,startsAt:new Date(start).toISOString(),endsAt:new Date(start+2700000).toISOString(),
    consumptionEndsAt:new Date(start+3600000).toISOString(),instructor,resource:':: Wilmington; Shipyard Blvd - B',
    location:':: Wilmington; Shipyard Blvd',publicLocation:venue,availabilityBlockId:s.availabilityBlockId,
    sourceSessionIds:witness.sourceSessionIds,generatedAt:payload.generatedAt,
    validUntil:new Date(Math.min(expiry,Date.parse(witness.validUntil),Date.parse(s.validUntil))).toISOString()};
}
// A model request identifies the slot explicitly; a reserve retry can use its opaque
// key. The key is not authority: resolve always validates it against a current offer.
export function blsSkillsSelection(selection) {
  if (!selection || selection.course!=='210549' || selection.skillsContext!=='bls-skills') return null;
  if (!selection.selectionId) return selection;
  if (typeof selection.selectionId!=='string' || !selection.selectionId.startsWith('skills:') || selection.selectionId.length>1024) return null;
  try {
    const a=JSON.parse(decodeURIComponent(selection.selectionId.slice(7)));
    if (!Array.isArray(a) || a.length!==6 || a[0]!=='509474' || a[1]!=='bls-skills' || typeof a[2]!=='string' ||
        !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(a[2]) || a[3]!=='Brian Ennis' || a[4]!=='Wilmington; Shipyard Blvd') return null;
    const [date,startTime]=a[2].split('T');
    for (const [key,value] of Object.entries({date,startTime,instructor:a[3],location:a[4]}))
      if (selection[key] && selection[key]!==value) return null;
    return {...selection,date,startTime,instructor:a[3],location:a[4]};
  } catch { return null; }
}
