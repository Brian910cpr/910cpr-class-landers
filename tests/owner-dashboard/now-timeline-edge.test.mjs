import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {stripTypeScriptTypes} from 'node:module';
const types=readFileSync(new URL('../../supabase/functions/owner-dashboard/index.ts',import.meta.url),'utf8').replace(/^import .*;$/gm,'');
let handle, calls=[], allow=false, timelineFails=false;
const testPayload={checked_at:'2026-12-14T12:00:00Z',upcoming_total:0,upcoming:[],attendance_total:0,attendance:[]};
const context={Request,Response,AbortSignal,Promise,Date,Set,
Deno:{serve(fn){handle=fn},env:{get(k){return {SUPABASE_URL:'https://mock.invalid',SUPABASE_SERVICE_ROLE_KEY:'synthetic'}[k]}}},
authorized:async()=>allow,financeWindow:()=>({prompts:[]}),boardPrompts:()=>[],reportDigest:()=>[],
fetch:async url=>{calls.push(url);
 const target=String(url);
 if(target.endsWith('owner_now_timeline')&&timelineFails)return new Response('',{status:500});
 if(target.endsWith('owner_now_timeline'))return Response.json(testPayload);
 if(target.endsWith('owner_dashboard_snapshot'))return Response.json({upcoming:[],board:[]});
 return Response.json([]);
}};
vm.createContext(context);
vm.runInContext(stripTypeScriptTypes(types),context);
const req=(origin='https://www.910cpr.com',method='GET')=>new Request('https://mock.invalid',{method,headers:{origin}});
let r=await handle(req());assert.equal(r.status,401);assert.deepEqual(calls,[]);assert.equal(r.headers.get('cache-control'),'private, no-store');
allow=true;
r=await handle(req('https://not-910cpr.invalid'));assert.equal(r.status,403);assert.deepEqual(calls,[]);
r=await handle(req(undefined,'POST'));assert.equal(r.status,405);assert.deepEqual(calls,[]);
r=await handle(req());let body=await r.json();assert.equal(r.status,200);assert.deepEqual(body.timeline,testPayload);
assert.equal(body.operations_state,'connected');assert.equal(r.headers.get('access-control-allow-origin'),'https://www.910cpr.com');
timelineFails=true;
r=await handle(req());body=await r.json();assert.equal(body.timeline,null);assert.equal(body.operations_state,'connected');
console.log('Authenticated edge mock checks passed, including denied requests before any data fetch.');
