'use strict';
const {test}=require('node:test');
const {strict:assert}=require('node:assert');
const {registrationAction}=require('../docs/assets/resolved-selector-availability.js');
const block='seated:request-c15a3749c5143e50f6e24da4b84e36077cfa9184630020649e0dd920b0aa8b65';
const instant=Date.parse('2026-12-26T03:40:00Z');
const row={courseId:'359474',courseName:'AHA BLS Provider Renewal',courseFamily:'BLS',
 date:'2027-01-02',startTime:'08:30',durationMinutes:120,location:'Wilmington; Shipyard Blvd',
 offerType:'seated_class',availabilityBlockId:block,instructor:'Brian Ennis'};
const proof={pagePath:'/bls.html',generatedAt:instant-60000,validUntil:instant+60000,
 days:new Set(['2027-01-02']),blocks:new Set([block])};
const context={pagePath:'/bls.html',date:row.date,startTime:row.startTime,instant,scheduleView:proof,showSchedulePreview:true};
test('only the exact verified BLS renewal pilot exposes native checkout',()=>{
 const a=registrationAction(row,context);
 assert.equal(a.mode,'native');
 assert.equal(a.href,'https://www.910cpr.com/register/checkout/?session=lw-2ca91d11-4453-49ff-8b0f-f5112ecc4410');
});
test('native pilot declines stale, untrusted, synthetic, full, closed and different rows',()=>{
 const mutations=[
  [row,{...context,scheduleView:null}],
  [row,{...context,scheduleView:{...proof,generatedAt:instant-46*60000}}],
  [row,{...context,instant:Date.parse('2027-01-02T13:31:00Z'),scheduleView:{...proof,generatedAt:Date.parse('2027-01-02T13:30:00Z')}}],
  [{...row,isFull:true},context],[{...row,registrationStatus:'closed'},context],
  [{...row,isPrivate:true},context],[{...row,publicVisible:false},context],
  [{...row,availabilityBlockId:'seated:another'},context],
  [{...row,offerType:'dynamic_appointment'},context],[{...row,courseId:'209806'},context],
  [{...row,date:'2027-01-03'},{...context,date:'2027-01-03'}],
  [{...row,startTime:'10:30'},{...context,startTime:'10:30'}],
  [row,{...context,pagePath:'/heartsaver.html'}]
 ];
 for(const [c,ctx] of mutations) assert.notEqual(registrationAction(c,ctx).mode,'native');
});
