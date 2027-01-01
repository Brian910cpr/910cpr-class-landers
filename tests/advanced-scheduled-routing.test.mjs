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
