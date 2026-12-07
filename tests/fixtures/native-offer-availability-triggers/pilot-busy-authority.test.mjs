import assert from 'node:assert/strict';
import test from 'node:test';
import {checkPilotBusyAuthority,tryPublishBusyCheckedPilot} from './pilot-busy-authority.mjs';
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
 const earlier={...offer,occupiedFrom:at('12:30'),occupiedUntil:at('14:30')};
 assert.deepEqual(checkPilotBusyAuthority({...input,offer:earlier,snapshots:[
  snap('instructor',[hours('15:00','17:30')]),snap('room')]}),{status:'clear_for_this_check'});
});

test('a fresh clear check cannot publish over a newer canonical revision',async()=>{
 let observed=0, commits=0, actualRevision=91;
 const same=[snap('instructor'),snap('room')];
 const props={offer,requiredSources:input.requiredSources,expectedRevision:91,clock:()=>now,
  readBusy:async q=>{observed++;assert.equal(q.occupiedUntil,offer.occupiedUntil);return same;},
  commit:async ({offer:published,expectedRevision})=>{commits++;assert.deepEqual(published,offer);return actualRevision===expectedRevision;}};
 assert.deepEqual(await tryPublishBusyCheckedPilot(props),{status:'published'});
 actualRevision=92;
 assert.deepEqual(await tryPublishBusyCheckedPilot(props),{status:'publication_not_committed'});
 assert.deepEqual(await tryPublishBusyCheckedPilot({...props,readBusy:async()=>{throw Error('private');}}),{status:'unverified'});
 assert.deepEqual(await tryPublishBusyCheckedPilot({...props,readBusy:async()=>[snap('instructor',[{start:at('15:00'),end:at('17:30')}]),snap('room')]}),{status:'blocked'});
 assert.deepEqual(await tryPublishBusyCheckedPilot({...props,clock:()=>Date.parse(at('12:10'))}),{status:'unverified'});
 assert.equal(commits,2,'Do not call the protected publisher on missing, blocked or expired evidence');
 assert.equal(observed,3);
});

test('a clear check passes the first private-source expiry, not a new publisher TTL',async()=>{
 const checked=[
  snap('instructor',[],{observedAt:at('11:53'),validUntil:at('12:07')}),
  snap('room',[],{observedAt:at('11:56'),validUntil:'2026-12-11T12:04:00.000750-05:00'})
 ];
 let bound;
 assert.deepEqual(await tryPublishBusyCheckedPilot({
  offer,requiredSources:input.requiredSources,expectedRevision:91,clock:()=>now,
  readBusy:async()=>checked,commit:async args=>{bound=args;return true;}
 }),{status:'published'});
 assert.deepEqual(bound,{offer,expectedRevision:91,
  observedAt:'2026-12-11T16:53:00.000Z',validUntil:'2026-12-11T17:04:00.000Z'});
});
