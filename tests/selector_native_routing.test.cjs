const test=require('node:test'),assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');const path=require('node:path');
const api=require('../docs/assets/resolved-selector-availability.js');const root=path.resolve(__dirname,'..');
const caps=JSON.parse(execFileSync('python',['-B','-c','import json;from scripts.build_bls_block_schedule_pilot import selector_registration_capabilities;print(json.dumps(selector_registration_capabilities()))'],{cwd:root,encoding:'utf8'}));
const legacy=id=>'https://coastalcprtraining.enrollware.com/enroll?id='+id;
function row(id='15026275'){const c=caps.sessions[id];return {courseId:c.courseId,courseName:'Synthetic BLS',offerType:'seated_class',date:c.date,startTime:c.startTime,location:c.location,appointmentUrl:legacy(id),registrationUrl:legacy(id)};}
function request(action){assert.equal(action.mode,'unavailable');assert.equal(action.href,'/classes/');}
test('only previously approved sessions with exact course/day/time/public venue keep their own production checkout',()=>{
 assert.equal(Object.keys(caps.sessions).length,6);
 for(const id of Object.keys(caps.sessions)){const action=api.registrationAction(row(id),{},caps);assert.equal(action.mode,'native');assert.equal(action.href,'https://www.910cpr.com/register/?session='+id);assert.equal(new URL(action.href,'https://preview.pages.dev').origin,'https://www.910cpr.com');}
});
test('unsupported families and Skills without verified variant context receive context-specific requests, never external/dev fallbacks',()=>{
 for(const courseId of ['359474','209809','241108','209805','248288','448630','253768','252737','509474']){
  const c={...row(),courseId,appointmentUrl:legacy('14732872'),registrationUrl:legacy('14732872')};
  request(api.registrationAction(c,{pagePath:'/acls.html'},caps));
 }
});
test('unknown owned routes and incomplete, conflicting, closed or tampered identities fail to request',()=>{
 for(const patch of [{date:'2031-01-01'},{startTime:'23:59'},{location:'Different venue'},{courseId:'359474'},{offerType:'dynamic_appointment'},{isFull:true},{registration_status:'closed'},{appointmentUrl:legacy('15026275')+'&id=999'}, {appointmentUrl:'https://example.pages.dev/register/?session=15026275'}, {registrationUrl:'/register/?session=999'}, {registrationUrl:'/register/checkout/?session=15026275'}])request(api.registrationAction({...row(),...patch},{},caps));
 request(api.registrationAction({...row(),registrationUrl:'/register/?session=15026275&course=359474'},{},caps));
 request(api.registrationAction(row()));
});
test('explicit verified owned URL is canonicalized but does not authorize a different session',()=>{
 const c={...row(),registrationUrl:'/register/?session=15026275&course=209806'};assert.equal(api.registrationAction(c,{},caps).href,'https://www.910cpr.com/register/?session=15026275');
 request(api.registrationAction({...c,registrationUrl:'/register/?session=14996400'},{},caps));
});
test('actual eight family templates use the shared action and cannot bypass it through full-width Skills',()=>{
 const script=String.raw`
import json,re
from scripts import build_bls_block_schedule_pilot as g
result=[]
for family,config in g.load_block_schedule_page_configs().items():
 cid={'bls':'209806','acls':'241108','pals':'209805','heartsaver':'209809','uscg_first_aid_cpr_aed':'253768','arc':'248288','hsi':'448630','family_cpr':'252737'}[family]
 c=dict(courseId=cid,courseName='Synthetic class',offerType='seated_class',durationMinutes=120,displayStartTime='2:00 PM',location='Wilmington; Shipyard Blvd',appointmentUrl='https://coastalcprtraining.enrollware.com/enroll?id=999')
 slot=dict(startTime='14:00',displayStartTime='2:00 PM',courses=[c]);day=dict(date='2031-01-01',displayDate='January 1,2031',startTimes=[slot])
 p=dict(pageKey=family,pageConfig=config,dates=[day],counts={},generatedAt='2030-12-30T10:00:00-05:00',validUntil='2031-01-02T10:00:00-05:00')
 a=g.render_html(p);b=g.render_html(p)
 assert 'scheduleView:ResolvedSelectorAvailability.scheduleViewProof(' in a, family
 assert ('id="compare-toggle"' in a) == (family != 'family_cpr'), family
 if family != 'uscg_first_aid_cpr_aed':
  quote_key = family.replace('_', '-')
  assert f'href="/group-training.html#group-{quote_key}" aria-label="Get Quote for ' in a, family
 if family == 'heartsaver':
  assert 'Compare dates across Heartsaver courses' in a
 result.append(dict(family=family,stable=a==b,preview='const showSchedulePreview = true;' in a,action='ResolvedSelectorAvailability.registrationAction(course,' in a,version='resolved-selector-availability.js?v=20261202-email-requests-all1' in a,bypass="link.href = '/register/skills-session/?'" in a,registry=g.selector_registration_capabilities()))
print(json.dumps(result))
`;
 const rows=JSON.parse(execFileSync('python',['-B','-c',script],{cwd:root,encoding:'utf8',timeout:30000}));assert.equal(rows.length,8);
 for(const r of rows){assert.ok(r.stable,r.family);assert.ok(r.action,r.family);assert.ok(r.version,r.family);assert.equal(r.preview,r.family==='bls',r.family);assert.equal(r.bypass,false,r.family);assert.doesNotMatch(JSON.stringify(r.registry),/Room B|Shipyard Blvd - B/);}
});

function skillsRow(){const q=new URLSearchParams({course:'509474',date:'2026-11-20',startTime:'10:00',location:':: Wilmington; Shipyard Blvd',instructor:'Synthetic Instructor'});const url='https://www.910cpr.com/register/skills-session/?'+q;return {courseId:'509474',date:'2026-11-20',startTime:'10:00',location:'Wilmington; Shipyard Blvd',instructor:'Synthetic Instructor',publicSelectable:true,offerType:'dynamic_appointment',durationMinutes:45,schedulerConsumptionMinutes:60,cleanupBufferMinutes:15,availabilityBlockId:'synthetic-block',registrationUrl:url,appointmentUrl:url};}
function skillsContext(variant){return {pagePath:'/heartsaver.html',familyContext:'heartsaver',skillsContext:variant,skillsContextVerified:true};}
test('both verified Heartsaver Skills variants preserve exact context and canonical reservation-only route',()=>{
 for(const variant of ['cpr-aed','first-aid-cpr-aed']){const c=skillsRow(),a=api.registrationAction(c,skillsContext(variant),caps),u=new URL(a.href);assert.equal(a.mode,'skills-reservation');assert.equal(a.label,'Schedule skills session');assert.match(a.notice,/does not collect payment/);assert.equal(u.origin,'https://www.910cpr.com');assert.equal(u.searchParams.get('skillsContext'),variant);assert.equal(u.searchParams.get('context'),'heartsaver');for(const k of ['course','date','startTime','instructor'])assert.equal(u.searchParams.get(k),String(k==='course'?c.courseId:c[k]));assert.equal(u.searchParams.get('location'),c.location);}
});
test('Skills missing/mismatched variant, source identities or unsupported modes never bypass containment',()=>{
 const c=skillsRow(),ctx=skillsContext('first-aid-cpr-aed');
 for(const patch of [{skillsContext:''},{skillsContext:'arc-blended'},{familyContext:'arc'},{skillsContextVerified:false},{pagePath:'/arc.html'}])request(api.registrationAction(c,{...ctx,...patch},caps));
 for(const suffix of ['&skillsContext=cpr-aed&context=heartsaver','&context=heartsaver','&skillsContext=cpr-aed','&date=2026-11-21','&unknown=x'])request(api.registrationAction({...c,registrationUrl:c.registrationUrl+suffix},ctx,caps));
 for(const patch of [{publicSelectable:false},{location:'Other venue'},{instructor:'Other Instructor'},{durationMinutes:120},{isFull:true},{offerType:'unknown'},{courseId:'344085'},{registrationUrl:'https://preview.pages.dev/register/skills-session/'}])request(api.registrationAction({...c,...patch},ctx,caps));
 request(api.registrationAction(c,{},caps));
});

test('customer publication hides unsupported starts in a batch without hiding a verified native offer',()=>{
 const keep=row('14996400'), rejected={...keep,offerType:'dynamic_appointment'};
 const dates=[{date:keep.date,startTimes:[{startTime:keep.startTime,courses:[rejected,keep]},
   {startTime:'12:30',courses:[rejected]}]}];
 const out=api.datesForPublication(dates,'2026-12-02T23:59:59-05:00',Date.parse('2026-11-29T10:00:00-05:00'),caps);
 assert.deepEqual(out[0].startTimes,[{startTime:keep.startTime,courses:[keep]}]);
});

test('only fresh, publisher-proven BLS preview rows offer an email request; payment admission stays unchanged',()=>{
 const keep=row('14996400'), preview={...keep,offerType:'dynamic_appointment',courseFamily:'BLS',startTime:'12:30',availabilityBlockId:'published-block',durationMinutes:120};
 const end='2026-12-02T23:59:59-05:00', before=Date.parse('2026-11-29T10:00:00-05:00');
 const proof=api.scheduleViewProof({publicPage:'docs/bls.html',generatedAt:new Date(before).toISOString(),validUntil:end,
   liveAvailabilityGuard:{enabled:true,renderedDates:[keep.date],sourceBlocksUsed:['published-block']}},'/bls.html');
 const o={showSchedulePreview:true,pagePath:'/bls.html',scheduleView:proof},ctx={...o,instant:before};
 const rejected=[{...preview,publicSelectable:false},{...preview,status:'closed'},{...preview,isFull:true},
   {...preview,isPrivate:true},{...preview,publicVisible:false},{...preview,status:'unlisted'},
   {...preview,isHidden:true},{...preview,visibility:'private'},{...preview,registrationStatus:'open',status:'unlisted'},
   {...preview,availabilityBlockId:'unproven'},
   {...preview,validUntil:new Date(before).toISOString()}];
 const dates=[{date:keep.date,startTimes:[{startTime:keep.startTime,courses:[keep]},{startTime:'12:30',courses:[preview,...rejected]}]}];
 assert.equal(api.datesForPublication(dates,end,before,caps)[0].startTimes.length,1);
 assert.deepEqual(api.datesForPublication(dates,end,before,caps,o)[0].startTimes[1].courses,[preview]);
 assert.equal(api.datesForPublication(dates,end,Date.parse(end)+1,caps,o)[0].startTimes.length,1);
 assert.equal(api.datesForPublication(dates,end,before,caps,{...o,scheduleView:null})[0].startTimes.length,1);
 assert.equal(api.registrationAction(keep,ctx,caps).mode,'native');
 const action=api.registrationAction(preview,ctx,caps);
 assert.equal(action.mode,'schedule-preview');const u=new URL(action.href);assert.equal(u.protocol,'mailto:');assert.equal(u.pathname,'brian@910cpr.com');assert.equal(action.label,'Request by email');assert.match(action.notice,/not a reservation/);assert.match(u.searchParams.get('body'),/Date: 2026-12-01\r\nStart: 12:30 Eastern/);
 for(const bad of rejected) request(api.registrationAction(bad,ctx,caps));
 request(api.registrationAction(preview,{...ctx,scheduleView:null},caps));
 request(api.registrationAction(preview,{...ctx,instant:before+46*60*1000},caps));
 request(api.registrationAction(preview,{...ctx,pagePath:'/pals.html'},caps));
});

test('each existing skills context survives the same projection that guards the calendar and click',()=>{
 const t=Date.parse('2026-11-19T12:00:00Z'), lease='2026-11-19T12:15:00Z';
 for(const [family,variant] of [['heartsaver','first-aid-cpr-aed'],['heartsaver','cpr-aed'],['arc','arc-blended'],['hsi','hsi-blended']]){
  const course={...skillsRow(),courseFamily:family,validUntil:lease};
  const ctx={pagePath:'/'+family+'.html',familyContext:family,skillsContext:variant,skillsContextVerified:true};
  const dates=[{date:course.date,startTimes:[{startTime:course.startTime,courses:[course]}]}];
  assert.equal(api.datesForPublication(dates,lease,t,caps,ctx).length,1,family);
  const target=new URL(api.registrationAction(course,ctx,caps).href);
  assert.equal(target.searchParams.get('context'),family);
  assert.equal(target.searchParams.get('skillsContext'),variant);
  assert.equal(api.datesForPublication(dates,lease,t,caps,{...ctx,skillsContextVerified:false}).length,0);
  assert.equal(api.datesForPublication(dates,lease,t,caps,{...ctx,skillsContext:'unsupported'}).length,0);
  assert.equal(api.datesForPublication(dates,lease,Date.parse(lease),caps,ctx).length,0);
 }
});


test('ACLS availability provides a seat request only for guarded published evidence', () => {
 const date='2031-01-01', startTime='14:00', pagePath='/acls.html', instant=Date.parse(date+'T13:00:00Z');
 const row={courseId:'209818', courseFamily:'ACLS',date,startTime,location:'Wilmington; Shipyard Blvd',
   offerType:'seated_class', instructor:'Fixture',durationMinutes:120,availabilityBlockId:'seated:321',
   registrationUrl:'https://coastalcprtraining.enrollware.com/enroll?id=321'};
 const dynamic={...row,offerType:'dynamic_appointment',availabilityBlockId:'test-window'};
 const payload={publicPage:'docs'+pagePath, generatedAt:date+'T12:59:00Z',validUntil:date+'T13:10:00Z',
   liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['seated:321','test-window']}};
 const opts={pagePath,scheduleView:api.scheduleViewProof(payload,pagePath)};
 const all=[row,dynamic,{...row,availabilityBlockId:'seated:999'},{...row,registrationStatus:'closed'},
   {...row,publicSelectable:false},{...row,location:'Private venue'},{...row,courseId:'509474'},{...row,isPrivate:true},
   {...row,startTime:'15:00'},{...row,courseFamily:'PALS'},{...row,isFull:true}];
 const dates=[{date,startTimes:[{startTime,courses:all}]}];
 const rows=(at,options=opts) => api.datesForPublication(dates,payload.validUntil,at,caps,options)
   .flatMap(d=>d.startTimes.flatMap(s=>s.courses));
 assert.deepEqual(rows(instant),[row,dynamic]);
 assert.deepEqual(rows(instant+11*60*1000),[row]);
 assert.deepEqual(rows(instant+60*60*1000),[]);
 assert.deepEqual(rows(instant,{...opts,pagePath:'/courses/uscg-first-aid-cpr-aed.html'}),[]);
 assert.equal(api.scheduleViewProof(payload,'/pals.html'),null);
 assert.equal(api.scheduleViewProof({...payload,liveAvailabilityGuard:{...payload.liveAvailabilityGuard,enabled:false}},pagePath),null);
 for (const c of [row,dynamic]) {
   const act=api.registrationAction(c,{...opts,instant},caps);
   assert.equal(act.mode,'schedule-email-request'); assert.match(act.href,/^mailto:brian@910cpr.com/); assert.equal(act.label,'Request by email');
   assert.match(act.notice,/not reserved until 910CPR confirms/i);
 }
});

test('fresh public Heartsaver slots expose an email request, not a fake checkout',()=>{
 const date='2031-01-01', startTime='14:00', pagePath='/heartsaver.html', instant=Date.parse(date+'T13:00:00Z');
 const dynamic={courseId:'209809', courseName:'AHA Heartsaver First Aid CPR AED', courseFamily:'HEARTSAVER',date,startTime,
   location:'Wilmington; Shipyard Blvd',offerType:'dynamic_appointment',durationMinutes:120,
   availabilityBlockId:'fixture-window',appointmentUrl:'https://coastalcprtraining.enrollware.com/enroll?id=999'};
 const payload={publicPage:'docs'+pagePath,generatedAt:date+'T12:59:00Z',validUntil:date+'T13:10:00Z',
   liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['fixture-window','seated:321']}};
 const opts={pagePath,instant,scheduleView:api.scheduleViewProof(payload,pagePath)};
 const result=api.registrationAction(dynamic,opts,caps);
 assert.equal(result.mode,'schedule-email-request');assert.equal(result.label,'Request by email');
 assert.match(result.notice,/not reserved until 910CPR confirms/);
 const url=new URL(result.href);
 assert.equal(url.protocol,'mailto:');assert.equal(url.pathname,'brian@910cpr.com');
 assert.match(url.searchParams.get('subject'),/Heartsaver class request: 2031-01-01 14:00/);
 assert.match(url.searchParams.get('body'),/Course ID: 209809\r\nDate: 2031-01-01\r\nStart: 14:00 Eastern/);
 assert.doesNotMatch(result.href,/enrollware|\/register\//i);
 assert.equal(api.datesForPublication([{date,startTimes:[{startTime,courses:[dynamic]}]}],payload.validUntil,instant,caps,opts).length,1);
 for(const bad of [{isPrivate:true},{isFull:true},{registrationStatus:'closed'},{courseId:'509474'},
                   {availabilityBlockId:'unknown'},{location:'Private venue'}])
   assert.notEqual(api.registrationAction({...dynamic,...bad},opts,caps).mode,'schedule-email-request');
 assert.notEqual(api.registrationAction(dynamic,{...opts,scheduleView:null},caps).mode,'schedule-email-request');
 assert.notEqual(api.registrationAction(dynamic,{...opts,instant:Date.parse(payload.validUntil)},caps).mode,'schedule-email-request');
 const seated={...dynamic,offerType:'seated_class',availabilityBlockId:'seated:321',instructor:'Fixture'};
 assert.equal(api.registrationAction(seated,opts,caps).mode,'schedule-email-request');
 assert.equal(api.registrationAction(seated,{...opts,instant:Date.parse(payload.validUntil)},caps).mode,'schedule-email-request');
});

test('request fallback covers all family pages without promoting generic offers to USCG',()=>{
 const date='2031-01-01', startTime='14:00', instant=Date.parse(date+'T13:00:00Z');
 for(const [pagePath,courseFamily,courseId] of [
  ['/bls.html','BLS','209806'],['/acls.html','ACLS','209818'],['/pals.html','PALS','209805'],
  ['/heartsaver.html','HEARTSAVER','209809'],['/family-cpr.html','HEARTSAVER','252737'],
  ['/arc.html','ARC','248288'],['/hsi.html','HSI','463743'],
 ]) {
   const c={courseId,courseFamily,date,startTime,location:'Wilmington; Shipyard Blvd',offerType:'seated_class',
    instructor:'Fixture',durationMinutes:120,availabilityBlockId:'seated:321'};
   const payload={publicPage:'docs'+pagePath,generatedAt:date+'T12:59:00Z',validUntil:date+'T13:10:00Z',
    liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['seated:321']}};
   const opts={pagePath,instant,scheduleView:api.scheduleViewProof(payload,pagePath)};
   const action=api.registrationAction(c,opts,caps);
   assert.equal(action.mode,'schedule-email-request',pagePath);
   assert.match(action.notice,/^Scheduled class/);
   assert.match(new URL(action.href).searchParams.get('body'),/seat in this scheduled class/);
   assert.notEqual(api.registrationAction({...c,isPrivate:true},opts,caps).mode,'schedule-email-request');
   assert.notEqual(api.registrationAction(c,{...opts,pagePath:'/courses/uscg-first-aid-cpr-aed.html'},caps).mode,'schedule-email-request');
 }
});


test('explicit non-public evidence blocks even an allowlisted native or verified skills action',()=>{
 const flags=[{isPrivate:true},{isHidden:true},{isUnlisted:true},{publicVisible:false},{publicSelectable:false},{visibility:'private'},{status:'unlisted'},{registrationStatus:'open',status:'hidden'}];
 for(const flag of flags){
  const native={...row(),...flag};request(api.registrationAction(native,{},caps));
  const skills={...skillsRow(),...flag};request(api.registrationAction(skills,skillsContext('first-aid-cpr-aed'),caps));
  const dates=[{date:native.date,startTimes:[{startTime:native.startTime,courses:[native]}]}];
  assert.equal(api.datesForPublication(dates,'2030-01-01T00:00:00Z',Date.parse('2026-11-19T12:00:00Z'),caps).length,0);
 }
 assert.equal(api.registrationAction(row(),{},caps).mode,'native');
 assert.equal(api.registrationAction(skillsRow(),skillsContext('first-aid-cpr-aed'),caps).mode,'skills-reservation');
});
