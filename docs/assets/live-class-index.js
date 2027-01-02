(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.LiveClassIndex = api;
})(typeof globalThis === 'object' ? globalThis : this, function () {
  'use strict';

  const sources = Object.freeze({
    bls: '/bls.html',
    heartsaver: '/heartsaver.html',
    acls: '/acls.html',
    pals: '/pals.html',
    arc: '/arc.html',
    hsi: '/hsi.html',
    family_cpr: '/family-cpr.html',
    uscg_first_aid_cpr_aed: '/uscg-elementary-first-aid-cpr.html',
  });
  const sourceLabels = Object.freeze({bls:'BLS',acls:'ACLS',pals:'PALS',heartsaver:'Heartsaver',
    family_cpr:'Family & Friends',hsi:'HSI',arc:'Red Cross',uscg_first_aid_cpr_aed:'Maritime'});
  const checkoutPath = /^\/register\/checkout\/\?session=(?:\d+|lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/;
  const rowKey = row => [row.context.date, row.context.startTime, row.course.courseId,
    row.course.location.replace(/^::\s*/, ''), row.course.instructor].join('|');
  const whenKey = row => row.context.date + 'T' + row.context.startTime;
  const dateLabel = day => new Date(day + 'T12:00:00Z').toLocaleDateString('en-US', {
    timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric', year: 'numeric',
  });

  async function load(resolver, feeds = sources) {
    const publications = await Promise.allSettled(Object.entries(feeds).map(async ([family, pagePath]) => {
      const payload = await resolver.fetchCurrentPublication(
        '/data/block-selector-availability/' + family + '.json', {latest: true}
      );
      const scheduleView = resolver.scheduleViewProof(payload, pagePath);
      if (!scheduleView) throw new Error('Ineligible publication');
      return resolver.seatedClassOffers(payload.dates, {pagePath, scheduleView});
    }));
    const candidates = new Map();
    for (const outcome of publications) if (outcome.status === 'fulfilled') for (const row of outcome.value) {
      const key = rowKey(row);
      if (!candidates.has(key) || (!candidates.get(key).course.session_id && row.course.session_id)) candidates.set(key, row);
    }
    // Bound simultaneous calls without hiding later legitimate classes.
    const ordered = [...candidates.values()].sort((a, b) => whenKey(a).localeCompare(whenKey(b)));
    const verified = new Map();
    for (let i = 0; i < ordered.length; i += 6) {
      const batch = await Promise.allSettled(ordered.slice(i, i + 6).map(async row => {
        const option = await resolver.liveCheckoutOption(row.course, row.context);
        return option && checkoutPath.test(option.href) && Number.isInteger(option.remainingSeats) &&
          option.remainingSeats > 0 ? {...row, option} : null;
      }));
      for (const item of batch) if (item.status === 'fulfilled' && item.value) {
        verified.set(item.value.option.href, item.value);
      }
    }
    return {rows: [...verified.values()], partial: publications.some(p => p.status === 'rejected')};
  }

  function publicManifest(result, now = Date.now()) {
    const utc = n => new Date(n).toISOString();
    return {
      schemaVersion:'landerware.public-scheduled-checkout.v1',
      generatedAt:utc(now), validUntil:utc(now + 45 * 60 * 1000),
      timeZone:'America/New_York', coverage:result.partial ? 'partial' : 'complete',
      classes:result.rows.map(({course, context, option}) => ({
        name:course.courseName, family:course.courseFamily, date:context.date, startTime:context.startTime,
        durationMinutes:course.durationMinutes, location:course.location.replace(/^::\s*/, ''),
        remainingSeats:option.remainingSeats, bookingUrl:'https://www.910cpr.com' + option.href,
      })),
    };
  }

  const exactSession = /^(?:\d+|lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/;
  const base = 'https://www.910cpr.com';
  const form = 'https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/public-registration/generic/form';
  const tz = new Intl.DateTimeFormat('en-CA', {timeZone:'America/New_York',year:'numeric',
    month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const communityEvent = {
    date:'2027-02-15', startTime:'11:00', location:'Earl Jackson Pool', durationMinutes:180,
    paths:{
      'nseaswim-pool-family-2027-02-15':{path:'/pool#register',legacyPath:'/pool',mode:'free_registration',label:'Reserve free spot'},
      'nseaswim-pool-bls-2027-02-15':{path:'/poolbls#register',legacyPath:'/poolbls',mode:'event_registration',label:'Register for BLS · $25'},
    },
  };
  function communityOption(row, href) {
    if (row.date !== communityEvent.date || row.startTime !== communityEvent.startTime ||
        row.location !== communityEvent.location || row.durationMinutes !== communityEvent.durationMinutes) return null;
    return Object.values(communityEvent.paths).find(x => (x.path === href || x.legacyPath === href) && x.mode === row.registrationMode) || null;
  }
  function safePublicName(value) {
    return typeof value === 'string' && value.trim().length <= 180 && !/[\x00-\x1f<>]/.test(value) &&
      !value.includes('@') ? value.trim() : '';
  }

  // Only an explicit current operational attestation may establish demand.
  // Public visibility and route eligibility are independently validated below.
  function attestedDemand(s) {
    if (s.operational_has_active_seat === true && s.operational_commitment_state === 'attested_active') return 'occupied';
    if (s.operational_has_active_seat === false && s.operational_commitment_state === 'empty' &&
        s.count_available === true && s.active_registration_count === 0 &&
        s.pending_payment_registration_count === 0 && s.operational_has_stale_commitment === false) return 'empty';
    return 'unknown';
  }

  // Optional internal classifier output. This is not a public input or a
  // source of eligibility: the producer must supply a complete same-snapshot
  // resource/choice classification, including non-display protected blocks.
  // Without it, do not manufacture a generation or retire any class.
  function verifiedChoiceMembership(snapshot, proof, now) {
    if (proof?.complete !== true || proof.snapshotGeneratedAt !== snapshot.generated_at ||
        !choiceToken(proof.generationId) || !Array.isArray(proof.members) || !proof.members.length ||
        !Array.isArray(proof.protectedBlockIds) || !proof.protectedBlockIds.every(choiceToken) ||
        new Set(proof.protectedBlockIds).size !== proof.protectedBlockIds.length) return null;
    const members = new Map(), alternatives = new Set(), blocked = new Set(proof.protectedBlockIds);
    const rows = new Map();
    for (const s of snapshot.sessions) {
      if (!s?.canonical_session_id) continue;
      const id = s.canonical_session_id;
      rows.set(id, rows.has(id) ? null : s);
    }
    for (const m of proof.members) {
      const s = rows.get(m?.canonicalSessionId);
      if (!s || members.has(m.canonicalSessionId) || !choiceToken(m.choiceBlockId) ||
          !choiceToken(m.choiceAlternativeId) ||
          !['verified_uncommitted','protected'].includes(m.state)) return null;
      const key = m.choiceBlockId+'|'+m.choiceAlternativeId;
      if (alternatives.has(key)) return null;
      alternatives.add(key);
      if (m.state === 'verified_uncommitted') {
        const starts=Date.parse(s.start_at), ends=Date.parse(s.end_at);
        if (attestedDemand(s) !== 'empty' || s.visibility !== 'public' ||
            !['scheduled','active'].includes(s.session_status) || s.registration_status !== 'open' ||
            s.registration_backend !== 'landerware' || !exactSession.test(s.external_class_id || '') ||
            !(starts > now) || !(ends > starts) || starts > now + 90*86400000) return null;
      } else {
        blocked.add(m.choiceBlockId);
      }
      members.set(m.canonicalSessionId,m);
    }
    return {generationId:proof.generationId,members,blocked:[...blocked].sort()};
  }

  // The authenticated canonical snapshot already limits input to operational
  // rows. Nothing outside these explicit public display fields escapes it.
  async function canonicalManifest(snapshot, request, now = Date.now(), choiceProof = null) {
    const generated = Date.parse(snapshot?.generated_at);
    if (snapshot?.schema_version !== '910cpr-canonical-scheduling-demand.v1' ||
        !Number.isFinite(generated) || generated > now || now - generated >= 45*60*1000 ||
        !Array.isArray(snapshot.sessions)) throw Error('Unavailable canonical schedule');
    const choice = verifiedChoiceMembership(snapshot, choiceProof, now);
    const seen = new Set();
    const prepared = [];
    for (const s of snapshot.sessions) {
      const starts = Date.parse(s?.start_at), ends = Date.parse(s?.end_at);
      const name = safePublicName(s?.course_name);
      const location = safePublicName(s?.location_name)?.replace(/^::\s*/, '');
      if (s?.visibility !== 'public' || !['scheduled','active'].includes(s.session_status) ||
          !name || !location || !(starts > now) || !(ends > starts) ||
          starts > now + 90*86400000 || !s.canonical_session_id || seen.has(s.canonical_session_id)) continue;
      seen.add(s.canonical_session_id);
      const member=choice?.members.get(s.canonical_session_id);
      if (member?.state==='verified_uncommitted') continue;
      const bits = Object.fromEntries(tz.formatToParts(new Date(starts)).map(x => [x.type,x.value]));
      const date = bits.year+'-'+bits.month+'-'+bits.day;
      const startTime = bits.hour+':'+bits.minute;
      const id = s.registration_backend === 'landerware' && s.registration_status === 'open' &&
        exactSession.test(s.external_class_id || '') ? s.external_class_id : null;
      const special = s.registration_status === 'open' ? communityEvent.paths[s.external_class_id] : null;
      const durationMinutes = (ends-starts)/60000;
      const event = special && communityOption({date,startTime,location,durationMinutes,registrationMode:special.mode},special.path);
      const demandState=attestedDemand(s);
      prepared.push({starts, id:event||member?null:id, row:{name,date,startTime,location,
        ...(member?{choiceBlockId:member.choiceBlockId,choiceAlternativeId:member.choiceAlternativeId}:{}),
        demandState, ...(demandState==='occupied'?{scheduleRole:'anchor'}:{}),
        durationMinutes,remainingSeats:null,bookingUrl:event?base+event.path:null,
        registrationMode:event?event.mode:s.registration_status === 'closed' ? 'closed' : 'scheduled_only'}});
    }
    const ordered = prepared.sort((a,b) => a.starts-b.starts);
    for (let i=0; i<ordered.length; i+=6) await Promise.all(ordered.slice(i,i+6).map(async x => {
      if (!x.id) return;
      try {
        const q = new URLSearchParams({session:x.id});
        const res = await request(form+'?'+q, {cache:'no-store', signal:AbortSignal.timeout(6500)});
        if (!res.ok) return;
        const m = await res.json();
        if (m.ok !== true || m.nativeReady === false || m.selection?.session !== x.id ||
            m.profile?.schemaVersion !== 'native-checkout.form.v1' ||
            !(Number.isInteger(m.profile.baseCents) && m.profile.baseCents > 0) ||
            Date.parse(m.session?.startsAt) !== x.starts ||
            !(Number.isInteger(m.session?.remainingSeats) && m.session.remainingSeats > 0)) return;
        Object.assign(x.row, {registrationMode:'online_checkout', remainingSeats:m.session.remainingSeats,
          bookingUrl:base+'/register/checkout/?'+q});
      } catch (_) { /* A failed payment readback never hides a public scheduled class. */ }
    }));
    return {schemaVersion:'landerware.public-scheduled-checkout.v1',
      generatedAt:new Date(now).toISOString(),validUntil:new Date(generated+45*60*1000).toISOString(),
      timeZone:'America/New_York',coverage:'complete',
      ...(choice?{choiceGenerationId:choice.generationId,choiceProtection:{generationId:choice.generationId,complete:true,blockIds:choice.blocked}}:{}),
      classes:ordered.map(x=>x.row)};
  }

  function localMinute(now) {
    const bits = Object.fromEntries(tz.formatToParts(new Date(now)).map(p => [p.type,p.value]));
    return bits.year+'-'+bits.month+'-'+bits.day+'T'+bits.hour+':'+bits.minute;
  }
  function scheduledRowsAt(manifest, now = Date.now()) {
    if (!(manifest.validUntil > now)) return [];
    const local = localMinute(now);
    return manifest.rows.filter(row => whenKey(row) > local);
  }
  async function readManifest(request, now = Date.now()) {
    const response = await request('/data/public-scheduled-checkout.json?current=' + Math.floor(now / 30000),
      {cache:'no-store',signal:AbortSignal.timeout(6500)});
    if (!response.ok) throw Error('Class inventory unavailable');
    const m = await response.json();
    const generated = Date.parse(m.generatedAt), expires = Date.parse(m.validUntil);
    if (m.schemaVersion !== 'landerware.public-scheduled-checkout.v1' || !Array.isArray(m.classes) ||
        !Number.isFinite(generated) || !Number.isFinite(expires) || generated > now ||
        now >= expires || expires - generated > 45 * 60 * 1000) throw Error('Class inventory expired');
    const local = localMinute(now);
    // A generation must explicitly cover non-display resource vetoes before choices can be admitted.
    const protection=m.choiceProtection;
    const protectionValid=m.coverage==='complete' && choiceToken(m.choiceGenerationId) &&
      protection?.generationId===m.choiceGenerationId && protection.complete===true &&
      Array.isArray(protection.blockIds) && protection.blockIds.every(choiceToken) &&
      new Set(protection.blockIds).size===protection.blockIds.length;
    const seen = new Set(), rows = [], protectedChoiceBlocks = new Set(protectionValid?protection.blockIds:[]);
    for (const c of m.classes) {
      const href = typeof c?.bookingUrl === 'string' && c.bookingUrl.startsWith('https://www.910cpr.com/')
        ? c.bookingUrl.slice('https://www.910cpr.com'.length) : '';
      const name = safePublicName(c?.name), location = safePublicName(c?.location);
      const bookable = checkoutPath.test(href) && Number.isInteger(c.remainingSeats) && c.remainingSeats > 0 &&
        (!c.registrationMode || c.registrationMode === 'online_checkout');
      const event = c && communityOption(c,href);
      const scheduledOnly = c?.bookingUrl === null && ['scheduled_only','closed'].includes(c?.registrationMode);
      const key = bookable || event ? href : [name,location,c?.date,c?.startTime,c?.durationMinutes].join('|');
      if ((!bookable && !scheduledOnly && !event) || !name || !location ||
          !/^\d{4}-\d{2}-\d{2}$/.test(c.date) ||
          !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(c.startTime) || c.date+'T'+c.startTime <= local) continue;
      // Display deduplication must not discard a distinct protective choice membership.
      if (choiceToken(c.choiceBlockId) && choiceToken(c.choiceAlternativeId) &&
          !(scheduledOnly && c.registrationMode==='scheduled_only' && c.demandState==='empty' && !c.scheduleRole)) {
        protectedChoiceBlocks.add(c.choiceBlockId);
      }
      if (seen.has(key)) continue;
      seen.add(key);
      rows.push({course:{courseName:name,location}, context:{date:c.date,startTime:c.startTime},
        registrationMode:c.registrationMode,
        ...(choiceToken(c.choiceBlockId) && choiceToken(c.choiceAlternativeId) ?
          {choiceBlockId:c.choiceBlockId,choiceAlternativeId:c.choiceAlternativeId} : {}),
        demandState:['occupied','empty'].includes(c.demandState)?c.demandState:'unknown',
        scheduleRole:c.scheduleRole==='anchor' && c.demandState==='occupied' ? 'anchor' :
          c.scheduleRole==='barnacle' ? 'barnacle' : null,
        option:bookable?{href,remainingSeats:c.remainingSeats}
          :event?{href:event.path,label:event.label,remainingSeats:null}:null});
    }
    return {rows, protectedChoiceBlocks:[...protectedChoiceBlocks], partial:m.coverage !== 'complete', generatedAt:generated, validUntil:expires,
      choiceGenerationId:protectionValid ? m.choiceGenerationId : null};
  }

  const PAGE_SIZE = 48;
  const modes = new Set(['anchors','barnacles','all']);
  const choiceToken = value => typeof value === 'string' && /^[A-Za-z0-9:_-]{1,160}$/.test(value);
  const publicRole = course => course.scheduleRole || course.schedule_role || '';
  function replaceableShell(row) {
    return row.demandState==='empty' && !row.scheduleRole && row.registrationMode==='scheduled_only' && !row.option;
  }
  // Preserve validated existing registration destinations without claiming they
  // establish operational demand. Pool paths are independently validated by readManifest.
  function existingRegistrationKind(row) {
    const href=row.option?.href;
    if (checkoutPath.test(href || '') && Number.isInteger(row.option.remainingSeats) &&
        row.option.remainingSeats>0 && (!row.registrationMode || row.registrationMode==='online_checkout')) return 'registration';
    if ((href==='/pool#register' && row.registrationMode==='free_registration') ||
        (href==='/poolbls#register' && row.registrationMode==='event_registration')) return 'event';
    return null;
  }
  function scheduledRowKind(row) {
    return row.scheduleRole==='anchor' ? 'anchor' : existingRegistrationKind(row) || 'scheduled';
  }
  const isScheduledKind=kind=>['anchor','scheduled','registration','event'].includes(kind);
  function modeRows(scheduled, offers, mode, choiceGenerationId = null, protectedChoiceBlocks = []) {
    if (mode==='anchors') return scheduled.filter(row=>row.scheduleRole==='anchor' || existingRegistrationKind(row));
    // Only a positively empty nonbookable shell may yield to an eligible offer.
    // Keep unknown demand, occupied rows, closed rows and approved routes intact.
    const protectedKeys=new Set(scheduled.filter(row=>!replaceableShell(row)).map(visibleKey));
    const admitted=offers.filter(row=>{
      if (!(mode==='all'||row.kind==='barnacle') || protectedKeys.has(visibleKey(row))) return false;
      if (!row.requestOnlyChoice) return true;
      // A newer manifest must never be combined with an older choice packet.
      // Unknown, held, closed or occupied siblings cannot yield to a choice.
      return choiceToken(choiceGenerationId) && row.choiceGenerationId===choiceGenerationId &&
        !protectedChoiceBlocks.includes(row.course.choiceBlockId) &&
        !scheduled.some(s=>s.choiceBlockId===row.course.choiceBlockId && !replaceableShell(s));
    });
    const replacementKeys=new Set(admitted.map(visibleKey));
    const replacedChoices=new Set(admitted.filter(r=>r.requestOnlyChoice).map(r=>r.course.choiceBlockId+'|'+r.course.choiceAlternativeId));
    return scheduled.filter(row=>!replaceableShell(row)||
      (!replacementKeys.has(visibleKey(row)) && !replacedChoices.has(row.choiceBlockId+'|'+row.choiceAlternativeId))).concat(admitted);
  }
  // The same venue has two public display spellings in the canonical and selector feeds.
  function venueKey(location) {
    const s = location.replace(/^::\s*/, '').toLowerCase();
    return /^(?:910cpr office\s*-\s*shipyard blvd|wilmington;\s*shipyard blvd)$/.test(s) ? 'shipyard' : s;
  }
  const displayVenue=location=>venueKey(location)==='shipyard'?'910CPR Office - Shipyard Blvd':location;
  function visibleKey({course,context}) {
    return [context.date,context.startTime,course.courseName.toLowerCase(),venueKey(course.location)].join('|');
  }
  function previewCheckout(course, pagePath) {
    return (course.authority === 'native-full-course.v2' && course.publicSelectable === true) ||
      (pagePath === '/bls.html' && String(course.courseId) === '210549');
  }
  async function loadOffers(resolver, anchors = [], now = Date.now(), feeds = sources) {
    const entries=Object.entries(feeds);
    const batches = await Promise.allSettled(entries.map(async ([family,pagePath]) => {
      const payload = await resolver.fetchCurrentPublication(
        '/data/block-selector-availability/' + family + '.json', {latest:true});
      const proof = resolver.scheduleViewProof(payload,pagePath);
      if (!proof || !(proof.validUntil > now)) throw Error('Offer publication expired');
      const dates = Array.isArray(payload.dates) ? payload.dates : [];
      const rows = [];
      const clock=resolver.businessNow('America/New_York',new Date(now));
      for (const day of dates) for (const slot of day.startTimes || []) for (const course of slot.courses || []) {
        const requestOnlyChoice=course.offerType==='request_only_choice';
        if ((!requestOnlyChoice && course.offerType !== 'dynamic_appointment') || !safePublicName(course.courseName) ||
            !safePublicName(course.location)) continue;
        const context = {pagePath,scheduleView:proof,date:day.date,startTime:slot.startTime};
        if (!resolver.scheduleViewEligible(course,day.date,slot.startTime,{...context,instant:now,scheduleViewClock:clock})) continue;
        const action=resolver.registrationAction(course,{...context,instant:now,scheduleViewClock:clock},{});
        const validUntil = Math.min(proof.validUntil,course.validUntil ? Date.parse(course.validUntil) : Infinity);
        if (!(validUntil > now)) continue;
        if (requestOnlyChoice && (action.mode!=='schedule-email-request' || !choiceToken(proof.choiceGenerationId))) continue;
        rows.push({course,context,validUntil,kind:!requestOnlyChoice && publicRole(course)==='barnacle'?'barnacle':'offer',
          canCheck:!requestOnlyChoice && previewCheckout(course,pagePath),requestOnly:action.mode==='schedule-email-request',
          ...(requestOnlyChoice?{requestOnlyChoice:true,choiceGenerationId:proof.choiceGenerationId}:{})});
      }
      return rows;
    }));
    const excluded = new Set(anchors.map(visibleKey)), seen = new Map();
    for (const batch of batches) if (batch.status === 'fulfilled') for (const row of batch.value) {
      const key = visibleKey(row), previous = seen.get(key);
      // Aliased family pages can publish the same time. Preserve its barnacle
      // classification and prefer the native-backed variant when equal.
      if (!excluded.has(key) && (!previous ||
          (previous.kind !== 'barnacle' && row.kind === 'barnacle') ||
          (previous.kind === row.kind && !previous.canCheck && row.canCheck))) seen.set(key,row);
    }
    const unavailable=entries.filter((_,i)=>batches[i].status==='rejected').map(([key])=>sourceLabels[key]).filter(Boolean);
    return {offers:[...seen.values()],partial:batches.some(x=>x.status==='rejected'),unavailable};
  }
  function safeOfferCheckout(option) {
    if (checkoutPath.test(option?.href || '')) return true;
    if (!option?.href?.startsWith('/register/checkout/?')) return false;
    try {
      const u = new URL(option.href,base);
      const keys = ['course','date','startTime','location','instructor','skillsContext'];
      return u.origin === base && u.pathname === '/register/checkout/' && !u.hash &&
        /^\d+$/.test(u.searchParams.get('course') || '') &&
        [...u.searchParams.keys()].every(key=>keys.includes(key) && u.searchParams.getAll(key).length===1);
    } catch (_) {return false}
  }
  function selectView(rows, state) {
    const keys = ['course','date','location'];
    const available = Object.fromEntries(keys.map(k=>[k,new Set()]));
    const matched = [];
    for(const row of rows) {
      const v={course:row.course.courseName,date:row.context.date,location:displayVenue(row.course.location)};
      const misses=keys.filter(k=>state[k] && state[k]!==v[k]);
      if (!misses.length) {
        matched.push(row);
        for (const k of keys) available[k].add(v[k]);
      } else if (misses.length===1) available[misses[0]].add(v[misses[0]]);
    }
    return {matched,available};
  }
  async function mount(doc, filter, request = fetch, resolver = globalThis.ResolvedSelectorAvailability) {
    const host = doc.querySelector('.class-finder-results');
    const summary = doc.getElementById('class-filter-count');
    const empty = doc.getElementById('class-filter-empty');
    const status = doc.getElementById('class-index-feed-status');
    const reset = doc.getElementById('class-filter-reset');
    const more = doc.getElementById('class-index-more');
    const previous = doc.getElementById('class-index-previous');
    const radios = Array.from(doc.querySelectorAll('input[name="class-index-view"]'));
    const controls = Object.fromEntries(['course','date','location'].map(k => [k, doc.getElementById('class-filter-' + k)]));
    if (!host || !summary || !empty || !status || !reset || Object.values(controls).some(c => !c)) return;
    const win = doc.defaultView || globalThis;
    const el = (tag, text, css) => {
      const n = doc.createElement(tag);
      if (text) n.textContent = text;
      if (css) n.className = css;
      return n;
    };
    let mode='anchors', offers=[], unavailable=[], offerPartial=false, offerLoaded=false, loading=null, pageStart=0, nextExpiry=0;
    let scheduled = await readManifest(request).catch(() => ({rows:[], partial:true, generatedAt:0, validUntil:0}));
    for (const row of scheduled.rows) row.kind=scheduledRowKind(row);
    let rows=scheduledRowsAt(scheduled), partial=scheduled.partial, scheduledLoading=null;
    const state=Object.fromEntries(Object.keys(controls).map(k=>[k,'']));
    const queried=new URL(win.location.href).searchParams.get('date');
    if (filter.validCalendarDate(queried)) state.date=queried;
    function syncDate() {
      const url=new URL(win.location.href);
      if(state.date) url.searchParams.set('date', state.date); else url.searchParams.delete('date');
      if(url.href!==win.location.href) win.history.replaceState({},'',url.pathname+url.search+url.hash);
    }
    function card(row) {
      const {course, context, option, registrationMode, kind} = row;
      const location = displayVenue(course.location).replace(/^::\s*/, '');
      const name = course.courseName;
      const day = dateLabel(context.date);
      const article = el('article', '', 'class-finder-card js-class-result');
      Object.assign(article.dataset, {course:name, date:context.date, location, kind});
      const body = el('div');
      const scheduledKind=isScheduledKind(kind);
      const label=scheduledKind ? (kind==='event'?'Special event · Registration available':kind==='registration'?'Registration available':row.scheduleRole==='anchor'?'Scheduled Anchor':row.scheduleRole==='barnacle'?'Scheduled class · Barnacle':'Scheduled class') : kind==='barnacle' ? 'Available time · Barnacle' : 'Available time · Open offer';
      body.append(el('p',label,'class-index-kind'),el('h2', name),
        el('p', day + ' · ' + (course.displayStartTime || context.startTime) + ' Eastern', 'class-finder-meta'),
        el('p', location + (Number.isInteger(option?.remainingSeats) ? ' · ' + option.remainingSeats + (option.remainingSeats === 1 ? ' seat available' : ' seats available') : ''), 'class-finder-meta'));
      const actions = el('div', '', 'class-finder-actions');
      const register = opt => {
        const link = el('a', opt.label || 'Register', 'class-finder-primary');
        link.href = opt.href;
        link.setAttribute('aria-label', (opt.label || 'Register') + ' — ' + name + ' on ' + day);
        return link;
      };
      if (option) actions.append(register(option));
      else if (scheduledKind) actions.append(el('span', registrationMode==='closed'?'Registration closed':'Online booking not available','class-finder-meta'));
      else {
        const calendar=el('a','View course calendar','class-finder-secondary');
        calendar.href=context.pagePath+'?'+new URLSearchParams({course:String(course.courseId)});
        const notice=el('p',row.canCheck?'Not a scheduled class':row.requestOnly?'Request only · not a reservation':'Possible time · not a reservation','class-finder-meta');
        notice.setAttribute('role','status');
        if(row.canCheck) {
          const check=el('button','Check availability','class-finder-secondary');
          check.type='button';
          check.addEventListener('click',async()=>{
            check.disabled=true;
            notice.textContent='Checking live availability…';
            const exact=Date.now()<row.validUntil ? await resolver.liveCheckoutOption(course,context).catch(()=>null) : null;
            if(exact && Date.now()<row.validUntil && safeOfferCheckout(exact) && exact.remainingSeats>0) {
              const link=register(exact);
              check.replaceWith(link);
              notice.textContent='Online checkout available';
              link.focus();
            } else {
              check.disabled=false;
              notice.textContent='Online booking is not available for this time.';
            }
          });
          actions.append(check);
        }
        actions.append(calendar,notice);
      }
      body.querySelector('h2').tabIndex=-1;
      article.append(body, actions);
      return article;
    }
    function render() {
      const expanded=mode!=='anchors';
      const now=Date.now();
      const clock=resolver?.businessNow?.('America/New_York',new Date(now));
      rows=scheduledRowsAt(scheduled,now);
      if (!(scheduled.validUntil>now)) partial=true;
      const source=modeRows(rows,offers.filter(row=>row.validUntil>now && (!clock ||
        (row.context.date>clock.dateKey || row.context.date===clock.dateKey && resolver.startMinutes(row.context.startTime)>clock.minutes))),mode,
        scheduled.validUntil>now && !partial ? scheduled.choiceGenerationId : null, scheduled.protectedChoiceBlocks || []);
      const universe=selectView(source,{}).available;
      for(const k of Object.keys(controls)) if(state[k]&&!universe[k].has(state[k])) {
        // Preserve a deep-linked date until expanded inventory can be checked.
        if(k!=='date' || state[k]!==queried || expanded && offerLoaded) state[k]='';
      }
      const {matched,available}=selectView(source,state);
      for(const k of Object.keys(controls)) {
        const options=new Set([...available[k],...(state[k]?[state[k]]:[])]);
        const names={course:'All courses',date:'All dates',location:'All locations'};
        controls[k].replaceChildren(...['',...Array.from(options).sort()].map(value=>{
          const opt=el('option',value ? k==='date'?dateLabel(value):value : names[k]);opt.value=value;return opt;
        }));
        controls[k].value=state[k];
      }
      const ordered=matched.slice().sort((a,b)=>whenKey(a).localeCompare(whenKey(b)) ||
        Number(b.kind==='anchor')-Number(a.kind==='anchor') || a.course.courseName.localeCompare(b.course.courseName));
      pageStart=Math.min(pageStart,Math.max(0,Math.floor((ordered.length-1)/PAGE_SIZE)*PAGE_SIZE));
      host.replaceChildren(...ordered.slice(pageStart,pageStart+PAGE_SIZE).map(card));
      const scheduledCount=matched.filter(r=>isScheduledKind(r.kind)).length;
      const extra=matched.length-scheduledCount;
      summary.textContent=expanded ? `${scheduledCount} scheduled · ${extra} available ${extra===1?'time':'times'}` :
        `${scheduledCount} class${scheduledCount===1?'':'es'} found`;
      empty.hidden=matched.length!==0 || (expanded && !!loading);
      status.hidden=rows.length>0 && !partial && !(expanded && (loading || offerPartial));
      status.firstElementChild.textContent=expanded && loading ? 'Checking available times…' :
        expanded && offerPartial ? (unavailable.length ? 'Available times could not be checked for '+unavailable.join(', ')+'. See the course calendars.' : 'Some available times could not be verified. Check the course calendars for other times.') :
        !rows.length ? 'No public scheduled classes could be verified right now. Check the course calendars for other times.' :
        'Some class schedules could not be checked. You can also check availability by course.';
      if(previous) previous.hidden=pageStart===0;
      if(more) {
        more.hidden=matched.length<=pageStart+PAGE_SIZE;
        more.textContent=`Next ${Math.min(PAGE_SIZE, Math.max(0,matched.length-pageStart-PAGE_SIZE))}`;
      }
    }
    function refreshOffers() {
      if(mode==='anchors'||loading) return;
      if (!resolver?.scheduleViewEligible) {offerPartial=true;offerLoaded=true;render();return}
      if (offerLoaded && nextExpiry>Date.now()) return;
      // Keep the complete verified offer set; render deduplicates against the
      // current scheduled generation, not the one at the start of this fetch.
      loading=loadOffers(resolver,[]).then(result=>{
        offers=result.offers;unavailable=result.unavailable;offerPartial=result.partial;offerLoaded=true;
        nextExpiry=offers.reduce((soon,row)=>Math.min(soon,row.validUntil), Date.now()+60000);
      }).catch(()=>{offers=[];unavailable=[];offerPartial=true;offerLoaded=true;nextExpiry=Date.now()+60000})
        .finally(()=>{loading=null;render()});
      render();
    }
    function refreshScheduled() {
      if (scheduledLoading) return;
      scheduledLoading=readManifest(request).then(incoming=>{
        if (incoming.generatedAt < scheduled.generatedAt || incoming.validUntil <= Date.now()) return;
        if (incoming.generatedAt === scheduled.generatedAt && !partial) return;
        for (const row of incoming.rows) row.kind=scheduledRowKind(row);
        scheduled=incoming;
        partial=incoming.partial;
        nextExpiry=0;
        render();
        refreshOffers();
      }).catch(()=>{
        // A failed read must not prolong the previous packet's authority.
        if (!partial) {partial=true;render();}
      }).finally(()=>{scheduledLoading=null;});
    }
    for(const [key,control] of Object.entries(controls)) {
      control.disabled=false;
      control.addEventListener('change',()=>{state[key]=control.value;pageStart=0;render();syncDate()});
    }
    for(const radio of radios) radio.addEventListener('change',()=>{
      if (!radio.checked || !modes.has(radio.value)) return;
      mode=radio.value;pageStart=0;render();refreshOffers();
    });
    reset.disabled=false;
    reset.addEventListener('click',()=>{
      for(const k of Object.keys(state))state[k]='';
      mode='anchors';pageStart=0;
      for(const radio of radios)radio.checked=radio.value===mode;
      render();syncDate();
    });
    const movePage=offset=>{pageStart=Math.max(0,pageStart+offset);render();host.scrollIntoView?.({block:'start'});host.querySelector('h2')?.focus();};
    more?.addEventListener('click',()=>movePage(PAGE_SIZE));
    previous?.addEventListener('click',()=>movePage(-PAGE_SIZE));
    function tick() {
      const now=Date.now();
      const current=scheduledRowsAt(scheduled,now);
      const clock=resolver?.businessNow?.('America/New_York',new Date(now));
      const freshOffers=offers.filter(row=>row.validUntil>now && (!clock ||
        (row.context.date>clock.dateKey || row.context.date===clock.dateKey && resolver.startMinutes(row.context.startTime)>clock.minutes)));
      const offersExpired=freshOffers.length!==offers.length;
      if (offersExpired) offers=freshOffers;
      if (current.length!==rows.length || (!partial && scheduled.validUntil<=now) || offersExpired) {
        nextExpiry=0;
        render();
      }
      refreshScheduled();
      if(mode!=='anchors' && now>=nextExpiry) refreshOffers();
    }
    win.setInterval?.(tick,15000);
    doc.addEventListener?.('visibilitychange',()=>{if(!doc.hidden)tick();});
    render();
  }
  return {load, publicManifest, canonicalManifest, readManifest, scheduledRowsAt, loadOffers, modeRows, selectView, mount};
});
