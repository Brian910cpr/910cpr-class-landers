(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.ResolvedSelectorAvailability = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // Customer sales never fall back to an external checkout or an unverified owned route.
  // Native capabilities are a server-maintained allow-list projected by the page generator.
  const JAN2_RENEWAL_DAY = '2027-01-02';
  const JAN2_RENEWAL_ID = '359474';
  const JAN2_RENEWAL_START = '08:30';
  const JAN2_RENEWAL_BOUNDARY = Date.parse('2027-01-02T13:30:00Z');
  const JAN2_PROOF_MAX_AGE_MS = 45_000;

  const JAN2_RENEWAL_STATUS_URL = 'https://schedule.910cpr.com/public/renewal-2027-01-02';

  function createJan2RenewalLookup({changed, request = fetch, clock = Date.now}) {
    let proof = null, inFlight = null, retryAfter = 0, sequence = 0;
    return {
      state() { return {proof, pending: inFlight !== null}; },
      refresh(active) {
        if (!active) {
          if (inFlight) { ++sequence; inFlight.abort(); inFlight = null; }
          proof = null;
          return;
        }
        const instant = clock();
        if (instant >= JAN2_RENEWAL_BOUNDARY || inFlight || instant < retryAfter) return;
        const serial = ++sequence, abort = new AbortController();
        inFlight = abort;
        const timeout = setTimeout(() => abort.abort(), 5000);
        void (async () => {
          try {
            const res = await request(JAN2_RENEWAL_STATUS_URL, {
              method:'GET', credentials:'omit', cache:'no-store', redirect:'error', signal:abort.signal,
            });
            const payload = res.ok ? await res.json() : null;
            if (serial !== sequence) return;
            proof = !abort.signal.aborted && typeof payload?.available === 'boolean'
              ? {available:payload.available, checkedAt:clock()} : null;
          } catch (_) {
            if (serial === sequence) proof = null;
          } finally {
            clearTimeout(timeout);
            if (serial === sequence) {
              inFlight = null;
              retryAfter = clock() + 30_000;
              changed();
            }
          }
        })();
      },
    };
  }

  function jan2RenewalProofIsFresh(proof, instant) {
    return proof?.available === true && Number.isFinite(proof.checkedAt) &&
      Number.isFinite(instant) && proof.checkedAt <= instant &&
      instant - proof.checkedAt < JAN2_PROOF_MAX_AGE_MS && instant < JAN2_RENEWAL_BOUNDARY;
  }

  function jan2RenewalDates(dates, context) {
    if (context?.pagePath !== '/bls.html' || context.enabled !== true ||
        context.selectedDate !== JAN2_RENEWAL_DAY || !context.courseIds?.includes(JAN2_RENEWAL_ID)) return dates;
    const ready = jan2RenewalProofIsFresh(context.proof, context.instant);
    let found = false;
    const updated = dates.map(day => {
      if (day.date !== JAN2_RENEWAL_DAY) return day;
      found = true;
      const slots = day.startTimes.map(slot => ({
        ...slot, courses: slot.courses.filter(course => String(course.courseId) !== JAN2_RENEWAL_ID),
      })).filter(slot => slot.courses.length);
      if (ready) {
        const renewal = {date:JAN2_RENEWAL_DAY, startTime:JAN2_RENEWAL_START, courseId:JAN2_RENEWAL_ID,
          courseName:'AHA BLS Provider Renewal', courseFamily:'BLS', deliveryMode:'classroom',
          durationMinutes:120, displayStartTime:'8:30 AM', location:'Wilmington; Shipyard Blvd',
          offerType:'seated_class', jan2RenewalLiveRequest:true};
        const index = slots.findIndex(slot => slot.startTime === JAN2_RENEWAL_START);
        if (index !== -1) {
          slots[index] = {...slots[index], courses:[...slots[index].courses, renewal]};
        } else {
          slots.push({startTime:JAN2_RENEWAL_START, displayStartTime:'8:30 AM', courses:[renewal]});
        }
        slots.sort((a, b) => a.startTime.localeCompare(b.startTime));
      }
      return {...day, startTimes:slots};
    });
    // Never create a different day on a stale/missing calendar response.
    return found ? updated : dates;
  }

  function registrationAction(course, context = {}, capabilities = {}) {
    course = course || {};
    const date = context.date || course.date || '';
    const time = context.startTime || course.startTime || '';
    const mariner = context.pagePath === uscgTotalPage;
    if (course.jan2RenewalLiveRequest === true) {
      const instant = context.instant ?? Date.now();
      const verified = context.jan2Renewal?.enabled === true && context.pagePath === '/bls.html' &&
        date === JAN2_RENEWAL_DAY && time === JAN2_RENEWAL_START &&
        course.date === date && course.startTime === time && String(course.courseId) === JAN2_RENEWAL_ID &&
        course.offerType === 'seated_class' && course.location === 'Wilmington; Shipyard Blvd' &&
        course.durationMinutes === 120 && !course.registrationUrl && !course.appointmentUrl &&
        jan2RenewalProofIsFresh(context.jan2Renewal.proof, instant);
      if (!verified) return {mode:'unavailable',href:'/classes/',label:'Browse bookable classes',notice:''};
      const subject = 'BLS class request: 2027-01-02 08:30';
      const body = [
        'I would like to request a seat in this scheduled class. I understand my seat is not reserved until 910CPR confirms.',
        '', 'Course: AHA BLS Provider Renewal', 'Course ID: 359474', 'Date: 2027-01-02',
        'Start: 08:30 Eastern', 'Duration: 120 minutes', 'Location: Wilmington; Shipyard Blvd', '', 'My name: '
      ].join('\r\n');
      return {mode:'schedule-email-request',href:'mailto:brian@910cpr.com?subject='+encodeURIComponent(subject)+'&body='+encodeURIComponent(body),
        label:'Request This Session',notice:'Scheduled class. Your seat is not reserved until 910CPR confirms.'};
    }

    if (Object.hasOwn(course, 'seatedRequestProof') || Object.hasOwn(course, 'requestProofValidUntil')) {
      const now = context.instant ?? Date.now(), stop = Date.parse(course.requestProofValidUntil);
      const generated = context.scheduleView?.generatedAt;
      if (course.seatedRequestProof !== 'seated-request-only.v1' || course.offerType !== 'seated_class' ||
          course.registrationUrl || course.appointmentUrl ||
          !Number.isFinite(now) || !Number.isFinite(generated) || !Number.isFinite(stop) ||
          now < generated || stop <= now || stop > generated + 5 * 60 * 1000) {
        return {mode:'unavailable',href:'/classes/',label:'Browse bookable classes',notice:''};
      }
    }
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
  function scheduleViewProof(payload, pagePath) {
    const guard = payload?.liveAvailabilityGuard;
    if (!Object.hasOwn(scheduleViewFamilies, pagePath) || payload?.publicPage !== 'docs' + pagePath ||
        guard?.enabled !== true || !Array.isArray(guard.renderedDates) || !Array.isArray(guard.sourceBlocksUsed)) return null;
    return {pagePath, generatedAt:Date.parse(payload.generatedAt), validUntil:Date.parse(payload.validUntil),
      days:new Set(guard.renderedDates), blocks:new Set(guard.sourceBlocksUsed)};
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
    if (course.offerType === 'seated_class') {
      return /^seated:[0-9a-z-]+$/i.test(course.availabilityBlockId) && Boolean(course.instructor);
    }
    return course.offerType === 'dynamic_appointment' && proof.validUntil > now &&
      (!course.validUntil || Date.parse(course.validUntil) > now);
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
          // Explicit request proof is never eligible via the generic seated/preview bypass.
          if (Object.hasOwn(course, 'seatedRequestProof') || Object.hasOwn(course, 'requestProofValidUntil')) {
            return registrationAction(course, {
              pagePath:options.pagePath, date:day.date, startTime:slot.startTime,
              scheduleView:options.scheduleView, scheduleViewClock, instant,
            }, {}).mode === 'schedule-email-request';
          }
          if (!cap && !options.skillsContextVerified) return true;
          const mode = registrationAction(course, {
            pagePath:options.pagePath, familyContext:options.familyContext,
            skillsContext:options.skillsContext, skillsContextVerified:options.skillsContextVerified,
            date:day.date, startTime:slot.startTime, scheduleView:options.scheduleView, scheduleViewClock, instant,
            jan2Renewal:options.jan2Renewal,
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
    jan2RenewalDates,
    createJan2RenewalLookup,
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
