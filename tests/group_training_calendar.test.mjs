import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const require=createRequire(import.meta.url);
const {easternDay,dayRange,attributedLink}=require('../docs/assets/group-training-calendar.js');

test('date boundary follows Eastern time rather than the server date',()=>{
  assert.equal(easternDay(new Date('2026-12-06T02:00:00Z')),'2026-12-05');
  assert.equal(easternDay(new Date('2026-12-06T05:00:00Z')),'2026-12-06');
  assert.equal(easternDay(new Date('2026-07-06T03:59:00Z')),'2026-07-05');
});
test('request calendar spans month/year boundaries and leap day',()=>{
  const days=dayRange('2027-12-31');
  assert.equal(days.size,366);
  assert.ok(days.has('2028-02-29'));
  assert.equal([...days.keys()].at(-1),'2028-12-30');
  assert.ok(!days.has('2027-12-30'));
});
test('course link preserves campaign reference without copying contact fields',()=>{
  const source=new URL('https://www.910cpr.com/group-training.html?utm_source=910cpr_outreach&utm_content=PTEST&email=private%40example.com#group-heartsaver');
  const next=new URL(attributedLink('/courses/heartsaver-first-aid-cpr-aed.html#course',source),source);
  assert.equal(next.pathname,'/courses/heartsaver-first-aid-cpr-aed.html');
  assert.equal(next.searchParams.get('utm_content'),'PTEST');
  assert.equal(next.searchParams.get('utm_source'),'910cpr_outreach');
  assert.equal(next.searchParams.has('email'),false);
  assert.equal(next.hash,'#course');
});
test('legacy group alias keeps campaign reference and preferred date',()=>{
  let target;
  vm.runInNewContext(readFileSync(new URL('../docs/assets/group-training-flow.js',import.meta.url),'utf8'),{
    URL,location:{href:'https://www.910cpr.com/group/?utm_content=PTEST&preferred_date=2026-12-20#group-heartsaver',replace:value=>{target=value;}}
  });
  const next=new URL(target,'https://www.910cpr.com');
  assert.equal(next.pathname,'/group-training.html');
  assert.equal(next.searchParams.get('utm_content'),'PTEST');
  assert.equal(next.searchParams.get('preferred_date'),'2026-12-20');
  assert.equal(next.hash,'#group-heartsaver');
});
test('BLS alias retains attribution when opening its standalone quote',()=>{
  let target;
  vm.runInNewContext(readFileSync(new URL('../docs/assets/group-training-flow.js',import.meta.url),'utf8'),{
    URL,location:{href:'https://www.910cpr.com/group/?program=AHA%20BLS%20Group&utm_campaign=example&utm_content=PTEST',replace:value=>{target=value;}}
  });
  const next=new URL(target,'https://www.910cpr.com');
  assert.equal(next.pathname,'/bls-group/');
  assert.equal(next.searchParams.get('utm_content'),'PTEST');
  assert.equal(next.searchParams.get('utm_campaign'),'example');
});

const {parseGroupWindows,eligibleWindows,groupAvailabilityMessage}=require('../docs/assets/group-training-calendar.js');
const groupNow=Date.parse('2026-12-07T13:00:00Z');
const groupSlot={program:'AHA BLS Group',windowStart:'2026-12-07T18:00:00Z',start:'2026-12-07T19:00:00Z',windowEnd:'2026-12-07T22:00:00Z',durationMinutes:120,maxPeople:12,setting:'facility'};
const groupFeed=(row=groupSlot)=>({schemaVersion:'group-instructor-windows.v1',publishedAt:'2026-12-07T12:58:00Z',validUntil:'2026-12-07T13:06:00Z',windows:[row]});
test('checked start is 2 p.m. Eastern and requires the exact program and headcount',()=>{
  const feed=parseGroupWindows(groupFeed(),groupNow);
  assert.equal(eligibleWindows(feed,'AHA BLS Group',12,groupNow)[0].time,'14:00');
  assert.equal(eligibleWindows(feed,'AHA ACLS Group',12,groupNow).length,0);
  assert.equal(eligibleWindows(feed,'AHA BLS Group',13,groupNow).length,0);
  assert.equal(eligibleWindows(feed,'AHA BLS Group',0,groupNow).length,0);
  assert.equal(eligibleWindows(feed,'AHA BLS Group',12,feed.until).length,0);
});
test('the public calendar refuses narrow, expired, unverified and stale feed rows',()=>{
  assert.equal(parseGroupWindows(groupFeed({...groupSlot,windowStart:groupSlot.start}),groupNow),null);
  assert.equal(parseGroupWindows(groupFeed({...groupSlot,windowEnd:'2026-12-07T21:59:00Z'}),groupNow),null);
  assert.equal(parseGroupWindows(groupFeed({...groupSlot,instructor:'private'}),groupNow),null);
  assert.equal(parseGroupWindows(groupFeed(),Date.parse('2026-12-07T13:06:00Z')),null);
});

test('mobile classroom slots do not leak into facility times or accept more than eight',()=>{
  assert.equal(parseGroupWindows(groupFeed({...groupSlot,setting:'bus'}),groupNow),null);
  const feed=parseGroupWindows(groupFeed({...groupSlot,setting:'bus',maxPeople:8}),groupNow);
  assert.equal(eligibleWindows(feed,'AHA BLS Group',8,groupNow).length,0);
  assert.equal(eligibleWindows(feed,'AHA BLS Group',8,groupNow,'bus').length,1);
});

test('a delayed publication withdraws stale times without saying the schedule is full',()=>{
  const row={...groupSlot,windowEnd:'2026-12-07T22:30:00Z',durationMinutes:150,maxPeople:15};
  const oldFeed=parseGroupWindows(groupFeed(row),groupNow);
  assert.equal(eligibleWindows(oldFeed,'AHA BLS Group',15,groupNow)[0].time,'14:00');
  assert.equal(eligibleWindows(oldFeed,'AHA BLS Group',15,oldFeed.until).length,0);
  assert.match(groupAvailabilityMessage(oldFeed,oldFeed.until),/couldn’t verify.*Tell us what works/);
  const newTime=Date.parse('2026-12-07T13:09:00Z');
  const replacement={...groupFeed(row),publishedAt:'2026-12-07T13:09:00Z',validUntil:'2026-12-07T13:18:00Z'};
  const refreshed=parseGroupWindows(replacement,newTime);
  assert.equal(eligibleWindows(refreshed,'AHA BLS Group',15,newTime)[0].time,'14:00');
  const incomplete=parseGroupWindows({...replacement,windows:[]},newTime);
  assert.equal(eligibleWindows(incomplete,'AHA BLS Group',15,newTime).length,0);
  assert.match(groupAvailabilityMessage(incomplete,newTime),/No verified times to show.*Tell us what works/);
});
