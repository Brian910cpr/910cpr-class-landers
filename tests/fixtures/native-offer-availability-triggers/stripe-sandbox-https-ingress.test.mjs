import test from 'node:test';
import assert from 'node:assert/strict';
import {createHmac} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {DatabaseSync} from 'node:sqlite';
import {receiveSandboxDelivery as run} from './stripe-sandbox-https-ingress.mjs';
const now=1796420000000,t=String(now/1000),order='ac611111-2222-3333-4444-555555555555',id='cs_test_Fixture',
 secret='whsec_fixture_only_123456',url='https://staging.example.test/webhooks/stripe/sandbox-delivery';
const evt={id:'evt_Fixture',type:'checkout.session.completed',livemode:false,data:{object:{id,livemode:false,mode:'payment',status:'complete',payment_status:'paid',amount_total:19000,currency:'usd',client_reference_id:order,metadata:{landerware_order_id:order,landerware_offer_order_id:order},customer_details:{email:'placeholder@example.test'}}}};
function testbed(){
 const rows=new Map();
 const env={STRIPE_SANDBOX_ENABLED:'true',STRIPE_SANDBOX_EXPIRES_MS:String(now+30*60*1000),STRIPE_SANDBOX_SIGNING_SECRET:secret,STRIPE_SANDBOX_SESSION:id,STRIPE_SANDBOX_ORDER:order,
 STRIPE_SANDBOX_ACCOUNT:'acct_Fixture',STRIPE_SANDBOX_AMOUNT:'19000',RECEIPTS:{prepare(sql){assert.match(sql,/ON CONFLICT/);return {bind(...args){return {async run(){
 if(!rows.has(args[0]))rows.set(args[0],args);return {success:true};
 }}}}}}};
 return {env,rows};
}
function req(body=evt,{timestamp=t,key=secret,href=url}={}){
 const raw=JSON.stringify(body),v=createHmac('sha256',key).update(timestamp+'.'+raw).digest('hex');
 return new Request(href,{method:'POST',body:raw,headers:{'stripe-signature':'t='+timestamp+',v1='+v}});
}
test('authentic scoped Sandbox event stores one durable receipt without PII on replay',async()=>{
 const {env,rows}=testbed();for(let i=0;i<2;i++)assert.equal((await run(req(),env,now)).status,200);
 assert.deepEqual([...rows.values()],[[evt.id,id,order,19000]]);
});
test('isolated receiver refuses bad proof and no writes happen',async()=>{
 const {env,rows}=testbed();for(const r of [req(evt,{key:'other'}),req(evt,{timestamp:String(+t-301)}),req({...evt,livemode:true}),req({...evt,account:'acct_Other'}),req({...evt,data:{object:{...evt.data.object,amount_total:1}}})])assert.equal((await run(r,env,now)).status,400);
 assert.equal((await run(req(evt,{href:'https://staging.example.test/'}),env,now)).status,404);
 assert.equal((await run(req({...evt,type:'other'}),env,now)).status,200);assert.equal(rows.size,0);
});
test('disabled or unavailable storage cannot acknowledge delivery',async()=>{
 const {env}=testbed();
 assert.equal((await run(req(),{...env,STRIPE_SANDBOX_ENABLED:'false'},now)).status,503);
 assert.equal((await run(req(),{...env,RECEIPTS:{prepare(){throw Error('offline');}}},now)).status,503);
});

test('missing, expired, or overly long run approval windows never acknowledge',async()=>{
 const {env,rows}=testbed();
 for(const deadline of [undefined,String(now),String(now-1),String(now+60*60*1000+1),'forever']){
  assert.equal((await run(req(),{...env,STRIPE_SANDBOX_EXPIRES_MS:deadline},now)).status,503);
 }
 assert.equal(rows.size,0);
});

test('failed receipt writes are retried and never acknowledge before SQLite stores the event',async()=>{
 const {env}=testbed(), db=new DatabaseSync(':memory:');
 try {
  db.exec(readFileSync(new URL('./stripe-sandbox-https-receipts.sql',import.meta.url),'utf8'));
  let writes=0;
  env.RECEIPTS={prepare(sql){return {bind(...args){return {run(){
   if(++writes===1)throw Error('temporary storage failure');
   if(writes===2)return {success:false};
   db.prepare(sql).run(...args);
   return {success:true};
  }}}}}};
  const send=async()=>run(req(),env,now);
  assert.equal((await send()).status,503);
  assert.equal((await send()).status,503);
  assert.equal(db.prepare('SELECT count(*) AS n FROM stripe_sandbox_receipt').get().n,0);
  assert.equal((await send()).status,200);
  assert.equal((await send()).status,200);
  const rows=db.prepare('SELECT event_id,session_id,order_id,amount_cents FROM stripe_sandbox_receipt').all();
  assert.deepEqual(rows.map(Object.values),[[evt.id,id,order,19000]]);
 } finally {db.close();}
});
