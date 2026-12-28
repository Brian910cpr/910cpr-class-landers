(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.ResolvedSelectorAvailability = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // Customer sales never fall back to an external checkout or an unverified owned route.
  // Native capabilities are a server-maintained allow-list projected by the page generator.
  function registrationAction(course, context = {}, capabilities = {}) {
    course = course || {};
    const date = context.date || course.date || '';
    const time = context.startTime || course.startTime || '';
    const mariner = context.pagePath === uscgTotalPage;
    // The already-deployed skills service validates current availability again.
    const skillsByPage = {
      '/heartsaver.html': ['heartsaver', ['cpr-aed', 'first-aid-cpr-aed']],
      '/arc.html': ['arc', ['arc-blended']],
      '/hsi.html': ['hsi', ['hsi-blended']],
    };
    const skillsPage = skillsByPage[String(context.pagePath || '').toLowerCase()];
    const venue = value => ['Wilmington; Shipyard Blvd', ':: Wilmington; Shipyard Blvd'].includes(value)
      ? 'Wilmington; Shipyard Blvd' : '';
    if (String(course.courseId) === '509474' && skillsPage && skillsPage[0] === context.familyContext &&
        (!course.courseFamily || String(course.courseFamily).toLowerCase() === skillsPage[0]) &&
        skillsPage[1].includes(context.skillsContext) && context.skillsContextVerified === true &&
        /^\d{4}-\d{2}-\d{2}$/.test(date) && /^\d{2}:\d{2}$/.test(time) && Number.isFinite(startMinutes(time)) &&
        course.publicSelectable === true &&
        ['seated_class', 'dynamic_appointment'].includes(course.offerType) && course.durationMinutes === 45 &&
        course.schedulerConsumptionMinutes === 60 && course.cleanupBufferMinutes === 15 &&
        venue(course.location) && course.instructor && course.availabilityBlockId && !course.isFull &&
        !['closed','full','cancelled','canceled','completed'].includes(String(course.registrationStatus || course.registration_status || course.status || '').toLowerCase())) {
      const sources = [course.registrationUrl, course.appointmentUrl].filter(Boolean);
      const valid = sources.length > 0 && sources.every(value => {
        try {
          const u = new URL(value, 'https://www.910cpr.com');
          const q = u.searchParams;
          if (u.protocol !== 'https:' || !['www.910cpr.com','910cpr.com'].includes(u.host) ||
              u.pathname !== '/register/skills-session/' || u.username || u.password || u.hash) return false;
          for (const key of q.keys()) if (!['course','date','startTime','location','instructor','skillsContext','context'].includes(key) || q.getAll(key).length !== 1) return false;
          return q.get('course') === '509474' && q.get('date') === date && q.get('startTime') === time &&
            venue(q.get('location')) === venue(course.location) && q.get('instructor') === course.instructor &&
            (!q.has('skillsContext') || q.get('skillsContext') === context.skillsContext) &&
            (!q.has('context') || q.get('context') === context.familyContext) &&
            q.has('skillsContext') === q.has('context');
        } catch { return false; }
      });
      if (valid) {
        const q = new URLSearchParams({course:'509474',date,startTime:time,location:venue(course.location),
          instructor:course.instructor,skillsContext:context.skillsContext,context:context.familyContext});
        return {mode:'skills-reservation',href:'https://www.910cpr.com/register/skills-session/?'+q,
          label:'Schedule skills session',notice:'Skills reservation only. This form does not collect payment.'};
      }
    }
    const ids = [];
    let badIdentity = false;
    for (const value of [course.registrationUrl, course.appointmentUrl]) {
      if (!value) continue;
      try {
        const url = new URL(value, 'https://www.910cpr.com');
        if (url.protocol !== 'https:' || url.username || url.password || url.hash) { badIdentity = true;continue; }
        let values;
        if (['www.910cpr.com','910cpr.com'].includes(url.host) && url.pathname === '/register/') {
          values = url.searchParams.getAll('session');
          const codes = url.searchParams.getAll('course');
          if (codes.length > 1 || (codes.length && codes[0] !== String(course.courseId))) badIdentity = true;
        } else if (url.host === 'coastalcprtraining.enrollware.com' && url.pathname === '/enroll') {
          values = url.searchParams.getAll('id');
        } else { badIdentity = true;continue; }
        if (values.length !== 1 || !/^\d+$/.test(values[0])) { badIdentity = true;continue; }
        ids.push(values[0]);
      } catch { badIdentity = true; }
    }
    const sid = ids[0] || '';
    const cap = capabilities.sessions?.[sid];
    const closed = ['closed','full','cancelled','canceled','completed'].includes(String(course.registrationStatus || course.registration_status || course.status || '').toLowerCase()) || course.isFull === true;
    if (!mariner && !badIdentity && ids.length && ids.every(id => id === sid) && cap && !closed &&
        course.offerType === 'seated_class' && String(course.courseId) === String(cap.courseId) &&
        date === cap.date && Number.isFinite(startMinutes(time)) && startMinutes(time) === startMinutes(cap.startTime) &&
        course.location === cap.location) {
      return {mode:'native',href:'https://www.910cpr.com/register/?session='+encodeURIComponent(sid),label:'Register',notice:''};
    }
    // One-session checkout pilot. Require the exact fresh, seated public row.
    // The checkout endpoint independently rechecks the session before taking payment.
    const renewalPilot = 'lw-2ca91d11-4453-49ff-8b0f-f5112ecc4410';
    if (context.pagePath === '/bls.html' && String(course.courseId) === '359474' &&
        date === '2027-01-02' && time === '08:30' && course.offerType === 'seated_class' &&
        ['seated:request-c15a3749c5143e50f6e24da4b84e36077cfa9184630020649e0dd920b0aa8b65',
          'seated:' + renewalPilot, 'seated:' + renewalPilot.slice(3)].includes(course.availabilityBlockId) &&
        !closed && scheduleViewEligible(course, date, time, context)) {
      return {mode:'native',href:'https://www.910cpr.com/register/checkout/?session='+renewalPilot,
        label:'Register',notice:''};
    }
    if (context.showSchedulePreview === true && context.pagePath === '/bls.html' &&
        previewEligible(course, date, time)) {
      const clean = value => String(value || '').replace(/[\r\n]+/g, ' ').slice(0, 250);
      const subject = 'BLS class request: ' + date + ' ' + time;
      const body = [
        'I would like to request this class. I understand this is not a confirmed reservation.',
        '', 'Course: ' + clean(course.courseName || 'AHA BLS'),
        'Course ID: ' + clean(course.courseId), 'Date: ' + date, 'Start: ' + time + ' Eastern',
        'Duration: ' + clean(course.durationMinutes || 'Not supplied') + ' minutes',
        'Location: ' + clean(course.location), '', 'My name: '
      ].join('\r\n');
      return {mode:'schedule-preview',href:'mailto:brian@910cpr.com?subject='+encodeURIComponent(subject)+'&body='+encodeURIComponent(body),
        label:'Request This Session',notice:'Opens an email draft. This is not a reservation. 910CPR will confirm availability.'};
    }
    // Temporary customer intake: accept only a publisher-owned public time.
    // Keep genuine native and skills actions above this fallback.
    if (Object.hasOwn(emailRequestFamilies, context.pagePath) &&
        scheduleViewEligible(course, date, time, context)) {
      const clean = value => String(value || '').replace(/[\r\n]+/g, ' ').slice(0, 250);
      const family = emailRequestFamilies[context.pagePath];
      const seated = course.offerType === 'seated_class';
      const subject = family + ' class request: ' + date + ' ' + time;
      const body = [
        seated ? 'I would like to request a seat in this scheduled class. I understand my seat is not reserved until 910CPR confirms.'
          : 'I would like to request this time. I understand this is not a confirmed reservation.',
        '', 'Course: ' + clean(course.courseName || family),
        'Course ID: ' + clean(course.courseId), 'Date: ' + date, 'Start: ' + time + ' Eastern',
        'Duration: ' + clean(course.durationMinutes) + ' minutes',
        'Location: ' + clean(course.location),
        ...(mariner ? ['Requested documentation: USCG AMERHA-216 (full AHA Heartsaver Total curriculum)'] : []),
        '', 'My name: '
      ].join('\r\n');
      return {mode:'schedule-email-request',href:'mailto:brian@910cpr.com?subject='+encodeURIComponent(subject)+'&body='+encodeURIComponent(body),
        label:'Request This Session',notice:mariner ? '910CPR will confirm this time can cover the full Heartsaver Total course and AMERHA-216 documentation. This is not a reservation.'
          : seated ? 'Scheduled class. Your seat is not reserved until 910CPR confirms.'
          : 'Opens an email draft. Your seat is not reserved until 910CPR confirms.'};
    }
    if (scheduleViewEligible(course, date, time, context)) {
      return {mode:'schedule-view',href:'',label:'',
        notice:course.offerType === 'seated_class'
          ? 'Scheduled class. Online registration is not available for this time.'
          : 'Possible start time. Not a reservation; online registration is not available.'};
    }
    return {mode:'unavailable',href:'/classes/',label:'Browse bookable classes',notice:''};
  }

  function registrationDestination(course, context, capabilities) {
    return registrationAction(course, context, capabilities).href;
  }

  function businessNow(timeZone = "America/New_York", now = new Date()) {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(now).reduce((values, part) => {
      values[part.type] = part.value;
      return values;
    }, {});
    const hour = Number(parts.hour === "24" ? "0" : parts.hour);
    return {
      dateKey: `${parts.year}-${parts.month}-${parts.day}`,
      instant: now.getTime(),
      minutes: (hour * 60) + Number(parts.minute),
    };
  }

  function startMinutes(startTime) {
    const match = String(startTime || "").trim().match(/^(\d{1,2}):(\d{2})(?:\s*([AP]M))?$/i);
    if (!match) return Number.NaN;
    let hour = Number(match[1]);
    const minute = Number(match[2]);
    const meridiem = (match[3] || "").toUpperCase();
    if (meridiem) {
      hour %= 12;
      if (meridiem === "PM") hour += 12;
    }
    if (hour > 23 || minute > 59) return Number.NaN;
    return (hour * 60) + minute;
  }

  function isPastStart(day, slot, now) {
    if (!day || !slot) return true;
    if (Number.isFinite(now.instant) && slot.courses?.length &&
        slot.courses.every(course => course.offerType !== 'seated_class' &&
          course.validUntil && Date.parse(course.validUntil) <= now.instant)) return true;
    if (day.date < now.dateKey) return true;
    if (day.date > now.dateKey) return false;
    const minutes = startMinutes(slot.startTime);
    return !Number.isFinite(minutes) || minutes <= now.minutes;
  }

  function selectableStartTimes(day, now) {
    return (day?.startTimes || []).filter((slot) => !isPastStart(day, slot, now));
  }

  function isSelectableDate(day, now) {
    return Boolean(day && day.date >= now.dateKey && selectableStartTimes(day, now).length);
  }

  function filterDatesByCourse(dates, courseIds) {
    const ids = courseIds instanceof Set
      ? courseIds
      : new Set(Array.isArray(courseIds) ? courseIds.map(String) : [String(courseIds)]);
    return (Array.isArray(dates) ? dates : []).map((day) => {
      const startTimes = (day.startTimes || []).map((slot) => ({
        ...slot,
        courses: (slot.courses || []).filter((course) => ids.has(String(course.courseId))),
      })).filter((slot) => slot.courses.length);
      return { ...day, startTimes };
    }).filter((day) => day.startTimes.length);
  }

  function slotKey(course) {
    return [
      course.courseId,
      course.date,
      course.startTime,
      course.appointmentDayId || "",
      course.availabilityBlockId || "",
    ].join("|");
  }

  // Compatibility helpers for consumers that opt in to bounded fetching and
  // publication leases. Existing business-clock-only callers retain their API.
  async function fetchPublication(url, {request = fetch, timeoutMs = 10000} = {}) {
    let lastError;
    for (let attempt = 0; attempt < 2; attempt++) {
      const controller = new AbortController();
      let timer;
      try {
        return await Promise.race([
          (async () => {
            const response = await request(url, {cache: 'no-store', signal: controller.signal});
            if (!response.ok) throw Error('Publication request failed');
            const data = await response.json();
            if (data?.schemaVersion !== 'selector-resolved-availability.v1' || !Array.isArray(data.dates))
              throw Error('Publication has unexpected shape');
            return data;
          })(),
          new Promise((_, reject) => {
            timer = setTimeout(() => { controller.abort(); reject(Error('Publication request timed out')); }, timeoutMs);
          }),
        ]);
      } catch (error) { lastError = error; }
      finally { clearTimeout(timer); }
    }
    throw lastError;
  }

  function publicationNeedsRefresh(data, now = Date.now()) {
    const generated = Date.parse(data?.generatedAt);
    if (!Number.isFinite(generated) || generated > now || now - generated >= 45 * 60 * 1000) return true;
    const dynamic = data.dates.some(day => day.startTimes?.some(slot =>
      slot.courses?.some(course => course.offerType !== 'seated_class')));
    const expires = Date.parse(data.validUntil);
    return dynamic && (!Number.isFinite(expires) || expires <= now);
  }

  function hasSeatedPublication(data) {
    return Boolean(data?.dates?.some(day => day.startTimes?.some(slot =>
      slot.courses?.some(course => course.offerType === 'seated_class'))));
  }

  async function fetchCurrentPublication(versioned, {latest = false, request = fetch,
                                                     now = () => Date.now(), timeoutMs = 5000} = {}) {
    const pathname = versioned.split('?')[0];
    const family = /^\/data\/block-selector-availability\/([a-z0-9_]+)\.json$/.exec(pathname)?.[1];
    if (!family) throw Error('Invalid calendar feed path');
    let seatedFallback;
    const awaitingRefresh = () => Object.assign(Error('Calendar schedule is awaiting refresh'),
      {code: 'CALENDAR_AWAITING_REFRESH'});
    const read = async url => {
      const data = await fetchPublication(url, {request, timeoutMs});
      const current = now(), generated = Date.parse(data.generatedAt);
      if (data.pageKey !== family || !Number.isFinite(generated) ||
          generated > current || current - generated >= 45 * 60 * 1000)
        throw awaitingRefresh();
      if (publicationNeedsRefresh(data, current)) {
        if (hasSeatedPublication(data) && (!seatedFallback || generated >= Date.parse(seatedFallback.generatedAt)))
          seatedFallback = data;
        throw awaitingRefresh();
      }
      return data;
    };
    if (!latest && versioned !== pathname) {
      try { return await read(versioned); } catch (_) { /* Refresh from the current public feed below. */ }
    }
    const bucket = Math.floor(now() / 30000);
    try { return await read(pathname + '?current=' + bucket); }
    catch (error) {
      // Pages can serve an old snapshot from a shared cache even on a new visit.
      // Use a separate cache key once, without extending any availability lease.
      if (error.code === 'CALENDAR_AWAITING_REFRESH') {
        try { return await read(pathname + '?retry=' + bucket); }
        catch (_) { /* Keep only the known seated fallback below, if any. */ }
      }
      // The normal renderer still removes every expired dynamic choice.
      if (seatedFallback) return seatedFallback;
      throw error;
    }
  }

  function previewEligible(course, date, time) {
    return course.offerType === 'dynamic_appointment' && course.publicSelectable !== false &&
      !course.isFull && !['closed','full','cancelled','canceled','completed'].includes(
        String(course.registrationStatus || course.registration_status || course.status || '').toLowerCase()) &&
      String(course.courseFamily || '').toUpperCase() === 'BLS' &&
      course.date === date && course.startTime === time &&
      /^\d{4}-\d{2}-\d{2}$/.test(date) && /^\d{2}:\d{2}$/.test(time) &&
      Number.isFinite(startMinutes(time)) && ['Wilmington; Shipyard Blvd',':: Wilmington; Shipyard Blvd'].includes(course.location);
  }

  // The maritime cover page shares both public Total course options, not unrelated Heartsaver or standalone skills.
  const uscgTotalPage = "/courses/uscg-first-aid-cpr-aed.html";
  const uscgTotalCourses = new Set(["209809","329495"]);
  const emailRequestFamilies = Object.freeze({"/bls.html":"BLS","/acls.html":"ACLS","/pals.html":"PALS","/heartsaver.html":"Heartsaver",[uscgTotalPage]:"USCG Heartsaver Total","/arc.html":"Red Cross","/hsi.html":"HSI","/family-cpr.html":"Family & Friends CPR"});

  const scheduleViewFamilies = {
    '/bls.html': ['BLS'],
    '/acls.html': ['ACLS'], '/pals.html': ['PALS'],
    '/heartsaver.html': ['HEARTSAVER'], [uscgTotalPage]: ['HEARTSAVER'], '/family-cpr.html': ['HEARTSAVER'],
    '/arc.html': ['ARC'], '/hsi.html': ['HSI', 'BLS'],
  };

  // Informational dates use the current publisher's accepted public rows.
  // Do not turn an old link, synthetic offer, or shared skills context into checkout.
  const choiceToken = value => typeof value === 'string' && /^[A-Za-z0-9:_-]{1,160}$/.test(value);
  const advancedChoiceCourses = Object.freeze({'/acls.html':['241108','209818'],'/pals.html':['209805','251496']});
  function scheduleViewProof(payload, pagePath) {
    const guard = payload?.liveAvailabilityGuard;
    if (!Object.hasOwn(scheduleViewFamilies, pagePath) || payload?.publicPage !== 'docs' + pagePath ||
        guard?.enabled !== true || !Array.isArray(guard.renderedDates) || !Array.isArray(guard.sourceBlocksUsed)) return null;
    return {pagePath, generatedAt:Date.parse(payload.generatedAt), validUntil:Date.parse(payload.validUntil),
      days:new Set(guard.renderedDates), blocks:new Set(guard.sourceBlocksUsed),
      choiceGenerationId:choiceToken(payload.choiceGenerationId) ? payload.choiceGenerationId : null,
      choiceBlocks:new Set(Array.isArray(guard.choiceBlocksUsed) ? guard.choiceBlocksUsed.filter(choiceToken) : [])};
  }

  function scheduleViewEligible(course, date, time, context) {
    const path = context.pagePath;
    const families = Object.hasOwn(scheduleViewFamilies, path) ? scheduleViewFamilies[path] : null;
    const proof = context.scheduleView;
    const now = context.instant ?? Date.now();
    if ((path === uscgTotalPage && (!uscgTotalCourses.has(String(course.courseId)) || proof?.pagePath !== path)) ||
        !families?.includes(String(course.courseFamily || '').toUpperCase()) || !proof ||
        !Number.isFinite(proof.generatedAt) || proof.generatedAt > now || now - proof.generatedAt > 45 * 60 * 1000 ||
        !proof.days.has(date) || !proof.blocks.has(course.availabilityBlockId) ||
        course.publicSelectable === false || course.isFull || course.isPrivate || course.publicVisible === false ||
        ['closed','full','cancelled','canceled','completed','private','unlisted'].includes(
          String(course.registrationStatus || course.registration_status || course.status || '').toLowerCase()) ||
        !/^\d+$/.test(String(course.courseId)) || String(course.courseId) === '509474' ||
        !/^\d{4}-\d{2}-\d{2}$/.test(date) || !/^\d{2}:\d{2}$/.test(time) || !Number.isFinite(startMinutes(time)) ||
        course.date !== date || course.startTime !== time ||
        !['Wilmington; Shipyard Blvd',':: Wilmington; Shipyard Blvd'].includes(course.location) ||
        !(Number(course.durationMinutes) > 0)) return false;
    const local = context.scheduleViewClock || businessNow('America/New_York', new Date(now));
    if (date < local.dateKey || (date === local.dateKey && startMinutes(time) <= local.minutes)) return false;
    if (course.offerType === 'request_only_choice') {
      // Only the publisher may attest an uncommitted full-course choice. Never
      // infer zero demand from an empty or unavailable registration count.
      return proof.pagePath === path && advancedChoiceCourses[path]?.includes(String(course.courseId)) &&
        // Full advanced courses must never be rendered from a shortened skills/default duration.
        Number.isInteger(course.durationMinutes) && course.durationMinutes >= 240 &&
        course.authority === 'verified-advanced-choice.v1' && course.choiceState === 'verified_uncommitted' &&
        course.scheduleRole === 'open_day' && course.publicSelectable === true &&
        choiceToken(course.choiceBlockId) && choiceToken(course.choiceAlternativeId) &&
        choiceToken(proof.choiceGenerationId) && course.choiceGenerationId === proof.choiceGenerationId &&
        proof.choiceBlocks?.has(course.choiceBlockId) && course.countAvailable === true &&
        course.activeRegistrationCount === 0 && course.pendingPaymentRegistrationCount === 0 &&
        course.hasStaleCommitment === false && typeof course.instructor === 'string' && !!course.instructor.trim() &&
        !course.registrationUrl && !course.appointmentUrl && !course.bookingUrl &&
        proof.validUntil > now && Date.parse(course.validUntil) > now;
    }
    if (course.offerType === 'seated_class') {
      if (course.authority === "native-bls-skills-seated.v1" &&
          (path !== "/bls.html" || String(course.courseId) !== "210549" || !(Date.parse(course.validUntil)>now))) return false;
      return /^seated:[0-9a-z-]+$/i.test(course.availabilityBlockId) && Boolean(course.instructor);
    }
    return course.offerType === 'dynamic_appointment' && proof.validUntil > now &&
      (!course.validUntil || Date.parse(course.validUntil) > now);
  }

  // A menu row is informational. Only the same check used by checkout can
  // turn a live schedule row into a payment link. Never dismiss into mailto.
  const checkoutFormEndpoint = "https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/public-registration/generic/form";
  const verifiedSession = /^(?:\d+|lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/;
  const checkoutEastern = new Intl.DateTimeFormat("en-CA", {timeZone:"America/New_York",
    year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hourCycle:"h23"});
  const liveCheckoutPending = new Map();
  async function liveCheckoutOption(course, context, request = fetch) {
    const date = context.date, time = context.startTime;
    if (course.offerType === 'request_only_choice') return null;
    if (!scheduleViewEligible(course,date,time,context) || typeof course.instructor !== "string" ||
        !course.instructor.trim()) return null;
    const dynamic = course.offerType === "dynamic_appointment";
    const blsSkills = context.pagePath === "/bls.html" && String(course.courseId) === "210549";
    if (blsSkills && (course.instructor !== "Brian Ennis" || course.durationMinutes !== 45 ||
        course.cleanupBufferMinutes !== 15 || course.location !== "Wilmington; Shipyard Blvd")) return null;
    // A request-only placeholder lacks the native publisher's explicit selection and room proof.
    if (dynamic && !blsSkills && (course.publicSelectable !== true || !Array.isArray(course.sourceSessionIds) ||
        course.authority !== "native-full-course.v2" || course.nativeScopeId !== "brian-shipyard-b.v1" ||
        course.resource !== "Wilmington; Shipyard Blvd" || course.location !== "Wilmington; Shipyard Blvd")) return null;
    if (!dynamic && course.offerType !== "seated_class") return null;
    const location = dynamic || blsSkills ? course.location : "910CPR Office - Shipyard Blvd";
    const query = new URLSearchParams({course:String(course.courseId),date,startTime:time,
      location,instructor:course.instructor});
    if (blsSkills) query.set("skillsContext", "bls-skills");
    const sessionId = !dynamic && !blsSkills && course.session_id ? String(course.session_id) : '';
    if (sessionId) {
      if (!verifiedSession.test(sessionId)) return null;
      query.set('session', sessionId);
    }
    const key = query.toString();
    async function verify() {
      try {
        const r = await request(checkoutFormEndpoint + "?" + key, {cache:"no-store",signal:AbortSignal.timeout(6500)});
        if (!r.ok) return null;
        const m = await r.json();
        if (m.ok !== true || m.nativeReady === false || m.profile?.schemaVersion !== "native-checkout.form.v1" ||
            m.selection?.course !== String(course.courseId) || !Number.isInteger(m.profile?.baseCents) ||
            m.profile.baseCents <= 0 || !Number.isInteger(m.session?.remainingSeats) || m.session.remainingSeats < 1) return null;
        const when = new Date(m.session.startsAt);
        if (!Number.isFinite(+when)) return null;
        const bits = Object.fromEntries(checkoutEastern.formatToParts(when).map(x => [x.type,x.value]));
        if (bits.year+"-"+bits.month+"-"+bits.day !== date || bits.hour+":"+bits.minute !== time) return null;
        if (blsSkills) {
          if (m.selection.skillsContext !== "bls-skills" || m.profile.profileKey !== "native_bls_skills_only" ||
              m.profile.baseCents !== 5500 || m.session.remainingSeats > 2 || m.session.durationMinutes !== 45 ||
              !m.profile.fields?.some(f => f.wire === "onlineCompleted" && f.required === true) ||
              JSON.stringify(m.profile.defaultChoices) !== '["skills_only"]' ||
              typeof m.selection.selectionId !== "string" || !m.selection.selectionId.startsWith("skills:")) return null;
          return {href:"/register/checkout/?" + key,remainingSeats:m.session.remainingSeats};
        }
        if (verifiedSession.test(m.selection.session || "")) {
          if (sessionId && m.selection.session !== sessionId) return null;
          return {href:"/register/checkout/?session=" + encodeURIComponent(m.selection.session),
            remainingSeats:m.session.remainingSeats};
        }
        return dynamic && typeof m.selection.selectionId === "string" && m.selection.selectionId.length > 0
          ? {href:"/register/checkout/?" + key, remainingSeats:m.session.remainingSeats} : null;
      } catch { return null; }
    }
    if (request !== fetch) return verify();
    if (!liveCheckoutPending.has(key)) {
      liveCheckoutPending.set(key,verify().finally(() => liveCheckoutPending.delete(key)));
    }
    return liveCheckoutPending.get(key);
  }
  async function liveCheckoutHref(course, context, request = fetch) {
    return (await liveCheckoutOption(course, context, request))?.href || null;
  }

  function seatedClassOffers(dates, context) {
    const seen = new Set(), rows = [];
    for (const day of dates || []) for (const slot of day.startTimes || []) for (const course of slot.courses || []) {
      const options = {...context, date:day.date, startTime:slot.startTime};
      if (course.offerType !== 'seated_class' || !scheduleViewEligible(course, day.date, slot.startTime, options)) continue;
      const key = [course.courseId, day.date, slot.startTime, course.location, course.instructor].join('|');
      if (seen.has(key)) continue;
      seen.add(key);
      rows.push({course, context:options});
    }
    return rows.sort((a,b) => (a.context.date+'T'+a.context.startTime).localeCompare(b.context.date+'T'+b.context.startTime));
  }

  async function renderSeatedClasses(host, dates, context) {
    if (!host) return;
    const generation = {};
    host.seatGeneration = generation;
    const candidates = seatedClassOffers(dates, context).slice(0,24);
    const verified = await Promise.all(candidates.map(async row => ({...row,
      option:await liveCheckoutOption(row.course, row.context)})));
    if (host.seatGeneration !== generation || !host.isConnected) return;
    host.replaceChildren();
    const rows = verified.filter(row => row.option).slice(0,6);
    host.hidden = !rows.length;
    if (!rows.length) return;
    const heading = document.createElement('h2');
    heading.textContent = 'Scheduled classes with open seats';
    const help = document.createElement('p');
    help.textContent = 'Join an existing class. Choose the course that meets your requirement.';
    const list = document.createElement('div');
    list.className = 'scheduled-seat-list';
    for (const {course,context:selection,option} of rows) {
      const card = document.createElement('article');
      card.className = 'course is-seated';
      const title = document.createElement('h3');
      title.textContent = course.courseName;
      const when = document.createElement('p');
      const instant = new Date(selection.date+'T12:00:00Z');
      when.textContent = instant.toLocaleDateString('en-US',{timeZone:'UTC',weekday:'short',month:'short',day:'numeric',year:'numeric'}) +
        ' · ' + (course.displayStartTime || selection.startTime) + ' Eastern';
      const venue = document.createElement('p');
      venue.textContent = course.location;
      const seats = document.createElement('p');
      seats.textContent = option.remainingSeats + (option.remainingSeats === 1 ? ' seat available' : ' seats available');
      const link = document.createElement('a');
      link.className = 'register-link';
      link.href = option.href;
      link.textContent = 'Register';
      link.setAttribute('aria-label','Register for '+course.courseName+' on '+when.textContent);
      card.append(title,when,venue,seats,link);
      list.appendChild(card);
    }
    host.append(heading,help,list);
  }
  function applyCustomerCheckout(link, notice, course, context, action) {
    if (action.mode === "skills-reservation") return;
    // Verified request-only choices intentionally have no checkout. Keep the
    // exact informational email-draft action instead of replacing it with a probe.
    if (course.offerType === "request_only_choice" && action.mode === "schedule-email-request" &&
        scheduleViewEligible(course, context.date, context.startTime, context)) {
      const expected = registrationAction(course, context);
      if (expected.href === action.href && expected.mode === action.mode) return;
    }
    link.removeAttribute("href");
    link.hidden = true;
    notice.textContent = "Checking online availability…";
    liveCheckoutHref(course,context).then(href => {
      if (!link.isConnected || !notice.isConnected) return;
      if (href) {
        link.href = href;
        link.textContent = "Register";
        link.className = "register-link";
        link.hidden = false;
        notice.textContent = "";
        notice.hidden = true;
      } else {
        notice.textContent = "Online booking isn’t available for this time.";
      }
    });
  }

  function datesForPublication(dates, validUntil, instant = Date.now(), capabilities, options = {}) {
    const live = value => Number.isFinite(Date.parse(value)) && Date.parse(value) > instant;
    // Existing classic-script family pages supply the verified capabilities.
    const cap = capabilities ?? (typeof nativeClassCapabilities !== 'undefined' ? nativeClassCapabilities : null);
    const scheduleViewClock = options.scheduleView ? businessNow('America/New_York', new Date(instant)) : null;
    return (Array.isArray(dates) ? dates : []).map(day => ({...day,
      startTimes: (day.startTimes || []).map(slot => ({...slot,
        courses: (slot.courses || []).filter(course => {
          if (course.offerType !== 'seated_class' && (!live(validUntil) || (course.validUntil && !live(course.validUntil)))) return false;
          if (!cap && !options.skillsContextVerified) return true;
          const mode = registrationAction(course, {
            pagePath:options.pagePath, familyContext:options.familyContext,
            skillsContext:options.skillsContext, skillsContextVerified:options.skillsContextVerified,
            date:day.date, startTime:slot.startTime, scheduleView:options.scheduleView, scheduleViewClock, instant,
          }, cap || {}).mode;
          return mode === 'native' || mode === 'skills-reservation' || mode === 'schedule-email-request' || mode === 'schedule-view' ||
            (options.showSchedulePreview === true && previewEligible(course, day.date, slot.startTime));
        }),
      })).filter(slot => slot.courses.length),
    })).filter(day => day.startTimes.length);
  }

  return {
    schemaVersion: "selector-resolved-availability.v1",
    businessNow,
    registrationDestination,
    registrationAction,
    startMinutes,
    isPastStart,
    selectableStartTimes,
    isSelectableDate,
    filterDatesByCourse,
    slotKey,
    fetchPublication,
    fetchCurrentPublication,
    publicationNeedsRefresh,
    hasSeatedPublication,
    datesForPublication,
    scheduleViewProof,
    scheduleViewEligible,
    liveCheckoutHref,
    liveCheckoutOption,
    seatedClassOffers,
    renderSeatedClasses,
    applyCustomerCheckout,
  };
});

(function installMaximSupportChat() {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  if (!/^\/corp\/maxim(?:\.html)?\/?$/.test(window.location.pathname)) return;

  function install() {
    document.querySelector(".chat-shell")?.remove();

    window._support = window._support || { ui: {}, user: {} };
    const support = window._support;
    support.account = "168a2136-bb03-4c4d-a39a-764bd189f30d";
    support.ui.contactMode = "default";
    support.ui.enableKb = "false";
    support.ui.mailbox = "87557538";
    support.ui.styles = { widgetColor: "#258544" };
    support.ui.shoutboxFacesMode = "brand-avatar";
    support.ui.widget = {
      icon: "webChat",
      allowBotProcessing: "true",
      slug: "coastal-cpr-training-slash-910cpr-com",
      label: {
        text: "Let me know if you have any questions!",
        mode: "notification",
        delay: 10,
        primary: "",
        secondary: "",
      },
      position: "bottom-left",
    };
    support.ui.overrides = support.ui.overrides || {};
    support.ui.overrides.confirmationMessage = "Thanks! Your message has been submitted. We'll get back to you here or via email.";
    support.ui.user = { authpath: "/m/api/reamaze/v2/customers/auth?brand=4875169" };

    if (!document.querySelector('script[src="https://cdn.reamaze.com/assets/reamaze-godaddy-loader.js"]')) {
      const loader = document.createElement("script");
      loader.async = true;
      loader.src = "https://cdn.reamaze.com/assets/reamaze-godaddy-loader.js";
      document.head.appendChild(loader);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install, { once: true });
  } else {
    install();
  }
})();
