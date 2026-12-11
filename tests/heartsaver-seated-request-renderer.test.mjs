import assert from "node:assert/strict";
import test from "node:test";
import api from "../docs/assets/resolved-selector-availability.js";

const generatedAt="2026-12-11T06:25:00Z", expiry="2026-12-11T06:30:00Z";
const validUntil="2026-12-11T06:35:00Z", instant=Date.parse("2026-12-11T06:29:00Z");
const date="2026-12-16", startTime="10:30", pagePath="/heartsaver.html";
const course={date,startTime,courseId:"209809",courseFamily:"HEARTSAVER",courseName:"Heartsaver FA CPR AED",
  durationMinutes:120,location:"Wilmington; Shipyard Blvd",instructor:"Synthetic lead",offerType:"seated_class",
  publicSelectable:true,availabilityBlockId:"seated:request-test",
  seatedRequestProof:"seated-request-only.v1",requestProofValidUntil:expiry};
const pack=c=>({publicPage:"docs"+pagePath,generatedAt,validUntil,
  liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:[c.availabilityBlockId]},
  dates:[{date,startTimes:[{startTime,courses:[c]}]}]});
const ctx=(payload,when)=>({pagePath,date,startTime,instant:when,scheduleView:api.scheduleViewProof(payload,pagePath)});

test("the customer selector offers only email for fresh exact Heartsaver proof",()=>{
  const payload=pack(course);
  const action=api.registrationAction(course,ctx(payload,instant),{});
  assert.equal(action.mode,"schedule-email-request");
  assert.match(decodeURIComponent(action.href),/209809[\s\S]*10:30 Eastern/);
  assert.equal(api.datesForPublication(payload.dates,validUntil,instant,null,ctx(payload,instant)).length,1);
  assert.equal(api.publicationNeedsRefresh(payload,instant),false);
});

test("expiry removes the marked row on render and click without treating it as a stable fallback",()=>{
  const payload=pack(course),time=Date.parse(expiry);
  assert.equal(api.registrationAction(course,ctx(payload,time),{}).mode,"unavailable");
  assert.deepEqual(api.datesForPublication(payload.dates,validUntil,time,null,ctx(payload,time)),[]);
  assert.equal(api.publicationNeedsRefresh(payload,time),true);
  assert.equal(api.hasSeatedPublication(payload),false);
});

test("wrong scope, malformed lease, paid link, or missing publisher proof cannot bypass the marker",()=>{
  for(const change of [{courseId:"344085"},{requestProofValidUntil:"2099-01-01T00:00:00Z"},
      {seatedRequestProof:"unknown"},{registrationUrl:"https://910cpr.com/register/?session=12"}]){
    const c={...course,...change}, payload=pack(c);
    assert.equal(api.registrationAction(c,ctx(payload,instant),{}).mode,"unavailable");
    assert.deepEqual(api.datesForPublication(payload.dates,validUntil,instant,null,ctx(payload,instant)),[]);
  }
  assert.equal(api.registrationAction(course,{pagePath,date,startTime,instant},{}).mode,"unavailable");
  const ordinary={...course};delete ordinary.requestProofValidUntil;delete ordinary.seatedRequestProof;
  assert.equal(api.hasSeatedPublication(pack(ordinary)),true);
  assert.equal(api.registrationAction(ordinary,ctx(pack(ordinary),instant),{}).mode,"schedule-email-request");
});
