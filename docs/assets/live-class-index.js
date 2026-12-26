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
      'nseaswim-pool-family-2027-02-15':{path:'/pool',mode:'free_registration',label:'Reserve free spot'},
      'nseaswim-pool-bls-2027-02-15':{path:'/poolbls',mode:'event_registration',label:'Register for BLS · $25'},
    },
  };
  function communityOption(row, href) {
    if (row.date !== communityEvent.date || row.startTime !== communityEvent.startTime ||
        row.location !== communityEvent.location || row.durationMinutes !== communityEvent.durationMinutes) return null;
    return Object.values(communityEvent.paths).find(x => x.path === href && x.mode === row.registrationMode) || null;
  }
  function safePublicName(value) {
    return typeof value === 'string' && value.trim().length <= 180 && !/[\x00-\x1f<>]/.test(value) &&
      !value.includes('@') ? value.trim() : '';
  }

  // The authenticated canonical snapshot already limits input to operational
  // rows. Nothing outside these explicit public display fields escapes it.
  async function canonicalManifest(snapshot, request, now = Date.now()) {
    const generated = Date.parse(snapshot?.generated_at);
    if (snapshot?.schema_version !== '910cpr-canonical-scheduling-demand.v1' ||
        !Number.isFinite(generated) || generated > now || now - generated >= 45*60*1000 ||
        !Array.isArray(snapshot.sessions)) throw Error('Unavailable canonical schedule');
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
      const bits = Object.fromEntries(tz.formatToParts(new Date(starts)).map(x => [x.type,x.value]));
      const date = bits.year+'-'+bits.month+'-'+bits.day;
      const startTime = bits.hour+':'+bits.minute;
      const id = s.registration_backend === 'landerware' && s.registration_status === 'open' &&
        exactSession.test(s.external_class_id || '') ? s.external_class_id : null;
      const special = s.registration_status === 'open' ? communityEvent.paths[s.external_class_id] : null;
      const durationMinutes = (ends-starts)/60000;
      const event = special && communityOption({date,startTime,location,durationMinutes,registrationMode:special.mode},special.path);
      prepared.push({starts, id:event?null:id, row:{name,date,startTime,location,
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
      timeZone:'America/New_York',coverage:'complete', classes:ordered.map(x=>x.row)};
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
    const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {timeZone:'America/New_York',
      year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
      .formatToParts(new Date(now)).map(p => [p.type,p.value]));
    const local = parts.year+'-'+parts.month+'-'+parts.day+'T'+parts.hour+':'+parts.minute;
    const seen = new Set(), rows = [];
    for (const c of m.classes) {
      const href = typeof c?.bookingUrl === 'string' && c.bookingUrl.startsWith('https://www.910cpr.com/')
        ? c.bookingUrl.slice('https://www.910cpr.com'.length) : '';
      const name = safePublicName(c?.name), location = safePublicName(c?.location);
      const bookable = checkoutPath.test(href) && Number.isInteger(c.remainingSeats) && c.remainingSeats > 0 &&
        (!c.registrationMode || c.registrationMode === 'online_checkout');
      const event = c && communityOption(c,href);
      const scheduledOnly = c?.bookingUrl === null && ['scheduled_only','closed'].includes(c?.registrationMode);
      const key = bookable || event ? href : [name,location,c?.date,c?.startTime,c?.durationMinutes].join('|');
      if ((!bookable && !scheduledOnly && !event) || seen.has(key) || !name || !location ||
          !/^\d{4}-\d{2}-\d{2}$/.test(c.date) ||
          !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(c.startTime) || c.date+'T'+c.startTime <= local) continue;
      seen.add(key);
      rows.push({course:{courseName:name,location}, context:{date:c.date,startTime:c.startTime},
        registrationMode:c.registrationMode, option:bookable?{href,remainingSeats:c.remainingSeats}
          :event?{href,label:event.label,remainingSeats:null}:null});
    }
    return {rows, partial:m.coverage !== 'complete'};
  }

  async function mount(doc, filter, request = fetch) {
    const host = doc.querySelector('.class-finder-results');
    const summary = doc.getElementById('class-filter-count');
    const empty = doc.getElementById('class-filter-empty');
    const status = doc.getElementById('class-index-feed-status');
    const reset = doc.getElementById('class-filter-reset');
    const controls = Object.fromEntries(['course','date','location'].map(k => [k, doc.getElementById('class-filter-' + k)]));
    if (!host || !summary || !empty || !status || !reset || Object.values(controls).some(c => !c)) return;
    const el = (tag, text, css) => {
      const n = doc.createElement(tag);
      if (text) n.textContent = text;
      if (css) n.className = css;
      return n;
    };
    const {rows, partial} = await readManifest(request).catch(() => ({rows:[], partial:true}));
    if (!rows.length || partial) {
      status.hidden = false;
      status.firstElementChild.textContent = rows.length
        ? 'Some class schedules could not be checked. You can also check availability by course.'
        : 'No public scheduled classes could be verified right now. Check the course calendars for other times.';
    }
    const labels = {course:new Map(), date:new Map(), location:new Map()};
    const cards = rows.map(({course, context, option, registrationMode}) => {
      const location = course.location.replace(/^::\s*/, '');
      const name = course.courseName;
      const day = dateLabel(context.date);
      labels.course.set(name, name);
      labels.date.set(context.date, day);
      labels.location.set(location, location);
      const article = el('article', '', 'class-finder-card js-class-result');
      Object.assign(article.dataset, {course:name, date:context.date, location});
      const body = el('div');
      body.append(el('h2', name),
        el('p', day + ' · ' + (course.displayStartTime || context.startTime) + ' Eastern', 'class-finder-meta'),
        el('p', location + (Number.isInteger(option?.remainingSeats) ? ' · ' + option.remainingSeats + (option.remainingSeats === 1 ? ' seat available' : ' seats available') : ''), 'class-finder-meta'));
      const actions = el('div', '', 'class-finder-actions');
      if (option) {
        const link = el('a', option.label || 'Register', 'class-finder-primary');
        link.href = option.href;
        link.setAttribute('aria-label', (option.label || 'Register') + ' — ' + name + ' on ' + day);
        actions.append(link);
      } else {
        actions.append(el('span', registrationMode === 'closed' ? 'Registration closed' : 'Online booking not available', 'class-finder-meta'));
      }
      article.append(body, actions);
      return article;
    });
    host.replaceChildren(...cards);
    for (const [key, control] of Object.entries(controls)) {
      control.disabled = false;
      for (const [value, label] of labels[key]) {
        const option = el('option', label);
        option.value = value;
        control.append(option);
      }
    }
    reset.disabled = false;
    if (rows.length) filter.init({document:doc, controls, cards, count:summary, empty, reset});
    else summary.textContent = 'No public scheduled classes verified';
  }
  return {load, publicManifest, canonicalManifest, readManifest, mount};
});
