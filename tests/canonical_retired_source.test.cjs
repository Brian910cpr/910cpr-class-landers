const test = require('node:test');
const assert = require('node:assert/strict');
const {loadEndpoint} = require('./helpers/canonical_demand_endpoint.cjs');

test('protected endpoint exports only eligible exact retired identities, no roster details', async () => {
  const retirement = {external_class_id:'80001',start_at:'2030-09-10T22:30:00Z',registrations:[{status:'rescheduled'}]};
  const paths = [];
  const api = loadEndpoint(async raw => {
    const url = new URL(raw);
    paths.push(url);
    if (url.pathname === '/admin/hot-sync') return Response.json({});
    if (url.pathname.includes('/rpc/')) return Response.json({sessions:[]});
    if (url.searchParams.get('status') === 'in.(scheduled,active,completed)') return Response.json([]);
    assert.equal(url.searchParams.get('status'), 'in.(cancelled,canceled)');
    assert.equal(url.searchParams.get('record_scope'), 'eq.operational');
    assert.equal(url.searchParams.get('registration_status'), 'eq.closed');
    return Response.json([retirement,
      {...retirement,external_class_id:'80002',registrations:[{status:'active'}]},
      {...retirement,external_class_id:'80003',registrations:null},
      {...retirement,external_class_id:'lw-not-a-numeric-alias'}]);
  });
  const r=await api.handleRequest(new Request('https://endpoint.test/?from=2030-09-01&to=2030-10-01',
      {headers:{'x-hot-sync-admin-key':'fixture-only'}}));
  assert.equal(r.status,200);
  const b=await r.json();
  assert.deepEqual(b.retired_session_sources,[{external_class_id:'80001',start_at:'2030-09-10T22:30:00Z'}]);
  assert.equal(paths.length,4);
});

test('retirement query failure preserves the primary schedule and discards no legacy occupancy', async () => {
  const api = loadEndpoint(async raw => {
    const url = new URL(raw);
    if (url.pathname === '/admin/hot-sync') return Response.json({});
    if (url.pathname.includes('/rpc/')) return Response.json({sessions:[]});
    if (url.searchParams.get('status') === 'in.(scheduled,active,completed)') {
      return Response.json([{id:'safe-session',registration_backend:'landerware',registrations:[]}]);
    }
    return Response.json({error:'fixture outage'}, {status:503});
  });
  const r = await api.handleRequest(new Request('https://endpoint.test/?from=2030-09-01&to=2030-10-01',
    {headers:{'x-hot-sync-admin-key':'fixture-only'}}));
  assert.equal(r.status,200);
  const b = await r.json();
  assert.equal(b.sessions[0].canonical_session_id,'safe-session');
  assert.deepEqual(b.retired_session_sources,[]);
});
