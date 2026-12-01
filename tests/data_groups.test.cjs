const {test}=require('node:test'), a=require('node:assert/strict');
const {indexSessions, group, day, add}=require('../docs/admin/data-groups.js');
const id=n=>'11111111-1111-4111-8111-'+(''+n).padStart(12,'0');
const s=(n,more)=>({session_id:id(n),start_at:'2026-12-01T02:30:00Z',course_name:'BLS',organization_name:'GE',...more});
test('uses Eastern date and includes the selected end day by advancing an ISO day',()=>{
  a.equal(day('2026-12-01T02:30:00Z'),'2026-11-30');a.equal(add('2026-12-31',1),'2027-01-01');
});
test('joins only exact canonical IDs and never uses external schedule IDs',()=>{
  const rows=indexSessions([s(1),s(2,{external_class_id:'1234'}),{session_id:null}], [{id:id(1),instructor_name:'Amy',lead_instructor_id:id(11),organization_id:id(17)}],[{internal_id:id(4),external_class_id:'1234',instructor_name:'Falsely matched'}]);
  a.equal(rows.length,2);a.equal(rows[0].instructor,'Amy');a.equal(rows[1].instructor,'');
  a.equal(group(rows,'client')[0].id,id(17));
  a.equal(group(rows,'date').length,1);
  a.equal(group(rows,'session').length,2);
});
test('participant identities are not merged by name and unknown rosters do not surface',()=>{
  const participant=n=>({customer_id:id(n),display_name:'Same Name'});
  const rows=[s(1,{roster_available:true,participants:[participant(3),participant(3),participant(4)]}),s(2,{roster_available:false,participants:[participant(5)]})];
  const result=group(rows,'participant');a.deepEqual(result.map(x=>x.id),[id(3),id(4)]);a.equal(result[0].rows.length,1);
});
test('ambiguous secondary data does not override canonical absence',()=>{
  const [r]=indexSessions([s(1)],[{id:id(1),instructor_name:'Amy'},{id:id(1),instructor_name:'Brian'}],[]);
  a.equal(r.instructor,'');
});
