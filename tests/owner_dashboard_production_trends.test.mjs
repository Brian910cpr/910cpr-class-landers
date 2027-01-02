import {test} from 'node:test';
import assert from 'node:assert/strict';
import {buildProductionTrends} from '../supabase/functions/owner-dashboard/production-trends.mjs';
const start='2026-12-17T16:45:00Z', checked='2026-12-24T16:45:00Z';
const now=Date.parse(checked);
const example=(workflow,count,last_failed_at='2026-12-24T13:00:00Z',extra={})=>({workflow,count,last_failed_at,...extra});
function build(workflows,extra={}){return buildProductionTrends({recent_failure_incidents:{window_start:start,checked_at:checked,coverage:'Recorded failures only.',workflows},...extra},now);}
test('ranks by incidents, breaks ties on recency, and never ranks by historic mail or impact',()=>{
  const result=build([example('Older',5),example('Newer',5,'2026-12-24T15:00:00Z'),example('First',8),example('Impact',2,undefined,{ux_status:'verified_limitation'}),example('Fifth',2),example('Excluded',1)],{
    mail_backfill:{workflows:[{workflow_result:'Impact / failed',message_count:4000}]}});
  assert.deepEqual(result.topics.map(t=>t.name),['First','Newer','Older','Fifth','Impact']);
  assert.equal(result.topics.find(t=>t.name==='Impact').historical_mail_count,4000);
});
test('strips notification tokens, rejects unverified URLs, and projects only explicit fields',()=>{
  const url='https://github.com/Brian910cpr/910cpr-class-landers/actions/runs/123/attempts/2';
  const result=build([example('Trusted',2,undefined,{latest_run_url:url+'?email_token=secret',ux_status:'verified_limitation',raw_email:'private'}),example('Other',1,undefined,{latest_run_url:'https://evil.invalid/runs/123'})]);
  assert.equal(result.topics[0].source_url,url);
  assert.equal(result.topics[1].source_url,null);
  assert.equal(result.topics[0].ux_status,'verified_limitation');
  assert.doesNotMatch(JSON.stringify(result),/email_token|raw_email|evil.invalid/);
});
test('tells unavailable from empty and flags an old census',()=>{
  assert.deepEqual(buildProductionTrends({},now),{state:'unavailable',topics:[]});
  assert.equal(build([]).state,'ready');
  assert.equal(buildProductionTrends({recent_failure_incidents:{window_start:start,checked_at:checked,workflows:[]}},now+86400001).state,'stale');
});
test('drops out-of-window rows and does not double-count duplicate aggregate rows',()=>{
  const result=build([example('Duplicate',3),example('DuPlicate',3),example('Out of window',10,'2026-12-01T12:00:00Z')]);
  assert.equal(result.topics.length,1);
  assert.equal(result.topics[0].incidents,3);
});
