const test = require('node:test');
const assert = require('node:assert/strict');
const { choices, verifiedSession } = require('../docs/assets/course-checkout.js');
const now=Date.parse('2030-06-01T10:00:00Z');
const row={session_id:'123',course_id:'209806',course_number:'209806',course_name:'BLS Initial',
 public_direct_booking:true,registration_status:'open',session_status:'active',visibility:'public',
 start_at:'2030-06-02T10:00:00-04:00',end_at:'2030-06-02T12:00:00-04:00',location_display:':: Wilmington; Shipyard Blvd'};
test('one course needs no date-specific config as new valid rows are published',()=>{
 const next={...row,session_id:'456',start_at:'2030-06-03T10:00:00-04:00',end_at:'2030-06-03T12:00:00-04:00'};
 assert.deepEqual(choices({sessions:[next,row]},'209806',now).map(x=>x.id),['123','456']);
});
test('different course versions, private, full, expired, ambiguous and malformed dates are not shown',()=>{
 for(const change of [{course_number:'359474'},{course_id:'359474'},{visibility:'private'},
 {available_seats:0},{is_full:true},{registration_status:'closed'},{session_status:'canceled'},
 {start_at:'2030-06-02T10:00'},{start_at:'2030-05-01T10:00:00-04:00'},
 {location_display:''},{public_direct_booking:false},{session_id:'../../start'}]){
  assert.deepEqual(choices([{...row,...change}],'209806',now),[],JSON.stringify(change));
 }
 assert.deepEqual(choices([row,{...row,visibility:'private'}],'209806',now),[]);
 assert.deepEqual(choices([row],'209818',now),[]);
});
test('recheck requires matching course, ID, time, venue and authoritative price',()=>{
 const [choice]=choices([row],'209806',now);
 const s={...choice,price:75,currency:'usd'};
 assert.equal(verifiedSession(s,choice),true);
 for(const change of [{price:null},{price:'75'},{currency:'eur'},{courseId:'359474'},{id:'345'},
 {endsAt:'2030-06-02T11:30:00-04:00'},{location:'other'}]){
  assert.equal(verifiedSession({...s,...change},choice),false,JSON.stringify(change));
 }
});
