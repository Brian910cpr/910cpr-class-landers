import assert from 'node:assert/strict';
import test from 'node:test';
import {checkPilotBusyAuthority} from './pilot-busy-authority.mjs';
const at=h=>'2026-12-11T'+h+':00-05:00';
const now=Date.parse(at('12:00'));
const offer={occupiedFrom:at('13:00'),occupiedUntil:at('15:30')};
const snap=(sourceKey,busy=[],properties={})=>({sourceKey,busy,revision:91,coverage:'complete',
 observedAt:at('11:55'),validUntil:at('12:10'),timeMin:at('12:00'),timeMax:at('18:00'),...properties});
const input={offer,now,revision:91,requiredSources:['instructor','room']};
const check=(...snapshots)=>checkPilotBusyAuthority({...input,snapshots});
test('an exact fresh empty busy response is clear, but missing, truncated or stale coverage is unknown',()=>{
 assert.deepEqual(check(snap('instructor'),snap('room')),{status:'clear_for_this_check'});
 for(const other of [[],[snap('room',[],{coverage:'partial'})],[snap('room',[],{revision:90})],
  [snap('room',[],{timeMax:at('15:00')})],[snap('room',[],{validUntil:at('12:00')})],
  [snap('room',[],{validUntil:at('17:00')})],[snap('room',[{start:'2026-12-11T15:00:00',end:at('17:30')}])]])
  assert.deepEqual(check(snap('instructor'),...other),{status:'unverified'});
});
test('a protected interval overlapping cleanup blocks the candidate without emitting private source data',()=>{
 const hours=(a,b)=>({start:at(a),end:at(b)});
 const one=snap('room',[hours('11:00','13:00'),hours('15:30','16:30')]);
 assert.deepEqual(check(snap('instructor'),one),{status:'clear_for_this_check'});
 assert.deepEqual(check(snap('instructor',[{...hours('15:00','17:30'),summary:'Do not export'}]),one),{status:'blocked'});
 const earlier={...offer,occupiedFrom:at('12:00'),occupiedUntil:at('14:30')};
 assert.deepEqual(checkPilotBusyAuthority({...input,offer:earlier,snapshots:[
  snap('instructor',[hours('15:00','17:30')]),snap('room')]}),{status:'clear_for_this_check'});
});
