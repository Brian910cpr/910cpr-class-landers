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
      if (!checkoutPath.test(href) || seen.has(href) || typeof c.name !== 'string' || !c.name.trim() ||
          typeof c.location !== 'string' || !c.location.trim() || !Number.isInteger(c.remainingSeats) ||
          c.remainingSeats < 1 || !/^\d{4}-\d{2}-\d{2}$/.test(c.date) ||
          !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(c.startTime) || c.date+'T'+c.startTime <= local) continue;
      seen.add(href);
      rows.push({course:{courseName:c.name,location:c.location},
        context:{date:c.date,startTime:c.startTime},option:{href,remainingSeats:c.remainingSeats}});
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
        : 'No scheduled classes with online checkout could be verified right now. Check the course calendar for other times.';
    }
    const labels = {course:new Map(), date:new Map(), location:new Map()};
    const cards = rows.map(({course, context, option}) => {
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
        el('p', location + ' · ' + option.remainingSeats + (option.remainingSeats === 1 ? ' seat available' : ' seats available'), 'class-finder-meta'));
      const actions = el('div', '', 'class-finder-actions');
      const link = el('a', 'Register', 'class-finder-primary');
      link.href = option.href;
      link.setAttribute('aria-label', 'Register for ' + name + ' on ' + day);
      actions.append(link);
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
    else summary.textContent = 'No bookable scheduled classes verified';
  }
  return {load, publicManifest, readManifest, mount};
});
