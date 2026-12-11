import assert from "node:assert/strict";
import test from "node:test";
import {projectHeartsaverSeatedRequest as project} from "../supabase/functions/_shared/heartsaver-seated-request-preview.mjs";

const scope = {enabled:true, courseUuid:"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  locationUuid:"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"};
const demand = {workspace_projection_status:"current", count_available:true,
  demand_basis:"canonical_active_registrations", active_registration_count:1,
  lead_instructor_name:"Fixture instructor"};
const row = {id:"cccccccc-cccc-cccc-cccc-cccccccccccc", course_id:scope.courseUuid,
  location_id:scope.locationUuid, source:"manual", record_scope:"operational", status:"scheduled",
  courses:{course_key:"aha-heartsaver-fa-cpr-aed",enrollware_course_id:"209809"},
  locations:{location_key:"910cpr-office-shipyard",scheduling_status:"active"},
  visibility:"public",registration_backend:"landerware",registration_status:"open",max_students:12,
  lead_instructor_id:"synthetic-instructor-id",
  start_at:"2026-12-16T15:30:00Z",end_at:"2026-12-16T17:30:00Z",
  consumption_start_at:"2026-12-16T15:30:00Z",consumption_end_at:"2026-12-16T18:00:00Z",
  registrations:[{status:"registered", fixture_marker:"private-marker"}],
  landerware_sessions:[{course_id:"209809",starts_at:"2026-12-16T15:30:00Z",ends_at:"2026-12-16T17:30:00Z"}]};
const now=Date.parse("2026-12-11T05:20:00Z");

test("exact manual Heartsaver proof has separate instruction and cleanup and no private roster",()=>{
  const proof=project(row,demand,scope,now);
  assert.equal(proof.public_request_course_id,"209809");
  assert.equal(proof.seated_request.available_seats,11);
  assert.equal(proof.seated_request.public_direct_booking,false);
  assert.equal(proof.seated_request.consumption_end_at,"2026-12-16T18:00:00Z");
  assert.doesNotMatch(JSON.stringify(proof),/private-marker|synthetic-instructor-id|registrationUrl/);
});

test("refuses unreviewed scope, mismatched workspace, unknown payment state or changed capacity",()=>{
  for(const patch of [
    {visibility:"private"}, {max_students:1}, {external_course_id:"209809"},
    {registrations:[{status:"inventory_hold"}]}, {consumption_end_at:row.end_at},
    {landerware_sessions:[{...row.landerware_sessions[0],course_id:"wrong-course"}]},
    {landerware_sessions:[{...row.landerware_sessions[0],ends_at:"2026-12-16T17:00:00Z"}]},
    {landerware_sessions:[...row.landerware_sessions,...row.landerware_sessions]},
  ]) assert.deepEqual(project({...row,...patch},demand,scope,now),{});
  assert.deepEqual(project(row,demand,{...scope,enabled:false},now),{});
  assert.deepEqual(project(row,{...demand,active_registration_count:2},scope,now),{});
  assert.deepEqual(project(row,demand,scope,Date.parse(row.start_at)),{});
});
