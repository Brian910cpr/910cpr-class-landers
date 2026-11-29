(() => {
  'use strict';
  // Public Supabase anon key, not an owner credential. The Edge Function verifies its JWT.
  const PUBLIC_ANON_KEY = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6IndrdHdnY253ZHZiZWJjb2JneWV5Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODQ1Njg0NDcsImV4cCI6MjEwMDE0NDQ0N30.UdjRtCNY9PbAC569s9KG0FRKSbZqykgi0XDMgPsY05I';
  const form = document.querySelector('[data-group-request]');
  if (!form) return;

  const industries = new Map([
    ['workplaces', 'Workplaces'], ['manufacturing', 'Manufacturing'], ['warehouses', 'Warehouses & distribution'],
    ['construction', 'Construction & trades'], ['logging', 'Logging & forestry'], ['utilities', 'Electric utilities'],
    ['confined-space-teams', 'Confined-space rescue teams'], ['shipyards', 'Shipyards & vessel repair'],
    ['marine-terminals', 'Ports & marine terminals'], ['merchant-mariners', 'Merchant mariners'],
    ['childcare', 'Childcare & preschool'], ['schools', 'K–12 schools'], ['dental-offices', 'Dental practices'],
    ['medical-offices', 'Medical offices'], ['hospitals', 'Hospitals & health systems'], ['home-care', 'Home care & senior living'],
    ['restaurants', 'Restaurants & food service'], ['hospitality', 'Hotels & hospitality'], ['aquatics', 'Aquatics & recreation'],
    ['churches', 'Churches & nonprofits'], ['fitness', 'Fitness & sports'], ['retail', 'Retail & public-facing teams'],
    ['security', 'Security & property management'],
  ]);
  const candidates = new URLSearchParams(window.location.search).getAll('industry');
  const industry = candidates.length === 1 ? industries.get(candidates[0]) : undefined;
  const button = form.querySelector('[type="submit"]');
  const preview = /\.pages\.dev$/i.test(window.location.hostname || '');
  const status = document.getElementById('group-request-status');
  const program = form.elements.namedItem('program');
  const comments = form.elements.namedItem('comments');
  const headcount = form.elements.namedItem('headcount');
  const blsOptions = form.querySelector('[data-bls-group-options]');
  const blsFormat = form.querySelector('[data-bls-group-format]');
  const blsEstimate = form.querySelector('[data-bls-group-estimate]');
  const blsGroup = Object.freeze({
    name: 'BLS Group', durationMinutes: 300, instructorCents: 35000, cardsAndSuppliesUnitCents: 2000,
    // ShopCPR list prices, verified 2026-11-29. Estimate only; not checkout rates.
    materials: Object.freeze({
      book: Object.freeze({sku: '25-1102', name: 'BLS Provider print manual', cents: 2020}),
      heartcode: Object.freeze({sku: '25-3553', name: 'HeartCode BLS Online access code', cents: 3800}),
    }),
  });
  const money = cents => new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'}).format(cents / 100);
  function selectedMaterial(key) {
    return Object.hasOwn(blsGroup.materials, key) ? blsGroup.materials[key] : null;
  }
  function updateBlsGroup() {
    if (!blsOptions || !blsFormat || !blsEstimate || !headcount || frozenBody) return;
    const active = program.value === blsGroup.name;
    blsOptions.hidden = !active;
    blsFormat.disabled = !active;
    blsFormat.required = active;
    if (!active) { blsEstimate.textContent = ''; return; }
    const selected = selectedMaterial(blsFormat.value);
    const count = Number(headcount.value);
    blsEstimate.textContent = selected && Number.isSafeInteger(count) && count > 0 && count <= 10000
      ? `Estimated subtotal: ${money(blsGroup.instructorCents + count * (blsGroup.cardsAndSuppliesUnitCents + selected.cents))}. ${money(blsGroup.instructorCents)} instructor fee + ${count} × ${money(blsGroup.cardsAndSuppliesUnitCents)} for cards and supplies + ${count} × ${money(selected.cents)} for ${selected.name}. Materials use AHA list prices; final quote and availability to be confirmed.`
      : 'Choose materials and enter the participant count to see an estimate.';
  }
  const trainingSetting = form.querySelector('[data-group-setting]');
  const allowedSettings = new Set(['Your facility', '910CPR training bus']);
  const preferredDate = form.querySelector('[data-group-preferred-date]');
  const picker = form.querySelector('[data-group-window-picker]');
  const windowChoice = form.querySelector('[data-group-window]');
  const windowStatus = form.querySelector('[data-group-window-status]');
  const industryContext = form.querySelector('[data-group-industry-context]');
  const neutralProgram = 'Not sure / help us choose';
  const originLine = industry ? `Industry page: ${industry}` : '';
  const keys = new URLSearchParams(window.location.search).getAll('group');
  const sourcePrograms = new Map([
    ['bls', 'BLS Group'], ['heartsaver', 'First Aid / CPR / AED'],
    ['acls', 'ACLS'], ['pals', 'PALS'],
  ]);
  const linkedPrograms = new Map([
    ['arc-bls', 'American Red Cross BLS'], ['arc-cpr', 'American Red Cross CPR / AED'],
    ['hsi-bls', 'HSI BLS'], ['hsi-cpr', 'HSI CPR / AED'],
  ]);
  for (const [key, name] of linkedPrograms) {
    sourcePrograms.set(key, name);
    if (program.tagName === 'SELECT') program.add(new Option(name, name));
  }
  const sourceProgram = keys.length === 1 ? sourcePrograms.get(keys[0]) : undefined;
  if (industry) {
    // The generic tab script initializes asynchronously; do not let it override neutral intake.
    document.querySelector('#slug-tabs-group-training')?.removeAttribute('data-sync-program');
    program.value = '';
    if (program.tagName !== 'SELECT') program.placeholder = neutralProgram;
    comments.maxLength = 2500 - originLine.length - 2;
    if (industryContext) {
      industryContext.hidden = false;
      industryContext.textContent = `Request for ${industry}. Choose a course family or select Help us choose.`;
    }
  }

  if (sourceProgram) {
    document.querySelector('#slug-tabs-group-training')?.removeAttribute('data-sync-program');
    program.value = sourceProgram;
  }
  const quoteButtonLabel = () => ['ACLS', 'PALS'].includes(program.value)
    ? 'Request a written quote' : 'Request my quote';
  function updateQuoteButton() {
    if (!sending && !received && !frozenBody) button.textContent = quoteButtonLabel();
  }

  const started = Date.now();
  const requestId = crypto.randomUUID();
  let sending = false, received = false, frozenBody = '';
  let windows = [], validUntil = 0;
  const duration = 5 * 60 * 60 * 1000;
  const maxLease = 5 * 60 * 1000;
  const zone = 'America/New_York';
  const dateFormat = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'});
  const dateLabel = new Intl.DateTimeFormat('en-US', {timeZone: zone, weekday: 'short', month: 'short', day: 'numeric', year: 'numeric'});
  const timeLabel = new Intl.DateTimeFormat('en-US', {timeZone: zone, hour: 'numeric', minute: '2-digit'});
  const hasPicker = Boolean(preferredDate && picker && windowChoice);

  function dateKey(instant) {
    const parts = Object.fromEntries(dateFormat.formatToParts(instant).map(({type, value}) => [type, value]));
    return `${parts.year}-${parts.month}-${parts.day}`;
  }

  function utcMinute(value) {
    if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:00Z$/.test(value)) return NaN;
    const time = Date.parse(value);
    return Number.isFinite(time) && new Date(time).toISOString() === value.replace(/Z$/, '.000Z') ? time : NaN;
  }

  function hasKeys(object, keys) {
    return object && typeof object === 'object' && !Array.isArray(object)
      && Object.keys(object).length === keys.length && keys.every(key => Object.hasOwn(object, key));
  }

  function parseSnapshot(payload, now) {
    if (!hasKeys(payload, ['schemaVersion', 'timeZone', 'publishedAt', 'validUntil', 'windows'])
        || payload.schemaVersion !== 'group-request-windows.v1' || payload.timeZone !== zone
        || !Array.isArray(payload.windows) || payload.windows.length > 96) return null;
    const published = utcMinute(payload.publishedAt);
    const expiry = utcMinute(payload.validUntil);
    if (![published, expiry].every(Number.isFinite) || published > now || expiry <= now || expiry - published > maxLease) return null;
    const positive = new Map();
    for (const row of payload.windows) {
      if (!hasKeys(row, ['start', 'end'])) return null;
      const start = utcMinute(row.start), end = utcMinute(row.end);
      if (!Number.isFinite(start) || end - start !== duration || start <= published) return null;
      if (start <= now) continue;
      const day = dateKey(start);
      const endDay = dateKey(end);
      const sameDayLabel = `${dateLabel.format(start)}, ${timeLabel.format(start)}–${timeLabel.format(end)} ET`;
      const nextDayLabel = `${dateLabel.format(start)}, ${timeLabel.format(start)} to ${dateLabel.format(end)}, ${timeLabel.format(end)} ET`;
      positive.set(row.start, {start, day, key: row.start, label: day === endDay ? sameDayLabel : nextDayLabel});
    }
    return {expiry, rows: [...positive.values()].sort((a, b) => a.start - b.start)};
  }

  function matchingWindows() {
    const now = Date.now();
    return now < validUntil && preferredDate?.value
      ? windows.filter(row => row.day === preferredDate.value && row.start > now) : [];
  }

  function renderWindows(announceExpiry = false) {
    if (!hasPicker || frozenBody) return;
    const previous = windowChoice.value;
    const matching = matchingWindows();
    windowChoice.replaceChildren(new Option('No suggested window selected', ''));
    for (const row of matching) windowChoice.add(new Option(row.label, row.key));
    if (matching.some(row => row.key === previous)) windowChoice.value = previous;
    picker.hidden = matching.length === 0;
    if (windowStatus) windowStatus.textContent = announceExpiry && previous && windowChoice.value !== previous
      ? 'That time is no longer suggested. You can still request the date and share your timing preferences.' : '';
  }

  async function loadWindows() {
    try {
      const response = await fetch('/data/group-request-windows.json', {
        method: 'GET', mode: 'same-origin', credentials: 'omit', redirect: 'error',
        cache: 'no-store', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(5000),
      });
      if (!response.ok || !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') || '')) return;
      const snapshot = parseSnapshot(await response.json(), Date.now());
      if (!snapshot || frozenBody) return;
      windows = snapshot.rows;
      validUntil = snapshot.expiry;
      renderWindows();
      window.setTimeout(() => renderWindows(true), Math.max(0, validUntil - Date.now()));
    } catch (_) {
      // Missing, blocked, invalid or stale publication is normal: the regular intake stays usable.
    }
  }

  if (hasPicker) {
    preferredDate.addEventListener('change', () => renderWindows());
    window.addEventListener('pageshow', () => { renderWindows(true); updateBlsGroup(); });
    void loadWindows();
  }

  updateQuoteButton();
  program.addEventListener('change', () => { updateQuoteButton(); updateBlsGroup(); });
  document.querySelector('#slug-tabs-group-training')?.addEventListener?.('click', () => queueMicrotask(updateBlsGroup));
  headcount?.addEventListener('input', updateBlsGroup);
  blsFormat?.addEventListener('change', updateBlsGroup);
  updateBlsGroup();
  button.disabled = false;
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (sending || received || (!frozenBody && !form.reportValidity())) return;
    if (!frozenBody) {
      const elapsed = Date.now() - started;
      if (elapsed < 1500) {
        status.textContent = 'Please wait a moment and then send your request.';
        return;
      }
      const fields = Object.fromEntries(new FormData(form));
      fields.program = (fields.program || '').trim() || neutralProgram;
      const setting = trainingSetting?.value;
      const trainingLine = allowedSettings.has(setting) ? `Training setting: ${setting}` : '';
      const material = fields.program === blsGroup.name && blsFormat ? selectedMaterial(blsFormat.value) : null;
      if (fields.program === blsGroup.name && !material) {
        status.textContent = 'Choose a BLS Group format and materials before requesting your quote.';
        return;
      }
      const materialLine = material ? `BLS Group: ${blsGroup.durationMinutes}-minute calendar block; one ${material.name} per participant (AHA item ${material.sku}).` : '';
      fields.comments = [originLine, trainingLine, materialLine, (fields.comments || '').trim()].filter(Boolean).join('\n\n');
      const date = preferredDate?.value || '';
      const requestedKey = windowChoice?.value || '';
      const selected = matchingWindows().find(row => row.key === requestedKey);
      if (requestedKey && !selected) {
        renderWindows(true);
        status.textContent = 'That suggested window has expired. Review your date or timing preferences, then send your request.';
        return;
      }
      if (date) {
        const preference = selected ? `Suggested window requested: ${selected.label} (not reserved)`
          : `Preferred date: ${date} (Eastern)`;
        fields.preferred_times = [preference, (fields.preferred_times || '').trim()].filter(Boolean).join('\n');
        if (fields.preferred_times.length > 500) {
          status.textContent = 'Please shorten the other timing preferences so the date and notes can both be included.';
          return;
        }
      }
      if ((fields.comments || '').length > 2500) {
        status.textContent = 'Please shorten your comments and then send your request.';
        return;
      }
      if (preview) {
        status.textContent = 'Preview validated. No group request, booking, or payment was sent.';
        return;
      }
      frozenBody = JSON.stringify({...fields, requestId, formElapsedMs: elapsed});
      // A server may have saved the request even when confirmation failed. A retry must be identical.
      for (const field of form.elements) {
        if (field !== button && field.type !== 'hidden') {
          if (field.tagName === 'SELECT') field.disabled = true;
          else field.readOnly = true;
        }
      }
    }
    sending = true;
    button.disabled = true;
    button.textContent = 'Sending…';
    status.textContent = 'Saving your request…';
    try {
      const response = await fetch('https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/group-request', {
        method: 'POST', headers: {'content-type': 'application/json', apikey:PUBLIC_ANON_KEY, authorization:`Bearer ${PUBLIC_ANON_KEY}`},
        signal: AbortSignal.timeout(20000),
        body: frozenBody,
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.received || !result.reference) throw Error(result.error || 'Your request could not be confirmed.');
      received = true;
      status.textContent = `Request received. Reference ${result.reference}. Your class is not booked yet. 910CPR will contact you with a quote and confirm timing.`;
      button.textContent = 'Request received';
    } catch (error) {
      const message = error.name === 'TimeoutError' || error.name === 'AbortError' ? 'The connection timed out.' : error.message;
      status.textContent = `${message} Retry sends the originally submitted details. To change them or check on the request, call 910-395-5193.`;
      button.textContent = 'Retry request';
    } finally {
      sending = false;
      button.disabled = received;
    }
  });
})();
