import assert from 'node:assert/strict';
import test from 'node:test';
import {manualCheckoutProof as proof} from '../supabase/functions/canonical-scheduling-demand/manual-checkout-demand-proof.ts';
const id='884ae918-66b3-416c-bc92-fc0daed3f924';
const starts='2027-01-02T13:30:00Z', ends='2027-01-02T15:30:00Z';
const row={id, source:'manual', registration_backend:'landerware', external_class_id:'lw-'+id,
  start_at:starts,end_at:ends,visibility:'public',registration_status:'open',status:'scheduled',max_students:12,
  registrations:[{status:'registered'},{status:'confirmed'},{status:'cancelled'}],
  landerware_sessions:[{starts_at:starts,ends_at:ends}]};
const seats={registered:2,nativeRegistered:2,externallyRegistered:0,holds:1,capacity:12,remaining:9};
test('self-bound row with authoritative counts preserves active registrations',()=>assert.equal(proof(row,seats).active_registration_count,2));
for (const [label,patch] of [
 ['foreign ID',{external_class_id:'lw-09ac035a-7f59-4328-a8c4-e26380c49a84'}],
 ['legacy ID',{external_class_id:'18400122'}], ['Enrollware',{registration_backend:'enrollware'}],
 ['private',{visibility:'private'}], ['withdrawn',{registration_status:'closed'}], ['cancelled',{status:'cancelled'}],
 ['stale workspace',{landerware_sessions:[{starts_at:starts,ends_at:starts}]}],
 ['duplicate workspace',{landerware_sessions:[...row.landerware_sessions,...row.landerware_sessions]}],
 ['missing registration relationship',{registrations:null}],
 ['concurrent registration count mismatch',{registrations:[{status:'registered'}]}],
 ['unknown capacity',{max_students:null}]
]) test(label+' fails closed',()=>assert.equal(proof({...row,...patch},seats),null));
for (const [label,patch] of [
 ['external occupants',{externallyRegistered:1,nativeRegistered:1}],['capacity cannot grow',{capacity:13,remaining:10}],
 ['incorrect capacity balance',{remaining:10}],['fractional hold',{holds:1.5}]
]) test(label+' fails closed',()=>assert.equal(proof(row,{...seats,...patch}),null));
test('RPC unavailable does not create demand proof',()=>assert.equal(proof(row,null),null));
test('exact empty session receives authoritative enrollment marker',()=>{
  const result=proof({...row,registrations:[{status:'cancelled'}]}, {...seats,registered:0,nativeRegistered:0,remaining:11});
  assert.equal(result.active_registration_count,0);
  assert.equal(result.native_manual_seat_proof,true);
});
