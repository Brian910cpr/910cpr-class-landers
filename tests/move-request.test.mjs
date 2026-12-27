import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {localStart,SITE,validToken} from '../supabase/functions/registration-reschedule/policy.mjs';
const edge=readFileSync(new URL('../supabase/functions/registration-reschedule/index.ts',import.meta.url),'utf8')
 .replace(/^import .*$/gm,'').replace(/export /g,'').replace(/^if\(import\.meta\.main\).*$/m,'')
 .replace("await import('../_shared/owner-session.ts')","{ownerConfig:()=>({url:'https://mock.test',key:'mock'})}");
const cap='lw_m_'+'a'.repeat(64), start=new Date(Date.now()+86400000).toISOString(), old=new Date(Date.now()+7200000).toISOString();
const current={status:'pending',firstName:'Synthetic',course:'BLS',currentStartsAt:old};
const session='34af4300-d1ba-4fbd-8895-cb175d96afd8',link='lw-'+session,privateId='67012faf-76b7-43bd-98fc-392f5f496b4e';
const target={id:session,startsAt:start,course:'BLS',location:'Shipyard'};
function fixture({enabled=true,expired=false,full=false,seated=true}={}){
 const queued=new Map(),calls=[];
 const ownerRest=async(path,init)=>{
  calls.push(path);
  if(path.startsWith('class_sessions?id=in'))return [{id:session,external_class_id:link}];
  if(path.startsWith('class_sessions?id=eq'))return [{start_at:old}];
  if(path.startsWith('registrations?class_session'))return seated?[{id:'synthetic-seat'}]:[];
  if(path.startsWith('registrations?id=eq'))return [{id:'existing-registration',customer_id:'synthetic',class_session_id:'old-class'}];
  if(path.startsWith('registration_reschedule_links?'))return [{id:'synthetic-link',registration_id:'existing-registration'}];
  if(path.startsWith('landerware_messages?on_conflict')){const item=JSON.parse(init.body);queued.set(item.idempotency_key,item);return null;}
  if(path.startsWith('landerware_messages?template_key'))return [...queued.values()];
  throw Error(path);
 };
 const fetch=async(url,options)=>{
 const key=url.split('/').at(-1);calls.push(key);
 if(url.startsWith(SITE)){
 const [date,startTime]=localStart(start).split('T');
 return Response.json({schemaVersion:'landerware.public-scheduled-checkout.v1',coverage:'complete',generatedAt:new Date().toISOString(),
 validUntil:new Date(Date.now()+(expired?-100000:100000)).toISOString(),classes:[{date,startTime,bookingUrl:SITE+'/register/checkout/?session='+link,registrationMode:'online_checkout',remainingSeats:full?0:3}]});
 }
 assert.equal(key,'registration_reschedule_context');
 const matches=JSON.parse(options.body).p_published_ids?.includes(link);
 return Response.json({...current,options:matches?[target,{...target,id:privateId}]:[]});
 };
 const handler=vm.runInNewContext(edge+'\nhandler',{Deno:{env:{get:()=>enabled?'true':null}},ownerRest,fetch,Response,URL,AbortSignal,localStart,SITE,validToken,tokenHash:async x=>x,authorizedOwner:async r=>r.headers.get('x-landerware-owner-session')==='synthetic-owner'});
 return {calls,queued,call:(route,body={},headers={})=>handler(new Request('https://mock.test/'+route,{method:'POST',headers:{'x-reschedule-token':cap,...headers},body:JSON.stringify(body)}))};
}
test('disabled capability performs no reads or writes',async()=>{const f=fixture({enabled:false});assert.equal((await f.call('context')).status,404);assert.equal(f.calls.length,0);});
test('seated public canonical option only; private, unseated and full excluded',async()=>{
 for(const policy of [{},{full:true},{seated:false}]){
  const f=fixture(policy), p=await (await f.call('context')).json();
  assert.equal(p.mode,'request');assert.deepEqual(p.options,policy.full||policy.seated===false?[]:[target]);
 }
});
test('stale feed fails, request token cannot transfer, owner queue stays private',async()=>{
 const f=fixture({expired:true});assert.equal((await f.call('context')).status,409);
 assert.equal((await f.call('confirm',{sessionId:session})).status,404);
 assert.equal((await f.call('help',{message:'bypass'})).status,404);
 assert.equal((await f.call('move-requests')).status,401);assert.equal(f.queued.size,0);
});
test('explicit interest queues once, does not move, and can be read by authorized owner',async()=>{
 const f=fixture();assert.equal((await f.call('request-move',{sessionId:privateId})).status,409);
 for(let attempt=0;attempt<2;attempt++){
  const p=await (await f.call('request-move',{sessionId:session})).json();
  assert.equal(p.status,'requested');assert.deepEqual(p.target,target);
 }
 assert.equal(f.queued.size,1);
 assert.deepEqual(JSON.parse([...f.queued.values()][0].body_text),{originalSessionId:'old-class',targetSessionId:session,startsAt:start});
 assert.equal(f.calls.some(x=>x.includes('confirm_registration')),false);
 assert.equal((await f.call('move-requests',{}, {'x-landerware-owner-session':'synthetic-owner'})).status,200);
});
