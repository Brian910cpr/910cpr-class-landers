import test from 'node:test';
import assert from 'node:assert/strict';
import {createHmac} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';
import {overlaySource,createHostedOfferCallback,ROUTE_ANCHOR,ROUTE_INSERT} from './hosted-offer-overlay.mjs';

const snapshot=process.env.LW_EXACT_V16_SOURCE;
const id='12345678-a123-4567-b123-0123456789ab';
const session={id:'cs_test_SignedFixture',object:'checkout.session',mode:'payment',status:'complete',payment_status:'paid',
  livemode:false,client_reference_id:id,amount_total:9500,currency:'usd',payment_intent:'pi_SignedFixture',
  metadata:{landerware_order_id:id,landerware_offer_order_id:id}};
const event={type:'checkout.session.completed',livemode:false,data:{object:session}};
const secret='isolated-test-signing-fixture';
function request(payload,good=true){
  const body=JSON.stringify(payload),timestamp=Math.floor(Date.now()/1000);
  const sig=createHmac('sha256',good?secret:'incorrect').update(timestamp+'.'+body).digest('hex');
  return new Request('https://sandbox.invalid/',{method:'POST',body,headers:{'stripe-signature':'t='+timestamp+',v1='+sig}});
}
test('exact deployed handler authenticates first, isolates offers and preserves the existing retail path',{skip:!snapshot},async()=>{
  const source=readFileSync(snapshot,'utf8');
  const code=stripTypeScriptTypes(overlaySource(source).split('\n').filter(l=>!l.startsWith('import ')).join('\n'));
  let handler,seats=0,retrievals=0,existingLookups=0,retailCalls=0;
  const db={from(table){
    if(table==='landerware_integration_secrets')return {select:()=>({eq:()=>({maybeSingle:async()=>({data:{secret_value:secret}})})})};
    assert.equal(table,'landerware_public_orders');existingLookups++;
    return {select:()=>({eq:()=>({maybeSingle:async()=>({data:null})})})};
  },rpc:async name=>{assert.equal(name,'confirm_retail_payment');retailCalls++;return {data:{ok:true}};}};
  const offerCallback=createHostedOfferCallback({enabled:true,expectedLive:false,stripeAccount:'acct_Fixture',
    retrieve:async()=>{retrievals++;return {account:'acct_Fixture',session};},
    loadHold:async()=>({id,checkout_id:session.id,state:seats?'paid':'held',final_cents:9500,quantity:1,currency:'usd',snapshot:{course_id:'23dfcfa7-4224-46ed-8d45-64d43d5425db'}}),
    applyPaid:async()=>{seats ||= 1;return {status:'paid',classSessionId:id};}});
  Function('Deno','createClient','offerCallback',code)({serve:h=>{handler=h},env:{get:()=>undefined}},()=>db,offerCallback);
  const bad=await handler(request(event,false)); assert.equal(bad.status,400);assert.equal(retrievals,0);assert.equal(existingLookups,0);
  for(let i=0;i<2;i++){const ok=await handler(request(event)); assert.equal((await ok.json()).status,'confirmed');}
  assert.equal(retrievals,2); assert.equal(seats,1);assert.equal(existingLookups,0);
  const retail=structuredClone(event);delete retail.data.object.metadata.landerware_offer_order_id;
  const ok=await handler(request(retail));assert.equal(ok.status,200);assert.equal(existingLookups,1);assert.equal(retailCalls,1);
});

const verifySeam='  if(!await verify(raw,sig))return reply({},400);\n';
const parseSeam='  try{event=JSON.parse(raw)}catch{return reply({ok:false,error:"Invalid JSON"},400)}\n';
const legacySeam="\n  return db.from('landerware_public_orders');\n";
const knownShape=verifySeam+parseSeam+ROUTE_ANCHOR+legacySeam;

test('staged callback is inserted after signature check and before legacy routing',()=>{
  assert.equal(overlaySource(knownShape),verifySeam+parseSeam+ROUTE_INSERT+ROUTE_ANCHOR+legacySeam);
});
for(const [name,source] of [
  ['absent raw verification',parseSeam+ROUTE_ANCHOR+legacySeam],
  ['late raw verification',parseSeam+ROUTE_ANCHOR+'\n'+verifySeam+legacySeam],
  ['ambiguous raw verification',verifySeam+knownShape],
  ['absent legacy boundary',verifySeam+parseSeam+ROUTE_ANCHOR],
  ['early legacy boundary',verifySeam+legacySeam+parseSeam+ROUTE_ANCHOR],
  ['ambiguous route anchor',knownShape+ROUTE_ANCHOR],
  ['previously applied overlay',overlaySource(knownShape)]
]){
  test('refuses '+name,()=>{
    assert.throws(()=>overlaySource(source),{message:'deployed_webhook_shape_changed'});
  });
}
