import assert from 'node:assert/strict';
import test from 'node:test';
import {projectGoogleBusyReply} from './pilot-google-busy-projection.mjs';
import {checkPilotBusyAuthority} from './pilot-busy-authority.mjs';
const at=h=>'2026-12-11T'+h+':00-05:00';
const sources=[{calendarId:'private-instructor@example.invalid',sourceKey:'instructor'},
 {calendarId:'private-room@example.invalid',sourceKey:'room'}];
const request={timeMin:at('13:00'),timeMax:at('18:00')};
const row=(i,busy=[],errors=null)=>({calendar_id:sources[i].calendarId,busy,errors});
const project=(...calendars)=>projectGoogleBusyReply({reply:{calendars},sources,request,revision:91,
 observedAt:at('11:55'),validUntil:at('12:10')});
const decision=snapshots=>checkPilotBusyAuthority({offer:{occupiedFrom:at('13:00'),occupiedUntil:at('15:30')},
 requiredSources:['instructor','room'],snapshots,revision:91,now:Date.parse(at('12:00'))});
test('Google busy-only response maps exact private sources to windows without publishing identities',()=>{
 const windows=project(row(1),row(0,[{start:at('15:00'),end:at('17:30'),summary:'private'}]));
 assert.deepEqual(decision(windows),{status:'blocked'});
 assert.doesNotMatch(JSON.stringify(windows),/calendar_id|example\.invalid|summary|private/);
 assert.deepEqual(decision(project(row(0),row(1))),{status:'clear_for_this_check'});
});
test('missing, mismatched, duplicate, errored or malformed required calendars are not counted as free',()=>{
 for(const invalid of [[row(0)],[row(0),row(0)],[row(0),{...row(1),calendar_id:'different'}],
  [row(0),row(1,[],[{reason:'notFound'}])],[row(0),row(1,[{start:at('15:00')}])]]){
  assert.throws(()=>project(...invalid),/busy_reply_incomplete|busy_reply_mismatch/);
 }
});
