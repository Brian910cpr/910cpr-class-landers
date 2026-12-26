import assert from 'node:assert/strict';
import {blsSkillsProof} from './bls-skills-room-b-proof.mjs';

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
