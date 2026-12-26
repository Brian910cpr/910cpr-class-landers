import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const root = path.resolve(import.meta.dirname, "..");
const shared = require(path.join(root, "docs", "assets", "resolved-selector-availability.js"));
const timing = require(path.join(root, "docs", "assets", "calendar-time-filters.js"));

test('publication request retries a transient failure without changing inventory', async () => {
  let calls = 0;
  const data = {schemaVersion: 'selector-resolved-availability.v1', dates: []};
  const result = await shared.fetchPublication('/feed', {request: async (_url, options) => {
    assert.equal(options.cache, 'no-store');
    if (++calls === 1) throw Error('temporary network failure');
    return {ok: true, json: async () => data};
  }});
  assert.equal(calls, 2);
  assert.equal(result, data);
});

test('publication timeout bounds both hanging fetches and hanging response bodies', async () => {
  for (const bodyHangs of [false, true]) {
    let calls = 0;
    const signals = [];
    await assert.rejects(shared.fetchPublication('/feed', {timeoutMs: 5, request: async (_url, options) => {
      calls++;
      signals.push(options.signal);
      if (bodyHangs) return {ok: true, json: () => new Promise(() => {})};
      return new Promise(() => {});
    }}), /timed out/);
    assert.equal(calls, 2);
    assert.ok(signals.every(signal => signal.aborted));
  }
});

test('malformed publication is rejected after a bounded retry', async () => {
  let calls = 0;
  await assert.rejects(shared.fetchPublication('/feed', {request: async () => {
    calls++;
    return {ok: true, json: async () => ({dates: []})};
  }}), /unexpected shape/);
  assert.equal(calls, 2);
});

function payload(key) {
  return JSON.parse(fs.readFileSync(
    path.join(root, "docs", "data", "block-selector-availability", `${key}.json`),
    "utf8",
  ));
}
test("expired published offers cannot remain selectable after a stalled refresh", () => {
  const now={dateKey:"2026-10-01",minutes:0,instant:Date.parse("2026-10-01T12:00:00Z")};
  const day={date:"2026-10-02"};
  const slot={startTime:"00:00",courses:[{validUntil:"2026-10-01T11:59:59Z"}]};
  assert.equal(shared.isPastStart(day,slot,now),true);
  slot.courses[0].validUntil="2026-10-01T12:20:00Z";
  assert.equal(shared.isPastStart(day,slot,now),false);
});

test("expired publication suppresses synthetic offers but preserves real seated classes", () => {
  const nowInstant = Date.parse("2026-10-01T12:00:00Z");
  const dates = [{
    date: "2026-10-02",
    startTimes: [
      { startTime: "09:00", courses: [{ courseId: "359474", offerType: "seated_class", validUntil: "2026-10-01T11:00:00Z" }] },
      { startTime: "12:45", courses: [{ courseId: "209806", offerType: "dynamic_appointment", validUntil: "2026-10-01T11:59:59Z" }] },
    ],
  }];
  const visible = shared.datesForPublication(dates, "2026-10-01T11:59:59Z", nowInstant);
  assert.deepEqual(visible.map(day => day.startTimes.map(slot => slot.startTime)), [["09:00"]]);
  assert.equal(visible[0].startTimes[0].courses[0].offerType, "seated_class");
});

test("fresh publication still removes an individually expired synthetic lease without hiding a seated course at the same time", () => {
  const now={dateKey:"2026-10-01",minutes:0,instant:Date.parse("2026-10-01T12:00:00Z")};
  const day={date:"2026-10-02"};
  const slot={startTime:"09:00",courses:[
    {courseId:"359474",offerType:"seated_class",validUntil:"2026-10-01T11:00:00Z"},
    {courseId:"209806",offerType:"dynamic_appointment",validUntil:"2026-10-01T11:59:59Z"},
  ]};
  assert.equal(shared.isPastStart(day,slot,now),false);
  const visible=shared.datesForPublication([{...day,startTimes:[slot]}],"2026-10-01T12:20:00Z",now.instant);
  assert.deepEqual(visible[0].startTimes[0].courses.map(course=>course.offerType),["seated_class"]);
});

function selectableSet(data, courseId, now) {
  const dates = shared.filterDatesByCourse(data.dates, courseId);
  return new Set(dates.flatMap((day) =>
    shared.selectableStartTimes(day, now).map((slot) => `${day.date}|${slot.startTime}`),
  ));
}

test("shared projection returns exactly the canonical artifact slots for each Maxim course", () => {
  const now = { dateKey: "2026-07-23", minutes: 0, instant: Date.parse("2026-07-23T04:00:00Z") };
  for (const [key, courseIds] of Object.entries({
    bls: ["209806", "359474", "210549"],
    heartsaver: ["209809", "329495"],
  })) {
    const data = payload(key);
    for (const courseId of courseIds) {
      const expected = new Set(data.dates.flatMap((day) =>
        day.startTimes
          .filter((slot) => day.date > now.dateKey || shared.startMinutes(slot.startTime) > now.minutes)
          .filter((slot) => slot.courses.some((course) => String(course.courseId) === courseId))
          .map((slot) => `${day.date}|${slot.startTime}`),
      ));
      assert.deepEqual(selectableSet(data, courseId, now), expected, `${key}:${courseId}`);
    }
  }
});

test("past-time suppression is shared and timezone-independent after business-now resolution", () => {
  const data = {
    dates: [{
      date: "2026-07-23",
      startTimes: [
        { startTime: "09:00", courses: [{ courseId: "209806" }] },
        { startTime: "10:00", courses: [{ courseId: "209806" }] },
      ],
    }],
  };
  assert.deepEqual(
    [...selectableSet(data, "209806", { dateKey: "2026-07-23", minutes: 9 * 60 + 30 })],
    ["2026-07-23|10:00"],
  );
});

test("12-hour feed times are converted before the real-time cutoff", () => {
  assert.equal(shared.startMinutes("8:45 AM"), 8 * 60 + 45);
  assert.equal(shared.startMinutes("12:15 PM"), 12 * 60 + 15);
  assert.equal(shared.startMinutes("12:15 AM"), 15);
  assert.equal(
    shared.isPastStart(
      { date: "2026-09-07" },
      { startTime: "8:45 AM" },
      { dateKey: "2026-09-07", minutes: 9 * 60 + 55 },
    ),
    true,
  );
});

test("unparseable feed times fail closed instead of remaining bookable", () => {
  assert.equal(
    shared.isPastStart(
      { date: "2026-09-07" },
      { startTime: "TBD" },
      { dateKey: "2026-09-07", minutes: 0 },
    ),
    true,
  );
});

const referenceDate = "2026-09-29";
const boundaryTimes = ["00:00", "05:59", "06:00", "11:59", "12:00", "16:59", "17:00", "20:59", "21:00", "23:59"];
const boundaryDay = [{ date: referenceDate, startTimes: boundaryTimes.map(startTime => ({ startTime, courses: [{ courseId: "209806" }] })) }];
const starts = dates => dates.flatMap(day => day.startTimes.map(slot => slot.startTime));
const applyTiming = (dates, query = "", buckets = []) => timing.filterDates(dates, timing.compile(buckets, query, referenceDate));

for (const [index, bucket] of timing.BUCKETS.entries()) {
  test(`${bucket.label} has exact half-open boundaries`, () => {
    assert.deepEqual(starts(applyTiming(boundaryDay, "", [bucket.id])), boundaryTimes.slice(index * 2, index * 2 + 2));
  });
}

test("multiple checkbox selections form a union and Smart Filter further narrows it", () => {
  assert.deepEqual(starts(applyTiming(boundaryDay, "", ["early-am", "evening", "late-pm"])), ["00:00", "05:59", "17:00", "20:59", "21:00", "23:59"]);
  assert.deepEqual(starts(applyTiming(boundaryDay, "after 6pm", ["am", "evening"])), ["20:59"]);
  assert.deepEqual(applyTiming(boundaryDay, "before noon", ["evening"]), []);
});

const week = ["2026-09-29", "2026-09-30", "2026-10-03", "2026-10-04", "2026-10-05", "2026-10-06", "2026-10-11", "2026-10-12"]
  .map(date => ({ date, startTimes: ["08:00", "09:59", "10:00", "12:00", "17:00", "18:00", "18:01", "19:00", "19:01", "21:00"].map(startTime => ({ startTime, courses: [{ courseId: "209806" }] })) }));
const phraseCases = [
  ["after 6pm", (date, minute) => minute > 1080],
  ["Tuesday or Wednesday evening", (date, minute, day) => [2, 3].includes(day) && minute >= 1020 && minute < 1260],
  ["before noon", (date, minute) => minute < 720],
  ["Saturday morning", (date, minute, day) => day === 6 && minute >= 360 && minute < 720],
  ["after work next week", (date, minute) => date >= "2026-10-05" && date <= "2026-10-11" && minute > 1020],
  ["anything after 7pm", (date, minute) => minute > 1140],
  ["weekdays before 10am", (date, minute, day) => day >= 1 && day <= 5 && minute < 600],
];
for (const [query, predicate] of phraseCases) {
  test(`Smart Filter: ${query}`, () => {
    const constraints = timing.compile([], query, referenceDate);
    assert.equal(constraints.valid, true);
    assert.ok(constraints.summary);
    const expected = week.flatMap(day => day.startTimes.filter(slot => predicate(day.date, shared.startMinutes(slot.startTime), new Date(`${day.date}T12:00:00Z`).getUTCDay())).map(slot => `${day.date}|${slot.startTime}`));
    const actual = timing.filterDates(week, constraints).flatMap(day => day.startTimes.map(slot => `${day.date}|${slot.startTime}`));
    assert.deepEqual(actual, expected);
  });
}

test("unavailable periods exclude only the requested day/time intersection", () => {
  for (const query of ["can't Tuesday evening", "I cannot Tuesday evening", "avoid Tuesday evening"]) {
    const expected = week.flatMap(day => day.startTimes.filter(slot => !(new Date(`${day.date}T12:00:00Z`).getUTCDay() === 2 && shared.startMinutes(slot.startTime) >= 1020 && shared.startMinutes(slot.startTime) < 1260)).map(slot => `${day.date}|${slot.startTime}`));
    assert.deepEqual(applyTiming(week, query).flatMap(day => day.startTimes.map(slot => `${day.date}|${slot.startTime}`)), expected);
  }
  assert.deepEqual(starts(applyTiming(boundaryDay, "after 6pm except after 9pm")), ["20:59", "21:00"]);
});

test("explicit alternatives and bounded times retain their meaning", () => {
  assert.deepEqual(starts(applyTiming(boundaryDay, "before 6am or after 9pm")), ["00:00", "05:59", "23:59"]);
  assert.deepEqual(starts(applyTiming(boundaryDay, "between 6am and noon")), ["06:00", "11:59"]);
  assert.deepEqual(starts(applyTiming(boundaryDay, "after 6am and before noon")), ["11:59"]);
  assert.deepEqual(starts(applyTiming(boundaryDay, "at or after 9pm")), ["21:00", "23:59"]);
  assert.deepEqual(starts(applyTiming(boundaryDay, "after 9pm and before midnight")), ["23:59"]);
});

test("unsupported or ambiguous language never silently drops part of a preference", () => {
  for (const query of ["after 6", "after 25pm", "before 10:99am", "Tuesday before noon or maybe Friday", "after 6pm near Raleigh", "Tuesday after my shift", "not after work unless Wednesday", "Tuesday; Wednesday", "between 9pm and 6am", "2026-02-30", "except"]) {
    const constraints = timing.compile([], query, referenceDate);
    assert.equal(constraints.valid, false, query);
    assert.ok(constraints.error, query);
    assert.deepEqual(timing.filterDates(week, constraints), [], query);
  }
});

test("relative dates use the supplied business date, including DST and year boundaries", () => {
  for (const [today, min, max] of [["2026-11-01", "2026-11-02", "2026-11-08"], ["2026-12-31", "2027-01-04", "2027-01-10"], ["2026-10-05", "2026-10-12", "2026-10-18"]]) {
    const { include: [rule] } = timing.compile([], "after work next week", today);
    assert.equal(rule.dateMin, min);
    assert.equal(rule.dateMax, max);
  }
  assert.equal(timing.compile([], "tomorrow", "2026-12-31").include[0].dateMin, "2027-01-01");
  const ny = shared.businessNow("America/New_York", new Date("2026-09-30T02:00:00Z"));
  assert.equal(timing.compile([], "today", ny.dateKey).include[0].dateMin, "2026-09-29");
});

test("invalid feed times fail closed while 12-hour and 24-hour starts agree", () => {
  const dates = [{ date: referenceDate, startTimes: ["6:00 PM", "18:00", "12:00 AM", "00:00", "TBD", "24:00", "13:00 PM", "18:75"].map(startTime => ({ startTime })) }];
  assert.deepEqual(starts(applyTiming(dates, "", ["evening"])), ["6:00 PM", "18:00"]);
  assert.deepEqual(starts(applyTiming(dates, "", ["early-am"])), ["12:00 AM", "00:00"]);
});

test("no results stay empty; clear restores the original family projection without mutation", () => {
  const original = JSON.stringify(week);
  assert.deepEqual(applyTiming(week, "after 11pm"), []);
  assert.strictEqual(applyTiming(week), week);
  assert.equal(JSON.stringify(week), original);
});

test("BLS and ACLS real artifacts are only narrowed, preserving course IDs and registration URLs", () => {
  for (const key of ["bls", "acls"]) {
    const source = payload(key);
    const original = JSON.stringify(source);
    const ids = new Set(source.dates.flatMap(day => day.startTimes.flatMap(slot => slot.courses.map(course => String(course.courseId)))));
    if (key === "acls" && source.dates.length === 0) {
      // ACLS has no public sessions when its instructor has no authorized slots.
      // Only a coherent, complete empty publication is valid; a failed feed is not.
      assert.equal(source.pageKey, "acls");
      assert.equal(source.liveAvailabilityGuard.enabled, true);
      assert.deepEqual(source.liveAvailabilityGuard.renderedDates, []);
      assert.deepEqual(source.liveAvailabilityGuard.sourceBlocksUsed, []);
      assert.equal(source.counts.publicSelectableDateCount, 0);
      assert.equal(source.counts.publicSelectableStartTimeCount, 0);
      assert.equal(source.counts.publicSelectableOfferCount, 0);
      assert.equal(source.counts.failed_windows, 0);
      assert.equal(source.counts.uncertainty_issues, 0);
      for (const query of phraseCases.map(([phrase]) => phrase).concat("can't Tuesday evening", "")) {
        assert.deepEqual(applyTiming(source.dates, query), []);
      }
      assert.equal(JSON.stringify(source), original);
      continue;
    }
    assert.ok(ids.size > 0, key);
    for (const id of ids) {
      const family = shared.filterDatesByCourse(source.dates, id);
      for (const query of phraseCases.map(([phrase]) => phrase).concat("can't Tuesday evening", "")) {
        const filtered = applyTiming(family, query);
        for (const day of filtered) {
          const originalDay = family.find(item => item.date === day.date);
          for (const slot of day.startTimes) {
            assert.ok(originalDay.startTimes.includes(slot), `${key}: slot must be an existing object`);
            assert.ok(slot.courses.every(course => String(course.courseId) === id), `${key}: course context preserved`);
          }
        }
      }
      assert.deepEqual(applyTiming(family), family);
    }
    assert.equal(JSON.stringify(source), original);
  }
});

test('an expired pinned BLS feed reloads a newer lease without making stale rows selectable', async () => {
  const now = Date.parse('2026-12-02T13:56:13Z');
  const versioned = '/data/block-selector-availability/bls.json?v=stale-build';
  const old = {schemaVersion:'selector-resolved-availability.v1',pageKey:'bls',
    generatedAt:'2026-12-02T13:40:25Z',validUntil:'2026-12-02T13:55:25Z',
    dates:[{startTimes:[{courses:[{offerType:'dynamic_appointment'}]}]}]};
  const fresh = {...old,generatedAt:'2026-12-02T13:55:13Z',validUntil:'2026-12-02T14:10:12Z'};
  const urls = [];
  const request = async (url, {cache}) => {
    assert.equal(cache, 'no-store'); urls.push(url);
    return {ok:true,json:async () => url === versioned ? old : fresh};
  };
  assert.equal(await shared.fetchCurrentPublication(versioned, {request, now:()=>now}), fresh);
  assert.deepEqual(urls,[versioned,'/data/block-selector-availability/bls.json?current='+Math.floor(now/30000)]);
  await assert.rejects(shared.fetchCurrentPublication(versioned,{latest:true,now:()=>now,
    request:async()=>({ok:true,json:async()=>old})}),/awaiting refresh/);
  await assert.rejects(shared.fetchCurrentPublication(versioned,{latest:true,now:()=>now,
    request:async()=>({ok:true,json:async()=>({...fresh,pageKey:'acls'})})}),/awaiting refresh/);
});

test("all published course calendars share the large session request control", () => {
  const pages = ["bls", "BLS", "heartsaver", "HEARTSAVER", "acls", "ACLS", "pals", "PALS", "arc", "hsi", "family-cpr", "courses/uscg-first-aid-cpr-aed"];
  const read = file => fs.readFileSync(path.join(root, file), "utf8");
  for (const page of pages) {
    const html = read("docs/" + page + ".html");
    assert.match(html, /calendar-time-filters.css\?v=20261203-session-request1/);
    assert.match(html, /resolved-selector-availability.js\?v=20261226-(?:live-checkout1|anchor-seats2)/);
    assert.match(html, /if \(action\.mode === 'schedule-email-request' \|\| action\.mode === 'schedule-preview'\) \{\s*link.className = 'session-request-cta';/);
  }
  const style = read("docs/assets/calendar-time-filters.css");
  assert.match(style, /a\.session-request-cta\[href\^="mailto:"\] \{[^}]+width: 100%;[^}]+min-height: 64px;/);
  assert.equal(read("docs/assets/resolved-selector-availability.js").split("label:'Request This Session'").length, 3);
});

{
const {liveCheckoutHref}=shared;
const t=Date.parse('2026-12-26T03:50:00Z');
const row={courseId:'359474',courseFamily:'BLS',offerType:'seated_class',availabilityBlockId:'seated:request-a',date:'2027-01-03',startTime:'12:00',durationMinutes:120,location:'Wilmington; Shipyard Blvd',instructor:'Brian Ennis'};
const context={pagePath:'/bls.html',date:row.date,startTime:row.startTime,instant:t,
 scheduleView:{pagePath:'/bls.html',generatedAt:t-10000,validUntil:t+60000,days:new Set([row.date]),blocks:new Set([row.availabilityBlockId])}};
const model={ok:true,selection:{course:'359474',session:'lw-98f4f057-0efb-4ff1-a930-e2eb159287db'},
 profile:{schemaVersion:'native-checkout.form.v1',baseCents:7500},session:{startsAt:'2027-01-03T17:00:00Z',remainingSeats:10}};
const response=data=>async()=>({ok:true,json:async()=>data});
test('a verified created session resolves by identity, without a hard-coded date or email link',async()=>{
 const url=await liveCheckoutHref(row,context,async(input,opts)=>{
  const q=new URL(input);
  assert.equal(q.searchParams.get('course'),'359474');assert.equal(q.searchParams.get('instructor'),'Brian Ennis');
  assert.equal(q.searchParams.get('location'),'910CPR Office - Shipyard Blvd');assert.equal(opts.cache,'no-store');
  return {ok:true,json:async()=>model};
 });
 assert.equal(url,'/register/checkout/?session=lw-98f4f057-0efb-4ff1-a930-e2eb159287db');
});

test('bound anchor checkout preserves exact session and exposes live spare capacity',async()=>{
 const course={...row,session_id:model.selection.session};
 const option=await shared.liveCheckoutOption(course,context,async input=>{
  assert.equal(new URL(input).searchParams.get('session'),course.session_id);
  return {ok:true,json:async()=>model};
 });
 assert.equal(option.remainingSeats,10);
 assert.equal(option.href,'/register/checkout/?session='+course.session_id);
 assert.equal(await liveCheckoutHref(course,context,response({...model,selection:{...model.selection,
  session:'lw-00000000-0000-4000-8000-000000000001'}})),null);
 assert.equal(await liveCheckoutHref({...course,session_id:'request-unknown'},context,response(model)),null);
});

test('scheduled-seat feature includes Renewal independently of selected Initial and excludes synthetic/full/private rows',()=>{
 const dynamic={...row,offerType:'dynamic_appointment'}, full={...row,isFull:true}, hidden={...row,isPrivate:true};
 const dates=[{date:row.date,startTimes:[{startTime:row.startTime,courses:[dynamic,full,hidden,row,row]}]}];
 const offers=shared.seatedClassOffers(dates,{...context,selectedCourseId:'209806'});
 assert.equal(offers.length,1);
 assert.equal(offers[0].course,row);
 assert.equal(offers[0].context.date,row.date);
});
test('no payment link on a misbound, unpriced, full, private, expired, or failed response',async()=>{
 for(const x of [{...model,nativeReady:false},{...model,selection:{...model.selection,course:'209809'}},
  {...model,profile:{...model.profile,baseCents:0}},{...model,session:{...model.session,remainingSeats:0}},
  {...model,session:{...model.session,startsAt:'2027-01-03T18:00:00Z'}}]) assert.equal(await liveCheckoutHref(row,context,response(x)),null);
 for(const x of [{...row,isPrivate:true},{...row,isFull:true},{...row,offerType:'dynamic_appointment'}])
  assert.equal(await liveCheckoutHref(x,context,response(model)),null);
 assert.equal(await liveCheckoutHref(row,context,async()=>{throw Error('offline')}),null);
});

}

test('native offer link requires publisher proof and a successful reservation form lookup',async()=>{
 const now=Date.parse('2026-12-26T03:50:00Z'), date='2027-01-04', startTime='12:00';
 const course={courseId:'359474',courseFamily:'BLS',offerType:'dynamic_appointment',
   authority:'native-full-course.v2',nativeScopeId:'brian-shipyard-b.v1',publicSelectable:true,sourceSessionIds:[],
   availabilityBlockId:'brian_do_not_schedule:inverse_gap:1',date,startTime,durationMinutes:120,
   location:'Wilmington; Shipyard Blvd',resource:'Wilmington; Shipyard Blvd',instructor:'Brian Ennis'};
 const context={pagePath:'/bls.html',date,startTime,instant:now,
   scheduleView:{pagePath:'/bls.html',generatedAt:now-10000,validUntil:now+60000,days:new Set([date]),blocks:new Set([course.availabilityBlockId])}};
 const m={ok:true,selection:{course:'359474',selectionId:'native-full:'+ 'a'.repeat(64)},profile:{schemaVersion:'native-checkout.form.v1',baseCents:7500},
    session:{startsAt:'2027-01-04T17:00:00Z',remainingSeats:6}};
 const href=await shared.liveCheckoutHref(course,context,async()=>({ok:true,json:async()=>m}));
 assert.match(href,/^\/register\/checkout\/\?course=359474/);
 const q=new URL(href,'https://www.910cpr.com').searchParams; assert.equal(q.get('date'),date);assert.equal(q.get('startTime'),startTime);
 for(const c of [{...course,authority:undefined},{...course,publicSelectable:false},{...course,nativeScopeId:'wrong'},
                 {...course,resource:'wrong'}]){
   assert.equal(await shared.liveCheckoutHref(c,context,async()=>{throw new Error('must not request');}),null);
 }
 assert.equal(await shared.liveCheckoutHref(course,context,async()=>({ok:false})),null);
});
