'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {canonicalManifest,readManifest}=require('../docs/assets/live-class-index.js');
const now=Date.parse('2026-12-26T16:20:00Z');
const valid={canonical_session_id:'a',external_class_id:'1',course_name:'BLS',location_name:'Shipyard',
  visibility:'public',session_status:'scheduled',registration_status:'open',registration_backend:'landerware',
  start_at:'2027-01-03T17:00:00Z',end_at:'2027-01-03T19:00:00Z',student_name:'never project'};
const snap=sessions=>({generated_at:new Date(now-60000).toISOString(),schema_version:'910cpr-canonical-scheduling-demand.v1',sessions});
test('public classes with no verified checkout remain listed, without a registration link',async()=>{
 const m=await canonicalManifest(snap([valid,{...valid,canonical_session_id:'b',visibility:'private'},
  {...valid,canonical_session_id:'c',session_status:'canceled'}]),async()=>{throw Error('unavailable')},now);
 assert.equal(m.classes.length,1);
 assert.equal(m.classes[0].registrationMode,'scheduled_only');
 assert.equal(m.classes[0].bookingUrl,null);
 assert.ok(!JSON.stringify(m).includes('never project'));
 const result=await readManifest(async()=>({ok:true,json:async()=>m}),now);
 assert.equal(result.rows.length,1);assert.equal(result.rows[0].option,null);
});
test('only exact first-party checkout proof gets Register',async()=>{
 const packet={ok:true,selection:{session:'1'},profile:{schemaVersion:'native-checkout.form.v1',baseCents:7500},
  session:{startsAt:valid.start_at,remainingSeats:3}};
 const m=await canonicalManifest(snap([valid]),async()=>({ok:true,json:async()=>packet}),now);
 assert.equal(m.classes[0].registrationMode,'online_checkout');
 assert.equal(m.classes[0].remainingSeats,3);
 const wrong=await canonicalManifest(snap([valid]),async()=>({ok:true,json:async()=>({...packet,selection:{session:'2'}})}),now);
 assert.equal(wrong.classes[0].bookingUrl,null);
 await assert.rejects(readManifest(async()=>({ok:true,json:async()=>m}),now+46*60000));
});
