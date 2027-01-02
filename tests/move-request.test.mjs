import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {createServer} from 'node:http';
import {execFileSync} from 'node:child_process';
import {localStart,SITE,validToken} from '../supabase/functions/registration-reschedule/policy.mjs';
const edge=readFileSync(new URL('../supabase/functions/registration-reschedule/index.ts',import.meta.url),'utf8')
 .replace(/^import .*$/gm,'').replace(/export /g,'').replace(/^if\(import\.meta\.main\).*$/m,'')
 .replace("await import('../_shared/owner-session.ts')","{ownerConfig:()=>({url:'https://mock.test',key:'mock'})}");
const cap='lw_m_'+'a'.repeat(64), start=new Date(Date.now()+86400000).toISOString(), old=new Date(Date.now()+7200000).toISOString();
const current={status:'pending',firstName:'Synthetic',course:'BLS',currentStartsAt:old};
const session='34af4300-d1ba-4fbd-8895-cb175d96afd8',link='lw-'+session,privateId='67012faf-76b7-43bd-98fc-392f5f496b4e';
const target={id:session,startsAt:start,course:'BLS',location:'Shipyard'};
function fixture({enabled=true,expired=false,full=false,seated=true,pg=null}={}){
 const queued=new Map(),calls=[];
 const requestId='05fc03f6-3c9f-49ca-88c8-6498871d7149', claimId='4ce57078-7716-4b87-ae25-07160c59342f';
 const ownerRest=async(path,init)=>{
  calls.push(path);
  if(path.startsWith('class_sessions?id=in'))return [{id:session,external_class_id:link}];
  if(path.startsWith('class_sessions?id=eq'))return [{start_at:old}];
  if(path.startsWith('registrations?class_session'))return seated?[{id:'synthetic-seat'}]:[];
  if(path.startsWith('registrations?id=eq'))return [{id:'existing-registration',customer_id:'synthetic',class_session_id:'old-class'}];
  if(path.startsWith('registration_reschedule_links?'))return [{id:'synthetic-link',registration_id:'existing-registration'}];
  if(path.startsWith('landerware_messages?on_conflict')){const item=JSON.parse(init.body);if(pg){
   const q=pg.quote;
   pg.sql(`insert into public.landerware_messages(operational_registration_id,template_key,subject,body_text,idempotency_key)
     values('${pg.registration}',${q(item.template_key)},${q(item.subject)},${q(item.body_text)},${q(item.idempotency_key)})
     on conflict(idempotency_key) do nothing`);
  }else queued.set(item.idempotency_key,item);return null;}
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
 if(pg&&key==='registration_move_interest_pending')return Response.json(pg.json('select public.registration_move_interest_pending()'));
 if(pg&&key==='claim_registration_move_interest')return Response.json(pg.json('select public.claim_registration_move_interest()'));
 if(pg&&key==='ack_registration_move_interest'){
  const {p_message_id:m,p_claim_id:c}=JSON.parse(options.body);
  try{return Response.json(pg.json(`select public.ack_registration_move_interest(${pg.quote(m)},${pg.quote(c)})`));}
  catch{return Response.json({message:'move_request_claim_unavailable'},{status:409});}
 }
 if(key==='registration_move_interest_pending')return Response.json([...queued.values()]);
 if(key==='claim_registration_move_interest')return Response.json({request:{id:requestId,claimId}});
 if(key==='ack_registration_move_interest'){
  assert.deepEqual(JSON.parse(options.body),{p_message_id:requestId,p_claim_id:claimId});
  return Response.json({acknowledged:true,requestId});
 }
 assert.equal(key,'registration_reschedule_context');
 const matches=JSON.parse(options.body).p_published_ids?.includes(link);
 return Response.json({...current,options:matches?[target,{...target,id:privateId}]:[]});
 };
 const handler=vm.runInNewContext(edge+'\nhandler',{Deno:{env:{get:()=>enabled?'true':null}},ownerRest,fetch,Response,URL,AbortSignal,localStart,SITE,validToken,tokenHash:async x=>x,authorizedOwner:async r=>r.headers.get('x-landerware-owner-session')==='synthetic-owner'});
 return {handler,calls,queued,requestId,claimId,call:(route,body={},headers={})=>handler(new Request('https://mock.test/'+route,{method:'POST',headers:{'x-reschedule-token':cap,...headers},body:JSON.stringify(body)}))};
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
test('queue routes require owner auth, validate exact acknowledgement and honor flag',async()=>{
 const f=fixture(), owner={'x-landerware-owner-session':'synthetic-owner'};
 for(const route of ['move-requests','claim-move-request','ack-move-request']) {
  assert.equal((await f.call(route)).status,401);
  assert.equal((await fixture({enabled:false}).call(route,{},owner)).status,404);
 }
 assert.equal((await f.call('ack-move-request',{requestId:f.requestId},owner)).status,400);
 assert.deepEqual(await (await f.call('claim-move-request',{},owner)).json(),{request:{id:f.requestId,claimId:f.claimId}});
 assert.deepEqual(await (await f.call('ack-move-request',{requestId:f.requestId,claimId:f.claimId},owner)).json(),{acknowledged:true,requestId:f.requestId});
 assert.equal(f.calls.some(x=>x.includes('confirm_registration')||x.includes('deliver')),false);
});

const db=process.env.RESCHEDULE_MOVE_HTTP_TEST_DATABASE;
test('loopback HTTP and PostgreSQL recover one durable intake after crash before ACK',{skip:!db},async()=>{
 // Refuse arbitrary PostgreSQL targets. This schema and work sink are synthetic, never a deployed Dot queue.
 assert.equal(db,'reschedule_test');
 const sql=statement=>execFileSync('psql',['-X','-h','127.0.0.1','-p','5432','-U','postgres','-d',db,'-v','ON_ERROR_STOP=1','-Atq','-c',statement],{encoding:'utf8',stdio:['ignore','pipe','pipe'],env:{PATH:process.env.PATH}}).trim();
 const quote=v=>"'"+String(v).replaceAll("'","''")+"'";
 const json=v=>JSON.parse(sql(v));
 const registration='5320a0ec-9854-45f3-bac6-79b6186d3922';
 const f=fixture({pg:{sql,quote,json,registration}});
 const server=createServer(async(req,res)=>{
  try{
   const chunks=[];for await(const chunk of req)chunks.push(chunk);
   const ret=await f.handler(new Request('http://127.0.0.1'+req.url,{method:req.method,headers:req.headers,body:Buffer.concat(chunks)}));
   res.writeHead(ret.status,Object.fromEntries(ret.headers));res.end(await ret.text());
  }catch{res.writeHead(500);res.end();}
 });
 await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve);});
 const post=(route,body={},headers={})=>fetch('http://127.0.0.1:'+server.address().port+'/'+route,
  {method:'POST',headers:{'content-type':'application/json',...headers},body:JSON.stringify(body)});
 const owner={'x-landerware-owner-session':'synthetic-owner'},publicHeaders={'x-reschedule-token':cap};
 const receiptIds=()=>sql("select count(*) from public.registration_move_interest_receipts where acknowledged_at is not null");
 const pendingCount=()=>sql("select count(*) from public.landerware_messages where template_key='registration-move-interest-v1' and delivery_status='pending'");
 const saveWork=request=>sql(`insert into move_http_test.work_items values(${quote(request.id)},${quote(request.registrationId)})
   on conflict(request_id) do nothing`);
 try{
  sql('create schema move_http_test; create table move_http_test.work_items(request_id uuid primary key, registration_id uuid not null)');
  for(const route of ['move-requests','claim-move-request','ack-move-request']){
   assert.equal((await post(route,{},publicHeaders)).status,401);
  }
  assert.equal((await post('confirm',{sessionId:session},publicHeaders)).status,404);
  for(let i=0;i<2;i++)assert.equal((await (await post('request-move',{sessionId:session},publicHeaders)).json()).status,'requested');
  assert.equal(pendingCount(),'1');
  const first=(await (await post('claim-move-request',{},owner)).json()).request;
  assert.equal(first.registrationId,registration);assert.equal(first.selection.targetSessionId,session);
  saveWork(first);
  assert.equal(receiptIds(),'0');
  assert.equal((await (await post('claim-move-request',{},owner)).json()).request,null);
  // Simulate a fresh worker after crash and lease expiry, with only the persisted work item available.
  sql(`update public.registration_move_interest_receipts set lease_until=now()-interval '1 second' where message_id=${quote(first.id)}`);
  const again=(await (await post('claim-move-request',{},owner)).json()).request;
  assert.equal(again.id,first.id);assert.notEqual(again.claimId,first.claimId);assert.equal(again.attempts,2);
  const stale=await post('ack-move-request',{requestId:first.id,claimId:first.claimId},owner);
  assert.equal(stale.ok,false);assert.equal(receiptIds(),'0');
  saveWork(again);
  assert.equal(sql('select count(*) from move_http_test.work_items'),'1');
  for(let i=0;i<2;i++)assert.equal((await (await post('ack-move-request',{requestId:again.id,claimId:again.claimId},owner)).json()).requestId,again.id);
  assert.equal(receiptIds(),'1');assert.equal(pendingCount(),'1');
  assert.equal((await (await post('claim-move-request',{},owner)).json()).request,null);
  assert.equal(f.calls.some(x=>/confirm_registration|deliver_registration/.test(x)),false);
 }finally{await new Promise(resolve=>server.close(resolve));}
});
