import {test} from 'node:test';
import assert from 'node:assert/strict';
import {physicalCourse,routeScheduled,advancedMarker} from './fixtures/advanced-scheduled-routing.mjs';
const id='11111111-1111-4111-8111-111111111111', session='lw-'+id;
for(const [course_key,course] of Object.entries({'aha-acls-provider-initial':'241108','aha-acls-provider-renewal':'209818','aha-pals-provider':'209805','aha-pals-provider-renewal':'251496'})){
 test(course_key+' requires verified identity and capacity',async()=>{
  const row={courses:{course_key},id,external_class_id:session,registration_backend:'landerware',registration_status:'open',visibility:'public',status:'scheduled'};
  const rpc=async(name,args)=>{
   assert.equal(name,'native_advanced_checkout_identity');
   assert.deepEqual(args,{p_session_id:id,p_require_ready:true});
   return course;
  };
  assert.equal(await physicalCourse(row,session,true,rpc),course);
  assert.ok(advancedMarker({course_number:course}));
  for(const patch of [{visibility:'private'},{registration_status:'closed'},{status:'cancelled'},{external_class_id:'other'},{registration_backend:'legacy'}])
   await assert.rejects(physicalCourse({...row,...patch},session,true,rpc),/session_not_open/);
  await assert.rejects(physicalCourse(row,session,false,rpc),/session_not_open/);
  await assert.rejects(physicalCourse(row,session,true,async()=>null),/session_not_open/);
  const m={packet:{physicalCourseId:course},view:{profileKey:'native_advanced_'+course+'_draft'},selection:{course,session},context:'',session:{capacity:4,remainingSeats:2,startsAt:'2030-01-14T19:00Z',endsAt:'2030-01-14T23:00Z'}};
  assert.equal(routeScheduled(m,true,0),'reserve_native_advanced_checkout_order');
  assert.throws(()=>routeScheduled(m),/native_registration_unavailable/);
  for(const patch of [{capacity:5},{remainingSeats:0},{remainingSeats:5},{endsAt:null},{startsAt:'bad'}])
   assert.throws(()=>routeScheduled({...m,session:{...m.session,...patch}},true,0),/native_registration_unavailable/);
 });
}
test('ordinary BLS keeps existing path',()=>{
 assert.equal(routeScheduled({packet:{physicalCourseId:'359474'},view:{profileKey:'native_bls_359474_v1'},selection:{course:'359474'}}),'reserve_native_checkout_order');
});

function visibleAdvancedIds(group) {
  // Server-only, single verified cohort. Unknown is never treated as empty.
  if (!Array.isArray(group) || group.length !== 4) return [];
  const ids = new Set(), courses = new Set(['241108','209818','209805','251496']);
  const slot = group[0]?.slot;
  if (!slot || typeof slot !== 'string') return [];
  for (const row of group) {
    if (!row?.id || typeof row.id !== 'string' || ids.has(row.id) || row.slot !== slot ||
        !courses.delete(row.course) || row.verified !== true || row.capacity !== 4 ||
        !Number.isInteger(row.occupied) || row.occupied < 0 || row.occupied > row.capacity ||
        row.unresolved !== false) return [];
    ids.add(row.id);
  }
  const occupied = group.filter(row => row.occupied > 0);
  return (occupied.length ? occupied.length === 1 ? occupied : [] : group)
    .filter(row => row.occupied < row.capacity).map(row => row.id);
}

// Review-only publisher contract. Never close sibling records to hide a competing offer.
test('verified cohort keeps selling the seated class, never its conflicting siblings',()=>{
  const rows=['241108','209818','209805','251496'].map((course,i)=>({
    id:'id'+i,slot:'one-verified-instructor-room-and-interval',course,capacity:4,verified:true,unresolved:false
  }));
  for(let k=0;k<625;k++){
    const g=rows.map((r,i)=>Object.freeze({...r,occupied:Math.floor(k/5**i)%5}));
    const expected=g.filter(x=>x.occupied<4&&g.every(y=>x===y||!y.occupied)).map(x=>x.id);
    assert.deepEqual(visibleAdvancedIds(Object.freeze(g)),expected);
    for(const patch of [{verified:false},{unresolved:true},{slot:'other'},{course:'209818'},
      {occupied:null},{capacity:1},{id:'id1'},{occupied:-1},{occupied:1.5},{occupied:5}])
      assert.deepEqual(visibleAdvancedIds([{...g[0],...patch},...g.slice(1)]),[]);
    assert.deepEqual(visibleAdvancedIds(g.slice(1)),[]);
  }
});
