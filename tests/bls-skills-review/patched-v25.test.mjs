import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {blsSkillsProof} from '../helpers/bls-skills-room-b-proof.mjs';
const {genericCheckout} = await import(pathToFileURL(resolve(process.argv[2],'public-registration/generic.mjs')));

const now=Date.parse('2026-12-26T04:32:00Z'), generatedAt='2026-12-26T04:31:36Z',
  validUntil='2026-12-26T04:46:31Z', date='2027-01-08', startTime='14:30',
  instructor='Brian Ennis',location='Wilmington; Shipyard Blvd';
const policy={enabled:true,scope:'brian-shipyard-b.v1'};
const selection={course:'210549',skillsContext:'bls-skills',date,startTime,instructor,location};
const row={offerType:'dynamic_appointment',courseFamily:'BLS',date,startTime, instructor,location,resource:location,
  availabilityBlockId:'same-room-block',validUntil};
const skills={...row,courseId:'210549',durationMinutes:45,cleanupBufferMinutes:15,setupBufferMinutes:0,schedulerConsumptionMinutes:60,
  occupiedUntil:'2027-01-08T15:30:00-05:00'};
const witness={...row,courseId:'359474',authority:'native-full-course.v2',nativeScopeId:policy.scope,
  publicSelectable:true,sourceSessionIds:[],selectionId:'native-full:'+'a'.repeat(64),
  proofObservedAt:'2026-12-26T04:31:31Z',occupiedUntil:'2027-01-08T17:00:00-05:00'};
const feed=(courses)=>({schemaVersion:'selector-resolved-availability.v1',pageKey:'bls',publicPage:'docs/bls.html',
  generatedAt,validUntil,liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:[row.availabilityBlockId]},
  dates:[{date,startTimes:[{startTime,courses}]}]});
const valid=blsSkillsProof(feed([skills,witness]),selection,now,policy);
assert.equal(valid.courseNumber,'509474');
assert.equal(valid.context,'bls-skills');
assert.equal(valid.resource,':: Wilmington; Shipyard Blvd - B');
assert.equal(valid.endsAt,'2027-01-08T20:15:00.000Z');
assert.equal(valid.consumptionEndsAt,'2027-01-08T20:30:00.000Z');
assert.equal(valid.validUntil,'2026-12-26T04:46:31.000Z');
for(const rows of [
  [skills], [witness], [skills,skills,witness],
  [skills,{...witness,authority:'legacy'}],
  [skills,{...witness,availabilityBlockId:'other-block'}],
  [skills,{...witness,instructor:'Other Instructor'}],
  [skills,{...witness,occupiedUntil:'2027-01-08T15:29:00-05:00'}],
  [skills,{...witness,proofObservedAt:'2026-12-26T03:00:00Z'}],
  [{...skills,cleanupBufferMinutes:0},witness],
]) assert.equal(blsSkillsProof(feed(rows),selection,now,policy),null);
assert.equal(blsSkillsProof(feed([skills,witness]),selection,now),null);
assert.equal(blsSkillsProof(feed([skills,witness]),selection,Date.parse(validUntil),policy),null);
assert.equal(blsSkillsProof(feed([skills,witness]),{...selection,skillsContext:'arc-blended'},now,policy),null);
assert.equal(blsSkillsProof(feed([skills,witness]),{...selection,course:'359474'},now,policy),null);
assert.equal(blsSkillsProof(feed([skills,witness]),{...selection,startTime:'15:30'},now,policy),null);

const checkoutModel=async()=>{
 const calls=[];
 const base={profile:{profile_key:'native_bls_skills_only',active:true,version:1,course_id:'skills-session-only',display_name:'Skills Session Only',registration_mode:'native_public_checkout', form_schema:{schemaVersion:'native-checkout.form.v1',allowed_contexts:['bls-skills'],max_students:2,inventory_kind:'leased_skills_v1',default_choices:['skills_only'],fields:[{key:'online_completed',wire:'onlineCompleted',type:'checkbox',required:true}],
 option_groups:[{key:'learning_path',type:'radio',required:true,price_mode:'course_total',choices:[{key:'skills_only',label:'Skills Only',catalog_keys:[],bindings:{learningPath:'skills-only'}}]}],driver_rules:[{driver:'native_order'}]}},physicalCourseId:'509474'};
 let enabled=false, parked=null, remaining=2;
 const endpoint=genericCheckout({ now:()=>now,blsSkillsEnabled:()=>enabled,
  publication:async()=>{calls.push('publication');return feed([skills,witness])},
  catalog:async()=>({unit_amount:5500,currency:'usd',addons:[]}),
  rpc:async(name,args)=>{
   calls.push(name);
   if(name==='native_checkout_profile')return structuredClone(base);
   if(name==='bls_skills_seated_offer')return parked;
   if(name==='skills_session_native_option')return remaining ? {capacity:2,targetSessionId:parked?'canonical-id':null} : null;
   if(name==='landerware_public_seat_state')return {remaining};
   if(name==='native_checkout_receipt')throw Error('reservation_not_found');
   if(name==='reserve_native_checkout_order'){
    assert.equal(args.p_expected_total,5500);
    assert.equal(args.p_students[0].onlineCompleted,true);
    assert.equal(args.p_students[0].addons.length,0);
    assert.equal(args.p_context,'bls-skills');
    return {status:'held'};
   }
   throw Error('unexpected_rpc:'+name);
  }});
 const off=await endpoint.model(selection).catch(e=>({error:e.message}));
 assert.equal(off.error,'native_registration_unavailable');
 assert.equal(calls.length,0);
 enabled=true;
 const first=await endpoint.model(selection);
 assert.equal(first.session.remainingSeats,2);assert.equal(first.profile.baseCents,5500);
 const held=await endpoint.reserve('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',{selection:first.selection,profileKey:'native_bls_skills_only',profileVersion:1,students:[{fields:{online_completed:true},selectedChoices:['skills_only']}]});
 assert.equal(held.receipt.status,'held');
 parked={...blsSkillsProof(feed([skills,witness]),selection,now,policy),offerType:'seated_class',sourceSessionId:'canonical-id'};
 remaining=1;calls.length=0;
 const second=await endpoint.model(first.selection);
 assert.equal(second.session.remainingSeats,1);assert.equal(calls.includes('publication'),false);
 remaining=0;
 const full=await endpoint.model(first.selection).catch(e=>({error:e.message}));
 assert.equal(full.error,'session_not_available');
};
await checkoutModel();
