import assert from "node:assert/strict";
import test from "node:test";
import selector from "../docs/assets/resolved-selector-availability.js";

const trial=Date.parse("2026-12-10T23:00:00Z");
const context={pagePath:"/bls.html",enabled:true,selectedDate:"2027-01-02",courseIds:["359474","209806"],
   proof:{available:true,checkedAt:trial},instant:trial+1000};
const renewal={courseId:"359474",courseFamily:"BLS",startTime:"13:00",date:"2027-01-02"};
const initial={...renewal,courseId:"209806"};
const dates=[{date:"2027-01-02",startTimes:[{startTime:"13:00",courses:[renewal,initial]}]},
  {date:"2027-01-03",startTimes:[{startTime:"13:00",courses:[{...renewal,date:"2027-01-03"}]}]}];

test("only Jan. 2 Renewal changes; it gets a request instead of checkout",()=>{
  const next=selector.jan2RenewalDates(dates,context);
  assert.equal(next[1],dates[1]);
  assert.equal(dates[0].startTimes[0].courses.length,2);
  assert.deepEqual(next[0].startTimes.map(s=>[s.startTime,s.courses[0].courseId]),[["08:30","359474"],["13:00","209806"]]);
  const choice=next[0].startTimes[0].courses[0];
  const action=selector.registrationAction(choice,{pagePath:"/bls.html",instant:context.instant,jan2Renewal:context});
  assert.equal(action.mode,"schedule-email-request");
  assert.match(decodeURIComponent(action.href),/Start: 08:30 Eastern/);
  assert.match(action.href,/^mailto:brian@910cpr\.com/);
  assert.equal(selector.registrationAction(choice,{pagePath:"/bls.html",instant:context.instant}).mode,"unavailable");
  assert.equal(selector.registrationAction(choice,{pagePath:"/bls.html",instant:trial+45000,jan2Renewal:context}).mode,"unavailable");
});

test("out of scope is unchanged; unknown or expired proof only removes unsafe extra times",()=>{
  for(const diff of [{enabled:false},{selectedDate:"2027-01-03"},{pagePath:"/heartsaver.html"},{courseIds:["209806"]}])
    assert.equal(selector.jan2RenewalDates(dates,{...context,...diff}),dates);
  for(const diff of [{proof:null},{proof:{available:false,checkedAt:trial}},{instant:trial+45000},
      {proof:{available:true,checkedAt:trial+2000}}]) {
    const next=selector.jan2RenewalDates(dates,{...context,...diff});
    assert.deepEqual(next[0].startTimes,[{startTime:"13:00",courses:[initial]}]);
    assert.equal(next[1],dates[1]);
  }
});
