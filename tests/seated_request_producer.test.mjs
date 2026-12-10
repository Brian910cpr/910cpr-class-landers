import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const source = new URL("../supabase/functions/", import.meta.url);
const work = await mkdtemp(join(tmpdir(), "910cpr-seated-demand-"));
try {
  await mkdir(join(work,"edge"));
  await mkdir(join(work,"_shared"));
  const edge = await readFile(new URL("canonical-scheduling-demand/index.ts",source),"utf8");
  await writeFile(join(work,"edge/index.ts"),edge.replace(/^import "jsr:[^\n]+\n/,""));
  for (const name of ["external-roster-proof.ts","scheduling-clock.ts"])
    await writeFile(join(work,"_shared",name),await readFile(new URL("_shared/"+name,source),"utf8"));
  globalThis.Deno={serve(){},env:{get(k){return {SUPABASE_URL:"https://example.test",SUPABASE_SERVICE_ROLE_KEY:"fake",SEATED_REQUEST_BLS_RENEWAL_COURSE_UUID:"44000000-0000-4000-8000-000000000033",SEATED_REQUEST_HEARTSAVER_COURSE_UUID:"22000000-0000-4000-8000-000000000011",SEATED_REQUEST_SHIPYARD_LOCATION_UUID:"33000000-0000-4000-8000-000000000022"}[k]}}};
  const {projectDemand,loadDemand}=await import(pathToFileURL(join(work,"edge/index.ts")).href);
  const canonical={id:"ba4122a4-c044-4ea0-8ec8-8bd9466d0e94",record_scope:"operational",source:"manual",course_id:"22000000-0000-4000-8000-000000000011",courses:{course_key:"aha-heartsaver-fa-cpr-aed",name:"Synthetic Heartsaver",enrollware_course_id:"209809"},location_id:"33000000-0000-4000-8000-000000000022",locations:{name:"Synthetic Shipyard",location_key:"910cpr-office-shipyard",scheduling_status:"active"},visibility:"public",registration_backend:"landerware",registration_status:"open",status:"scheduled",registrations:[{status:"active",private_test_marker:"never-export-this"},{status:"cancelled"}],max_students:12,lead_instructor_id:"fake",people:{display_name:"Synthetic Instructor"},start_at:"2026-12-11T18:00:00Z",end_at:"2026-12-11T20:00:00Z",consumption_start_at:"2026-12-11T18:00:00Z",consumption_end_at:"2026-12-11T20:30:00Z",landerware_sessions:[{id:"synthetic",starts_at:"2026-12-11T18:00:00Z",ends_at:"2026-12-11T20:00:00Z"}]};
  const now=new Date("2026-12-10T17:29:00Z");
  const no=projectDemand(canonical,null,now), yes=projectDemand(canonical,"heartsaver-shipyard-v1",now);
  const savedEnv = Deno.env.get;
  Deno.env.get = (name) => name === "SEATED_REQUEST_SHIPYARD_LOCATION_UUID" ? "not-a-uuid" : savedEnv(name);
  assert.deepEqual(projectDemand(canonical,"heartsaver-shipyard-v1",now), no);
  Deno.env.get = savedEnv;
  assert.equal("seated_request" in no,false);
  const {seated_request,public_request_course_id,...other}=yes;
  assert.deepEqual(other,no);
  assert.equal(seated_request.available_seats,11);
  assert.equal(public_request_course_id,"209809");
  assert.equal(seated_request.public_direct_booking,false);
  assert.ok(!JSON.stringify(yes).includes("never-export-this"));
  for(const patch of [{locations:{...canonical.locations,scheduling_status:"inactive"}},{landerware_sessions:[]},{visibility:"private"},{registrations:[{status:"cancelled"}]},{max_students:1},{external_course_id:"209809"}]) assert.equal("seated_request" in projectDemand({...canonical,...patch},"heartsaver-shipyard-v1",now),false);
  const queries=[];globalThis.fetch=async url=>{queries.push(new URL(url).searchParams.get("select"));return {ok:true,json:async()=>[canonical]}};
  await loadDemand("2031-01-01","2031-01-03");await loadDemand("2031-01-01","2031-01-03","heartsaver-shipyard-v1");
  assert.ok(!queries[0].includes("max_students") && !queries[0].includes("scheduling_status"));
  assert.ok(queries[1].includes("max_students") && queries[1].includes("scheduling_status"));
  const renewal={...canonical,id:"b2c54bdf-2200-41d9-86be-ee8c024f4972",course_id:"44000000-0000-4000-8000-000000000033",courses:{course_key:"aha-bls-provider-renewal",name:"Synthetic Renewal",enrollware_course_id:"359474"},start_at:"2027-01-02T13:30:00Z",end_at:"2027-01-02T15:30:00Z",consumption_start_at:"2027-01-02T13:30:00Z",consumption_end_at:"2027-01-02T15:30:00Z",landerware_sessions:[{id:"synthetic-renewal",starts_at:"2027-01-02T13:30:00Z",ends_at:"2027-01-02T15:30:00Z"}]};
  const wrongStart="2027-01-02T18:00:00Z", wrongEnd="2027-01-02T20:00:00Z";
  const wrong={...renewal,start_at:wrongStart,end_at:wrongEnd,consumption_start_at:wrongStart,
    consumption_end_at:wrongEnd,landerware_sessions:[{id:"wrong",starts_at:wrongStart,ends_at:wrongEnd}]};
  assert.ok(!("seated_request" in projectDemand(wrong,"bls-renewal-shipyard-v1",now)));
  const r=projectDemand(renewal,"bls-renewal-shipyard-v1",now);
  assert.equal(r.public_request_course_id,"359474");
  assert.equal(r.seated_request.available_seats,11);
  assert.ok(!r.seated_request.public_direct_booking);
  assert.ok(!("seated_request" in projectDemand(renewal,"heartsaver-shipyard-v1",now)));
  assert.ok(!("seated_request" in projectDemand(canonical,"bls-renewal-shipyard-v1",now)));
  assert.ok(!("seated_request" in projectDemand({...canonical,consumption_end_at:canonical.end_at},"heartsaver-shipyard-v1",now)));
} finally {
  await rm(work,{recursive:true,force:true});
}
