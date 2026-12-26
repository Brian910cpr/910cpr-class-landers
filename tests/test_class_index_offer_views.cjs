'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const rows=require('../docs/assets/live-class-index.js');
const resolver=require('../docs/assets/resolved-selector-availability.js');
const now=Date.parse('2026-12-26T16:50:00Z');
const date='2026-12-29', location='Wilmington; Shipyard Blvd', page='/bls.html';
const course=(time, extra={})=>({courseId:'209806',courseName:'AHA BLS Provider',courseFamily:'BLS',
  offerType:'dynamic_appointment',scheduleRole:'open_day',availabilityBlockId:'block-a',
  instructor:'Brian Ennis',date,startTime:time,location,durationMinutes:120,...extra});
const packet=(items,extra={})=>({schemaVersion:resolver.schemaVersion,publicPage:'docs'+page,
  generatedAt:'2026-12-26T16:45:00Z',validUntil:'2026-12-26T17:00:00Z',
  liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['block-a']},
  dates:[{date,startTimes:items.map(c=>({startTime:c.startTime,courses:[c]}))}],...extra});
const feed=payload=>({...resolver,fetchCurrentPublication:async()=>payload});
const canonical={kind:'anchor',course:{courseName:'AHA BLS Provider',location:'910CPR Office - Shipyard Blvd'},
  context:{date,startTime:'10:00'}};
test('three modes use the authoritative current barnacle role without hiding other public offers',async()=>{
  const pub=packet([course('08:00',{scheduleRole:'barnacle'}),course('09:00'),course('10:00')]);
  const load=await rows.loadOffers(feed(pub),[canonical],now,{bls:page,duplicate:page});
  assert.deepEqual(load.offers.map(x=>x.kind),['barnacle','offer']);
  assert.equal(rows.modeRows([canonical],load.offers,'anchors').length,1);
  assert.equal(rows.modeRows([canonical],load.offers,'barnacles').length,2);
  assert.equal(rows.modeRows([canonical],load.offers,'all').length,3);
  assert.equal(rows.modeRows([{...canonical,scheduleRole:'barnacle'}],load.offers,'anchors').length,0);
  assert.ok(load.offers.every(x=>x.option===undefined),'do not advertise online registration without readback');
  assert.equal(rows.selectView(load.offers,{date,course:'AHA BLS Provider',location:'910CPR Office - Shipyard Blvd'}).matched.length,2);
});
test('expired, private, full, blocked, wrong-family and non-dynamic source rows are never promoted',async()=>{
  const pub=packet([course('07:00',{isPrivate:true}),course('08:00',{isFull:true}),
    course('09:00',{availabilityBlockId:'unauthorized'}),course('10:00',{courseFamily:'PALS'}),
    course('11:00',{validUntil:'2026-12-26T16:49:00Z'}),course('12:00',{offerType:'seated_class'}),
    course('13:00',{courseName:'private@example.com'})]);
  assert.deepEqual((await rows.loadOffers(feed(pub),[],now,{bls:page})).offers,[]);
  const stale=packet([course('10:00')],{validUntil:'2026-12-26T16:49:00Z'});
  assert.deepEqual(await rows.loadOffers(feed(stale),[],now,{bls:page}),{offers:[],partial:true,unavailable:['BLS']});
});
test('failed family publication does not discard verified offers from the rest',async()=>{
  const fail={...resolver,fetchCurrentPublication:async url=>{if(url.includes('pals'))throw Error('offline');return packet([course('14:30',{scheduleRole:'barnacle'})])}};
  const result=await rows.loadOffers(fail,[],now,{pals:'/pals.html',bls:page});
  assert.equal(result.partial,true);assert.deepEqual(result.unavailable,['PALS']);assert.equal(result.offers[0].context.startTime,'14:30');
});

test('request-only times retain their label state without a per-time email destination', async()=>{
 const offered=course('08:00',{scheduleRole:'barnacle'});
 const mock={...feed(packet([offered])),registrationAction:()=>({mode:'schedule-email-request',href:'mailto:example@example.invalid?subject=individual-slot'})};
 const result=await rows.loadOffers(mock,[],now,{bls:page});
 assert.equal(result.offers.length,1);
 assert.equal(result.offers[0].requestOnly,true);
 assert.equal(result.offers[0].canCheck,false);
 assert.equal(result.offers[0].requestHref,undefined);
 assert.equal(JSON.stringify(result).includes('mailto:'),false);
});
