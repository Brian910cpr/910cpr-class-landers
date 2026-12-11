import assert from "node:assert/strict";
import test from "node:test";
import { JAN2_RENEWAL_PATH, createJan2AvailabilityHandler } from "../worker/jan2-renewal-availability.mjs";
const jan2RenewalAvailability = (request, env, options) => createJan2AvailabilityHandler(options)(request, env);
const clock = () => Date.parse("2026-12-10T22:50:00Z");
const env = { JAN2_RENEWAL_AVAILABILITY_ENABLED: "true", HOT_SYNC_ADMIN_KEY: "fixture-only-secret" };
const req = (options={}, query="") => new Request("https://schedule.910cpr.com"+JAN2_RENEWAL_PATH+query,options);
const row = {
  canonical_session_id:"synthetic-id", location_id:"synthetic-location",
  course_key:"aha-bls-provider-renewal", source:"manual",
  start_at:"2027-01-02T13:30:00Z", end_at:"2027-01-02T15:30:00Z", location_name:"910CPR Office - Shipyard Blvd",
  demand_basis:"canonical_active_registrations", count_available:true,active_registration_count:1,
  workspace_projection_status:"current",session_status:"scheduled",registration_backend:"landerware",
  visibility:"public",registration_status:"open",public_request_course_id:"359474",
  seated_request:{canonical_session_id:"synthetic-id",location_id:"synthetic-location",
    course_id:"359474",start_at:"2027-01-02T13:30:00Z",end_at:"2027-01-02T15:30:00Z",
    public_request_only:true,public_direct_booking:false,available_seats:10},
  sensitive_fixture_field:"raw-should-not-leave-this-boundary"
};
const packet = sessions => ({schema_version:"910cpr-canonical-scheduling-demand.v1",
  seated_request_preview_profile:"bls-renewal-shipyard-v1", generated_at:new Date(clock()-2000).toISOString(),sessions});
const mock = body => async (url, options) => {
  assert.equal(new URL(url).searchParams.get("from"),"2027-01-02");
  assert.equal(new URL(url).searchParams.get("to"),"2027-01-03");
  assert.equal(options.headers["X-Hot-Sync-Admin-Key"],"fixture-only-secret");
  assert.equal(options.redirect,"error");
  return Response.json(body);
};

test("returns only eligibility and permits only the allowed web origin", async () => {
  const r=await jan2RenewalAvailability(req({headers:{Origin:"https://www.910cpr.com"}}),env,{clock,fetchImpl:mock(packet([row]))});
  assert.equal(r.status,200); assert.equal(r.headers.get("Access-Control-Allow-Origin"),"https://www.910cpr.com");
  assert.equal(r.headers.get("Cache-Control"),"no-store");
  assert.deepEqual(await r.json(),{available:true});
});

test("rejects false, private, full, mismatched or duplicated proofs", async () => {
  for(const sessions of [[],[row,row],[{...row,visibility:"private"}],[{...row,registration_status:"closed"}],
    [{...row,location_name:"Different"}],[{...row,active_registration_count:0}],
    [{...row,seated_request:{...row.seated_request,available_seats:0}}],
    [{...row,seated_request:{...row.seated_request,public_direct_booking:true}}]]) {
    const r=await jan2RenewalAvailability(req(),env,{clock,fetchImpl:mock(packet(sessions))});
    assert.equal(r.status,200);
    assert.deepEqual(await r.json(),{available:false});
  }
});

test("rejects unapproved input without calling upstream", async () => {
  const deny=async()=>{throw Error("unexpected request")};
  for(const [request, settings, status] of [[req({method:"POST"}),env,405],
    [req({headers:{Origin:"https://example.test"}}),env,403],[req({},"?date=2027-01-03"),env,404],
    [req(),{},404],[req(),{...env,HOT_SYNC_ADMIN_KEY:""},503]]) {
    const r=await jan2RenewalAvailability(request,settings,{clock,fetchImpl:deny});
    assert.equal(r.status,status);assert.deepEqual(await r.json(),{available:false});
  }
});

test("fails closed on stale, too large and unavailable upstream results", async () => {
  for (const body of [{...packet([row]),seated_request_preview_profile:null}, {...packet([row]),generated_at:"2026-12-10T22:45:00Z"},
                      {...packet([row]),extra:"x".repeat(150000)}]) {
    const r=await jan2RenewalAvailability(req(),env,{clock,fetchImpl:mock(body)});
    assert.equal(r.status,503);
    assert.deepEqual(await r.json(),{available:false});
  }
  const r=await jan2RenewalAvailability(req(),env,{clock,fetchImpl:async()=>new Response("private error", {status:500})});
  assert.equal(r.status,503);
  assert.deepEqual(await r.json(),{available:false});
});

test("bounds one burst and never caches an available answer past fresh proof", async () => {
  let instant = clock(), calls = 0;
  let unblock;
  const gate = new Promise(resolve => { unblock = resolve; });
  const supersededProof = { ...packet([row]), generated_at: new Date(instant - 55_000).toISOString() };
  const handler = createJan2AvailabilityHandler({
    clock: () => instant,
    fetchImpl: async () => {
      if (++calls === 1) {
        await gate;
        return Response.json(supersededProof);
      }
      return Response.json({ ...packet([]), generated_at: new Date(instant).toISOString() });
    },
  });
  const first = handler(req(), env);
  const burst = Array.from({ length: 19 }, () => handler(req(), env));
  assert.equal(calls, 1);
  for (const response of await Promise.all(burst)) {
    assert.equal(response.status, 503);
    assert.deepEqual(await response.json(), {available:false});
  }
  unblock();
  assert.deepEqual(await (await first).json(), {available:true});
  instant += 4999;
  assert.deepEqual(await (await handler(req(),env)).json(), {available:true});
  assert.equal(calls, 1);
  instant += 1;
  assert.deepEqual(await (await handler(req(),env)).json(), {available:false});
  assert.equal(calls, 2);
});

test("dampens repeated upstream failures without reusing availability", async () => {
  let instant = clock(), calls = 0;
  const handler = createJan2AvailabilityHandler({ clock: () => instant, fetchImpl: async () => {
    ++calls;
    return new Response("private error", {status:503});
  }});
  for (let i = 0; i < 5; i++) assert.equal((await handler(req(),env)).status, 503);
  assert.equal(calls, 1);
  instant += 10000;
  assert.equal((await handler(req(),env)).status, 503);
  assert.equal(calls, 2);
});
