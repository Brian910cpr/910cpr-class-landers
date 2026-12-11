import test from 'node:test';
import assert from 'node:assert/strict';
import helper from './helpers/canonical_demand_endpoint.cjs';
import { JAN2_RENEWAL_PATH, createJan2AvailabilityHandler } from '../worker/jan2-renewal-availability.mjs';
const clock = () => Date.parse('2026-12-10T22:50:00Z');
class FixtureDate extends Date {
  constructor(...args) { super(...(args.length ? args : [clock()])); }
  static now() { return clock(); }
}
const publicUrl = 'https://schedule.910cpr.com' + JAN2_RENEWAL_PATH;
const env = {
  SEATED_REQUEST_PREVIEW_ENABLED: 'true',
  SEATED_REQUEST_BLS_RENEWAL_COURSE_UUID: '10000000-0000-0000-0000-000000000001',
  SEATED_REQUEST_SHIPYARD_LOCATION_UUID: '20000000-0000-0000-0000-000000000002',
};
const start_at = '2027-01-02T13:30:00Z', end_at = '2027-01-02T15:30:00Z';
const row = {
  id:'fixture-session', status:'scheduled', source:'manual', record_scope:'operational',
  start_at,end_at,consumption_start_at:start_at,consumption_end_at:end_at,
  location_id:env.SEATED_REQUEST_SHIPYARD_LOCATION_UUID,
  locations:{name:'910CPR Office - Shipyard Blvd',location_key:'910cpr-office-shipyard',scheduling_status:'active'},
  course_id:env.SEATED_REQUEST_BLS_RENEWAL_COURSE_UUID,
  courses:{course_key:'aha-bls-provider-renewal',enrollware_course_id:'359474'},
  lead_instructor_id:'fixture-instructor-id',people:{display_name:'Fixture instructor'},
  registration_backend:'landerware',registration_status:'open',visibility:'public',max_students:12,
  landerware_sessions:[{id:'fixture-workspace',starts_at:start_at,ends_at:end_at}],
  registrations:[{status:'registered',email:'never-export@invalid.test'},{status:'confirmed'},{status:'canceled'}],
};
function endpoints(rows, config = env) {
  const dbQueries = [];
  const edge = helper.loadEndpoint(async (rawUrl, options) => {
    const url = new URL(rawUrl);
    if (url.hostname==='schedule.910cpr.com' && url.pathname==='/admin/hot-sync') {
      return Response.json({}, {status:options.headers['x-hot-sync-admin-key']==='fixture-authorized' ? 200 : 401});
    }
    if (url.pathname.includes('/rpc/')) return Response.json({sessions:[]});
    if (url.pathname.endsWith('/class_sessions')) {
      if (url.searchParams.get('registration_status') === 'eq.closed') return Response.json([]);
      dbQueries.push(url.searchParams);
      return Response.json(rows);
    }
    throw Error('Unexpected endpoint');
  }, {env:config,date:FixtureDate});
  const worker = createJan2AvailabilityHandler({clock, fetchImpl:(url,options)=>edge.handleRequest(new Request(url,options))});
  const call = (changes={}) => worker(new Request(publicUrl),{JAN2_RENEWAL_AVAILABILITY_ENABLED:'true',HOT_SYNC_ADMIN_KEY:'fixture-authorized',...changes});
  return {edge,call,dbQueries};
}

test('private canonical route validates the exact class before Worker returns just yes or no', async () => {
  const {call,dbQueries} = endpoints([row]);
  const response = await call();
  assert.equal(response.status,200);
  assert.deepEqual(await response.json(),{available:true});
  assert.equal(dbQueries.length,1);
  const cols = dbQueries[0].get('select');
  assert.match(cols,/max_students/);
  assert.doesNotMatch(cols,/email|phone|customer/i);
  assert.deepEqual(dbQueries[0].getAll('start_at'),['gte.2027-01-02T05:00:00.000Z','lt.2027-01-03T05:00:00.000Z']);
});

test('disabled or unauthenticated proof fails closed without public availability', async () => {
  const disabled = await endpoints([row],{}).call();
  assert.equal(disabled.status,503);
  assert.deepEqual(await disabled.json(),{available:false});
  const {call,dbQueries}=endpoints([row]);
  const unauthorized=await call({HOT_SYNC_ADMIN_KEY:'wrong'});
  assert.equal(unauthorized.status,503);
  assert.deepEqual(await unauthorized.json(),{available:false});
  assert.equal(dbQueries.length,0);
});

test('closed, full, stale, unassigned, different course, or duplicate rows yield no request', async () => {
  for(const rows of [[{...row,registration_status:'closed'}],[{...row,max_students:2}],
    [{...row,landerware_sessions:[]}],[{...row,lead_instructor_id:null}],
    [{...row,courses:{...row.courses,enrollware_course_id:'209806'}}],[row,row]]) {
    const response=await endpoints(rows).call();
    assert.equal(response.status,200);
    assert.deepEqual(await response.json(),{available:false});
  }
});

test('canonical default feed does not gain private preview-only fields',async()=>{
  const {edge,dbQueries}=endpoints([row]);
  const response = await edge.handleRequest(new Request('https://endpoint.test/?from=2027-01-02&to=2027-01-03',{
    headers:{'x-hot-sync-admin-key':'fixture-authorized'},
  }));
  assert.equal(response.status,200);
  const data=await response.json();
  assert.equal(data.seated_request_preview_profile,undefined);
  assert.equal(data.sessions[0].seated_request,undefined);
  assert.doesNotMatch(dbQueries[0].get('select'),/max_students|email|phone/);
});
