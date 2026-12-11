import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import vm from "node:vm";
import selector from "../docs/assets/resolved-selector-availability.js";
const py=await readFile(new URL("../scripts/build_bls_block_schedule_pilot.py",import.meta.url),"utf8");
const pick=(start,end)=>{const a=py.indexOf(start);const b=py.indexOf(end,a+1);assert.ok(a>=0&&b>a);return py.slice(a,b);};
const syncStart=py.indexOf("    function syncSelection()");
const syncEnd=py.indexOf("\n    function ",syncStart+10);
assert.ok(syncStart>=0&&syncEnd>syncStart);
const blocks=[
  pick("    const jan2LiveEnabled =", "    function byId(id)"),
  pick("    function currentPublicationOptions()", "    function asapAlternativeDates"),
  py.slice(syncStart,syncEnd),
  pick("    function renderAll()", "    const compareToggle ="),
];
const factory=(enabled)=>blocks.join("\n").replace('{json.dumps(public_page_path == "/bls.html" and os.environ.get("LANDER_JAN2_RENEWAL_LIVE_CHECK") == "true")}',String(enabled)).replaceAll("{{","{").replaceAll("}}","}");
const make=(enabled)=>{
 const instant=Date.parse("2026-12-10T23:20:00Z"), paints=[], lookups=[];
 const known=(d,time,id="359474")=>({date:d,startTime:time,courseId:id,courseFamily:"BLS",durationMinutes:120,
   availabilityBlockId:"dyn-"+d+"-"+time+"-"+id, location:"Wilmington; Shipyard Blvd",offerType:"dynamic_appointment"});
 const rows=[{date:"2027-01-02",startTimes:[{startTime:"06:00",courses:[known("2027-01-02","06:00")]},
  {startTime:"13:00",courses:[known("2027-01-02","13:00"),known("2027-01-02","13:00","209806")]}]},
  {date:"2027-01-03",startTimes:[{startTime:"13:00",courses:[known("2027-01-03","13:00")]}]}];
 const available={publicPage:"docs/bls.html",dates:rows,validUntil:"2026-12-10T23:31:00Z",generatedAt:"2026-12-10T23:19:00Z",
   liveAvailabilityGuard:{enabled:true,renderedDates:rows.map(x=>x.date),sourceBlocksUsed:rows.flatMap(x=>x.startTimes.flatMap(y=>y.courses.map(z=>z.availabilityBlockId)))}};
 const ctx=vm.createContext({ResolvedSelectorAvailability:{...selector,createJan2RenewalLookup:(x)=>selector.createJan2RenewalLookup({...x,clock:()=>instant,
    request:(url,o)=>new Promise(resolve=>lookups.push({url,o,resolve}))})},
    rows,available,paints,Set,Date:class extends Date {static now(){return instant;}}});
 const setup=`
 let selectedDate='2027-01-03', selectedStart='13:00', selectedCourseId='359474', selectedSkillsContext='', mobileMonthIndex=0;
 const courseOptions=[{courseId:'359474'}], nativeClassCapabilities={}, publicationOptions={pagePath:'/bls.html'};
 const resolvedAvailability=available, scheduleDates=rows, timingPreferences={constraints:{}};
 const CalendarTimeFilters={filterDates:(x)=>x}, availabilityReady=()=>true, syncCourseSelection=()=>{},
 activeCourseIds=()=>new Set([selectedCourseId]), businessNow=()=>({dateKey:'2026-12-10',minutes:0}),
 selectableStartTimes=(d)=>d?.startTimes??[], isSelectableDate=(d)=>d.startTimes.length>0;
 const renderCourseOptions=()=>{}, renderDates=()=>{}, renderStarts=()=>{}, renderAvailabilityPlaceholder=()=>{};
 function renderCourses(){
   const day=filteredDates().find(x=>x.date===selectedDate);
   const options=(day?.startTimes??[]).map(slot=>({time:slot.startTime, actions:slot.courses.map(course=>
     ResolvedSelectorAvailability.registrationAction(course,{...currentPublicationOptions(),date:day.date,startTime:slot.startTime,instant:Date.now()},{}).mode)}));
   paints.push({date:selectedDate,selectedStart,options});
 }
 `;
 vm.runInContext(setup+factory(enabled)+"\nthis.go=(day,id='359474')=>{selectedDate=day;selectedCourseId=id;renderAll();};",ctx);
 return {go:ctx.go,paints,lookups};
};
const next=()=>new Promise(resolve=>setImmediate(resolve));
const disabled=make(false);
disabled.go("2027-01-02");
assert.equal(disabled.lookups.length,0);
assert.deepEqual(JSON.parse(JSON.stringify(disabled.paints.at(-1).options.map(x=>x.time))),["06:00","13:00"]);

const scenario=make(true);
scenario.go("2027-01-02");
assert.equal(scenario.lookups.length,1);
assert.equal(scenario.paints.at(-1).date,"2027-01-02");
assert.equal(scenario.paints.at(-1).options.length,0);
scenario.lookups[0].resolve(Response.json({available:true}));
await next();
const p=scenario.paints.at(-1);
assert.equal(p.selectedStart,"08:30");
assert.deepEqual(JSON.parse(JSON.stringify(p.options)),[{time:"08:30",actions:["schedule-email-request"]}]);
scenario.go("2027-01-02","209806");
assert.equal(scenario.lookups.length,1);
assert.deepEqual(JSON.parse(JSON.stringify(scenario.paints.at(-1).options.map(x=>x.time))),["13:00"]);
scenario.go("2027-01-03");
assert.deepEqual(JSON.parse(JSON.stringify(scenario.paints.at(-1).options.map(x=>x.time))),["13:00"]);
console.log("Selected-date code from the Python template + draft asset: correct 8:30 CTA, no pending wrong times, other date/course unchanged.");

test("both recurring public publishers inherit the opt-in and HTML references the changed asset", async () => {
  for (const job of ["refresh-admin-availability.yml","refresh-public-site.yml"]) {
    const workflow = await readFile(new URL("../.github/workflows/" + job, import.meta.url), "utf8");
    assert.match(workflow, /^  LANDER_JAN2_RENEWAL_LIVE_CHECK: \$\{\{ vars\.LANDER_JAN2_RENEWAL_LIVE_CHECK \|\| 'false' \}\}$/m);
  }
  assert.match(py, /resolved-selector-availability\.js\?v=20261210-renewal-proof1/);
});

test("unverified Renewal alternates are not advertised in the calendar label or timeline", () => {
  const fn = vm.runInNewContext(pick("    function jan2RenewalCalendarSlots", "    function renderDates")
    .replaceAll("{{","{").replaceAll("}}","}") + "\njan2RenewalCalendarSlots;");
  const renewal = { courseId:"359474" };
  const other = { courseId:"209806" };
  const verified = { courseId:"359474", jan2RenewalLiveRequest:true };
  const day = {date:"2027-01-02",startTimes:[
    {startTime:"06:00",courses:[renewal]},
    {startTime:"08:30",courses:[verified]},
    {startTime:"13:00",courses:[renewal,other]},
  ]};
  assert.equal(fn(day,false),day.startTimes);
  assert.equal(fn({...day,date:"2027-01-03"},true),day.startTimes);
  assert.deepEqual(JSON.parse(JSON.stringify(fn(day,true))),[
    {startTime:"08:30",courses:[verified]},
    {startTime:"13:00",courses:[other]},
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(fn({...day,startTimes:day.startTimes.slice(0,1)},true))),[]);
  assert.match(py, /jan2RenewalCalendarSlots\(available, checkJan2\)\.forEach/);
});
