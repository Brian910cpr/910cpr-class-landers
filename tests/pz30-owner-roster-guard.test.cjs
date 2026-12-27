const test=require('node:test');
const assert=require('node:assert/strict');
const {rosterState,canUseRoster,rosterDetailCurrent,assignmentLabels}=require('../docs/admin/all-classes.js');
const current={registration_ids:['r1'],count_available:true,roster_available:true,participant_count:1,participants:[{registration_id:'r1'}],status:'completed'};
const cases=[[{"count_available":true,"roster_available":true,"participant_count":1,"participants":[{"registration_id":"r1"}],"status":"completed"},true,"official",true],[{"count_available":true,"roster_available":true,"participant_count":1,"participants":[{"registration_id":"r1"}],"status":"completed"},false,"official",false],[{"count_available":true,"roster_available":true,"participant_count":1,"participants":[{"registration_id":"r1"}],"status":"completed"},true,"pre",true],[{"count_available":true,"roster_available":true,"participant_count":1,"participants":[{"registration_id":"r1"}],"status":"completed"},true,"ecard",true],[{"count_available":false,"roster_available":true,"participant_count":null,"participants":[],"status":"completed"},true,"official",false],[{"count_available":true,"roster_available":false,"participant_count":1,"participants":[{"registration_id":"r1"}],"status":"completed"},true,"official",false],[{"count_available":true,"roster_available":true,"participant_count":1,"participants":[],"status":"completed"},true,"ecard",false],[{"count_available":true,"roster_available":true,"participant_count":0,"participants":[],"status":"completed"},true,"official",true],[{"count_available":true,"roster_available":true,"participant_count":0,"participants":[],"status":"completed"},true,"ecard",false],[{"count_available":true,"roster_available":true,"participant_count":1,"participants":[{"registration_id":"r1"}],"status":"scheduled"},true,"official",false],[{"count_available":true,"roster_available":true,"participant_count":1,"participants":[{"registration_id":"r1"}],"status":"scheduled"},true,"pre",true],[null,true,"official",false]];
for(const [i,[row,ready,kind,expected]] of cases.entries())test('roster guard '+i,()=>assert.equal(canUseRoster(row&&{...row,registration_ids:row.participants.map(p=>p.registration_id)},ready,kind),expected));
test('unknown and inconsistent differ from known zero',()=>{assert.equal(rosterState({...current,count_available:false}),'unknown');assert.equal(rosterState({...current,participants:[]}),'inconsistent');assert.equal(rosterState({...current,participant_count:0,participants:[],registration_ids:[]}),'current')});

test('reject mismatched roster identity, repeated IDs, and stale reconciliation',()=>{
  assert.equal(rosterState({...current,registration_ids:['different']}),'inconsistent');
  assert.equal(rosterState({...current,participant_count:2,participants:[{registration_id:'r1'},{registration_id:'r1'}],registration_ids:['r1','r1']}),'inconsistent');
  assert.equal(rosterState({...current,source_observed_at:new Date(Date.now()-3600010).toISOString()}),'unknown');
});
test('printing stays bound to the selected class, newest request, and five-minute detail window',()=>{
  const ready={id:'fixture-a',request:4,loadedAt:100};
  assert.equal(rosterDetailCurrent(ready,'fixture-a',4,101),true);
  assert.equal(rosterDetailCurrent(ready,'fixture-b',4,101),false);
  assert.equal(rosterDetailCurrent(ready,'fixture-a',5,101),false);
  assert.equal(rosterDetailCurrent(ready,'fixture-a',4,300101),false);
});
test('instructor display distinguishes missing and conflicted relationships',()=>{
  assert.deepEqual(assignmentLabels({}),['Not verified','Assistant assignments not fully verified']);
  assert.deepEqual(assignmentLabels({instructor_assignment:{state:'assignment_conflict',lead_name:'Cannot assume',assistants_state:'verified',assistants:[]}}),['Assignment conflict — verify','None assigned']);
});
