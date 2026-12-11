import test from 'node:test';
import assert from 'node:assert/strict';
import shared from '../docs/assets/resolved-selector-availability.js';

const date='2031-01-02', startTime='13:00', pagePath='/bls.html';
const generatedAt='2031-01-02T17:25:00Z', validUntil='2031-01-02T17:40:00Z';
const course={date,startTime,courseId:'123',courseName:'Synthetic BLS',courseFamily:'BLS',
  location:'Wilmington; Shipyard Blvd',durationMinutes:60,instructor:'Fixture',
  offerType:'seated_class',availabilityBlockId:'seated:123',publicSelectable:true,
  publicVisible:true,registrationStatus:'open',seatedRequestProof:'seated-request-only.v1',
  requestProofValidUntil:'2031-01-02T17:30:00Z'};
const proof=shared.scheduleViewProof({publicPage:'docs'+pagePath,generatedAt,validUntil,
  liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['seated:123']}},pagePath);
const render=(row,now,cap,options={})=>shared.datesForPublication([{date,startTimes:[{startTime,courses:[row]}]}],
  validUntil,Date.parse(now),cap,{pagePath,scheduleView:proof,showSchedulePreview:true,...options});
test('fresh staged seat is request-only, even with no native capability map',()=>{
  assert.equal(render(course,'2031-01-02T17:29:59Z',null).length,1);
  const action=shared.registrationAction(course,{pagePath,date,startTime,scheduleView:proof,instant:Date.parse('2031-01-02T17:29:59Z')},{});
  assert.equal(action.mode,'schedule-email-request');
  assert.match(action.href,/^mailto:/);
});
test('expired, partial or closed request cannot survive generic or preview fallback',()=>{
  for(const cap of [null,{}]){
    assert.deepEqual(render(course,'2031-01-02T17:30:00Z',cap),[]);
    for(const row of [{...course,seatedRequestProof:undefined},{...course,registrationStatus:'closed'},{...course,registrationUrl:'https://example.test/pay'}]){
      assert.deepEqual(render(row,'2031-01-02T17:29:59Z',cap),[]);
    }
    assert.deepEqual(render(course,'2031-01-02T17:29:59Z',cap,{scheduleView:null}),[]);
  }
});

test('a fresh proof cannot expose a private, full, or different unverified slot',()=>{
  const now='2031-01-02T17:29:59Z';
  for(const patch of [
    {isPrivate:true},
    {publicVisible:false},
    {isFull:true},
    {registrationStatus:'full'},
    {registrationStatus:'closed'},
    {date:'2031-01-03'},
    {startTime:'13:30'},
    {availabilityBlockId:'seated:unverified'},
  ]) {
    assert.deepEqual(render({...course,...patch},now,null),[],JSON.stringify(patch));
  }
});
