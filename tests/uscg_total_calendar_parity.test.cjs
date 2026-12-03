const assert = require('node:assert/strict');
const test = require('node:test');
const api = require('../docs/assets/resolved-selector-availability.js');
const path='/courses/uscg-first-aid-cpr-aed.html', heartsaver='/heartsaver.html';
const date='2031-01-01',startTime='14:00',location='Wilmington; Shipyard Blvd';
const at=Date.parse('2031-01-01T13:00:00Z');
const expire='2031-01-01T13:10:00Z';
const proof=p=>api.scheduleViewProof({publicPage:'docs'+p,generatedAt:'2031-01-01T12:59:00Z',validUntil:expire,
 liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['public-gap','seated:999']}},p);
const row=(courseId,extra={})=>({courseId,courseFamily:'HEARTSAVER',date,startTime,location,durationMinutes:120,
  offerType:'dynamic_appointment',availabilityBlockId:'public-gap',...extra});
const rows=(items,p=path,t=at,scheduleView=proof(p),caps={})=>api.datesForPublication([{date,startTimes:[{startTime,courses:items}]}],
 expire,t,caps,{pagePath:p,scheduleView}).flatMap(x=>x.startTimes.flatMap(s=>s.courses));
test('maritime page shows both current Heartsaver Total schedule options, not other courses',()=>{
 const total=[row('209809'),row('329495')], other=[row('344085'),row('509474'),row('351632')];
 assert.deepEqual(rows([...total,...other]),total);
 assert.deepEqual(rows(total,heartsaver),total);
 assert.deepEqual(rows(total,path,Date.parse(expire)),[]);
 assert.deepEqual(rows(total,path,at,proof(heartsaver)),[]); // distinct provenance must not cross surfaces
});
test('USCG requests preserve exact time and AMERHA-216 intent but never send to checkout',()=>{
 const c=row('209809',{offerType:'seated_class',availabilityBlockId:'seated:999',instructor:'Fixture',
  registrationUrl:'https://www.910cpr.com/register/?session=999'});
 const caps={sessions:{'999':{courseId:c.courseId,date,startTime,location}}};
 const a=api.registrationAction(c,{pagePath:path,instant:at,scheduleView:proof(path)},caps);
 assert.equal(a.mode,'schedule-email-request');
 const u=new URL(a.href);
 assert.equal(u.protocol,'mailto:');
 assert.match(u.searchParams.get('body'),/Date: 2031-01-01\r\nStart: 14:00 Eastern/);
 assert.match(u.searchParams.get('body'),/AMERHA-216/);
 assert.match(a.notice,/not a reservation/);
 assert.equal(api.registrationAction(c,{pagePath:heartsaver,instant:at,scheduleView:proof(heartsaver)},caps).mode,'native');
 for(const bad of [{isPrivate:true},{isFull:true},{registrationStatus:'closed'},{availabilityBlockId:'unverified'}])
   assert.equal(rows([{...c,...bad}],path,at,proof(path),caps).length,0);
});
