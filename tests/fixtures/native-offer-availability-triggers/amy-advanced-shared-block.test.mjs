// Isolated contract fixture: one Amy availability block, alternate ACLS/PALS entries.
// These are synthetic statuses, not production class or checkout operations.
import test from 'node:test';
import assert from 'node:assert/strict';
const liveStatus=new Set(['confirmed','registered','active']);
function sharedBlock(options, seats, instructorId, instant) {
  const group=options.filter(o=>o.instructorId===instructorId&&o.start===instant);
  const ids=new Set(group.map(o=>o.sessionId));
  const occupied=new Set(seats.filter(s=>s.authority==='landerware'&&liveStatus.has(s.status)&&ids.has(s.sessionId)).map(s=>s.sessionId));
  if(occupied.size>1)return {status:'conflict-review',publicOptions:[]};
  return {
    status:occupied.size?'seated':'available',
    publicOptions:group.filter(o=>o.public&&o.capacityRemaining>0&&(!occupied.size||occupied.has(o.sessionId)))
  };
}
const all=['acls-initial','acls-renewal','pals-initial','pals-renewal'].map(k=>({sessionId:k,instructorId:'amy-fixture',start:'2026-12-17T19:00:00Z',public:true,capacityRemaining:4}));
const result=(seats,options=all)=>sharedBlock(options,seats,'amy-fixture','2026-12-17T19:00:00Z');
const seat=(sessionId,status='registered',authority='landerware')=>({sessionId,status,authority});
test('empty authorized block can show all four options but is not four seated classes',()=>assert.deepEqual(result([]),{status:'available',publicOptions:all}));
test('first ACLS renewal seat withdraws both PALS and ACLS initial alternatives',()=>assert.deepEqual(result([seat('acls-renewal')]),{status:'seated',publicOptions:[all[1]]}));
test('first PALS seat withdraws both ACLS alternatives',()=>assert.deepEqual(result([seat('pals-initial')]),{status:'seated',publicOptions:[all[2]]}));
test('counting only canonical active seats ignores cancelled and legacy rows',()=>assert.deepEqual(result([seat('acls-initial','cancelled'),seat('pals-initial','registered','enrollware')]),result([])));
test('full winning class does not reopen sibling offers',()=>assert.deepEqual(result([seat('acls-renewal')],all.map(o=>o.sessionId==='acls-renewal'?{...o,capacityRemaining:0}:o)),{status:'seated',publicOptions:[]}));
test('two genuinely occupied alternatives request review with no new sales',()=>assert.deepEqual(result([seat('acls-renewal'),seat('pals-initial')]),{status:'conflict-review',publicOptions:[]}));
test('unlisted options never public and another block does not lock this one',()=>assert.equal(result([seat('another-time')],all.map(o=>o.sessionId==='pals-renewal'?{...o,public:false}:o)).publicOptions.length,3));
