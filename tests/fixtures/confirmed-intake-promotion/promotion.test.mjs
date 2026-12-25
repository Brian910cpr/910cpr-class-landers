import assert from "node:assert/strict";
import test from "node:test";
import {promotionDecision} from "./promotion.mjs";
const startsAt="2030-01-02T13:30:00Z", endsAt="2030-01-02T15:30:00Z";
const now=Date.parse(startsAt)-15*60_000;
const session={id:"synthetic-class",revision:"synthetic-revision",source:"confirmed_booking_intake",
 recordScope:"operational",status:"scheduled",backend:"landerware",visibility:"private",
 registrationStatus:"closed",courseKey:"synthetic-renewal",locationKey:"synthetic-office",
 instructorId:"synthetic-instructor",startsAt,endsAt,capacity:12};
const proof={sessionId:session.id,revision:session.revision,workspaceExact:true,
 privacyBasis:"verified_regular_company_location",explicitlyPrivate:false,onsiteAtClient:false,
 courseKey:session.courseKey,locationKey:session.locationKey,instructorId:session.instructorId,
 startsAt,endsAt,observedAt:new Date(now-1000).toISOString(),locationOwnedActive:true,
 roomVerified:true,instructorEligible:true,noOverlap:true,authorityCurrent:true,
 seatCountVerified:true,capacity:12,activeSeats:1};
test("a regular seated class stays requestable up to start without promising checkout",()=>{
 for (const ms of [now,Date.parse(startsAt)-1000]){
  const current={...proof,observedAt:new Date(ms).toISOString(),corporatePaid:true,internalNotes:"must not be returned"};
  assert.deepEqual(promotionDecision(session,current,ms),{eligible:true,requestOnly:true});
 }
 assert.equal(promotionDecision(session,{...proof,observedAt:startsAt},Date.parse(startsAt)).reason,"class_already_started");
});
test("explicitly private, onsite, or ambiguous privacy remains private",()=>{
 for(const patch of [{privacyBasis:undefined},{explicitlyPrivate:true},{explicitlyPrivate:undefined},{onsiteAtClient:true}]){
  assert.equal(promotionDecision(session,{...proof,...patch},now).reason,"privacy_not_verified");
 }
});
test("incomplete schedule, expired proof, stale identity, or conflicting reservations do not promote",()=>{
 for(const patch of [{noOverlap:false},{workspaceExact:false},{roomVerified:false},{authorityCurrent:false},
   {instructorEligible:false},{revision:"different"},{courseKey:"alternate"},{observedAt:new Date(now-120001).toISOString()}]){
  assert.equal(promotionDecision(session,{...proof,...patch},now).eligible,false);
 }
});
test("never promotes an empty, full, unverified, or mismatched capacity class",()=>{
 for(const patch of [{activeSeats:0},{activeSeats:12},{seatCountVerified:false},{capacity:20}]){
  assert.equal(promotionDecision(session,{...proof,...patch},now).reason,"no_verified_remaining_seat");
 }
 assert.equal(promotionDecision({...session,status:"canceled"},proof,now).reason,"outside_intake_scope");
 assert.equal(promotionDecision({...session,visibility:"public",registrationStatus:"open"},proof,now).reason,"already_public");
});
