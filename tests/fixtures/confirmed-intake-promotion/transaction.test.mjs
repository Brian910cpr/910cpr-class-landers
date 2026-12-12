import assert from "node:assert/strict";
import test from "node:test";
import {applyReviewedPromotion} from "./transaction.mjs";
const at = Date.parse("2030-01-02T13:00:00Z");
const startsAt="2030-01-02T13:30:00Z", endsAt="2030-01-02T15:30:00Z";
const input={sessionId:"synthetic",expectedRevision:"rev-1",visibility:"public",explicitlyPrivate:false};
const session={id:input.sessionId,revision:input.expectedRevision,source:"confirmed_booking_intake",
recordScope:"operational",status:"scheduled",backend:"landerware",visibility:"private",registrationStatus:"closed",
startsAt,endsAt,instructorId:"fixture",locationKey:"fixture",courseKey:"fixture",capacity:2};
const proof={sessionId:session.id,revision:session.revision,workspaceExact:true,
privacyBasis:"verified_regular_company_location",explicitlyPrivate:false,onsiteAtClient:false,
courseKey:session.courseKey,locationKey:session.locationKey,instructorId:session.instructorId,startsAt,endsAt,
observedAt:"2030-01-02T12:59:30Z",locationOwnedActive:true,roomVerified:true,instructorEligible:true,noOverlap:true,
authorityCurrent:true,authorityRevision:"fixture-schedule-revision",seatCountVerified:true,activeSeats:1,capacity:2};
const fixture=(row=session,reviews=proof,writeResult=true)=>{
 const log=[];
 return {log,clock:()=>at,withLockedSession:async (id,run)=>{
  log.push(["lock",id]);
  return run({
   readSession:async()=>{log.push("read");return row},
   readTrustedReview:async()=>{log.push("proof");return reviews},
   compareAndSet:async p=>{log.push(p);return writeResult},
  });
 }};
};
test("only visibility and a separate request-only grant change under the exact revision",async()=>{
 const f=fixture();
 assert.deepEqual(await applyReviewedPromotion(input,f),{status:"request_open"});
 assert.deepEqual(f.log,[["lock",session.id],"read","proof",{
  id:session.id,revision:session.revision,expectVisibility:"private",expectRegistrationStatus:"closed",
  expectAuthorityRevision:proof.authorityRevision,expectSeatCount:1,expectCapacity:2,expectStartsAt:startsAt,
  changes:{visibility:"public"},requestGrant:{channel:"email_only",nativeCheckout:false},audit:{eventType:"public_request_reviewed",requestedRoute:"email_only"},
 }]);
});
test("trusted private evidence beats caller-provided fields",async()=>{
 const f=fixture(session,{...proof,explicitlyPrivate:true});
 assert.deepEqual(await applyReviewedPromotion(input,f),{status:"privacy_not_verified"});
 assert.deepEqual(f.log,[["lock",session.id],"read","proof"]);
});
test("revision changes or a concurrent write never report success",async()=>{
 const f=fixture({...session,revision:"rev-2"});
 assert.deepEqual(await applyReviewedPromotion(input,f),{status:"revision_changed"});
 assert.deepEqual(f.log,[["lock",session.id],"read"]);
 const raced=fixture(session,proof,false);
 assert.deepEqual(await applyReviewedPromotion(input,raced),{status:"revision_changed"});
});
test("already open and full do not write",async()=>{
 for(const f of [fixture({...session,visibility:"public",registrationStatus:"open"}),fixture(session,{...proof,activeSeats:2})]){
  assert.notEqual((await applyReviewedPromotion(input,f)).status,"request_open");
  assert.deepEqual(f.log,[["lock",session.id],"read","proof"]);
 }
});

test("seat and source changes independently fence a stale class revision",async()=>{
 for(const field of ["expectSeatCount","expectAuthorityRevision"]){
  const opts={clock:()=>at,withLockedSession:async (_,run)=>run({
   readSession:async()=>session,readTrustedReview:async()=>proof,
   compareAndSet:async predicate=>{
    const current={expectSeatCount:1,expectAuthorityRevision:proof.authorityRevision,
      [field]:field==="expectSeatCount"?2:"new-schedule-revision"};
    return predicate.expectSeatCount===current.expectSeatCount &&
      predicate.expectAuthorityRevision===current.expectAuthorityRevision;
   },
  })};
  assert.equal((await applyReviewedPromotion(input,opts)).status,"revision_changed");
 }
 const noVersion=fixture(session,{...proof,authorityRevision:undefined});
 assert.equal((await applyReviewedPromotion(input,noVersion)).status,"authority_revision_missing");
 assert.deepEqual(noVersion.log,[["lock",session.id],"read","proof"]);
});
