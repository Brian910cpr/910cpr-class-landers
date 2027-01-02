import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createHostedOfferStagingSite} from './hosted-offer-staging-site.mjs';

const origin='https://checkout-stage.example.test',intentId='12345678-1234-4123-8123-123456789abc';
const checkoutId='cs_test_BoundTwoStudents';
const stripe='https://checkout.stripe.com/g/pay/'+checkoutId+'#fixture';
function fixture({providerUrl=stripe,proofAccepted=true}={}){
 const activity={calls:0,proofs:[],roster:false}, now=Date.now(),returnLink='/register/checkout/?payment=return&checkout=';
 const deps={origin,clock:()=>now,checkout:async req=>{
   activity.calls++;assert.equal((await req.json()).intentId,intentId);
   return Response.json({checkoutUrl:providerUrl,shouldNotLeaveAdmin:true});
 },persistProof:async proof=>{
   activity.proofs.push(proof);
   return proofAccepted&&proof.intentId===intentId&&proof.checkoutId===checkoutId;
 },lookupProof:async digest=>{
   const proof=activity.proofs.find(x=>x.digest===digest);
   return proof?{...proof,checkout:proof.checkoutId,status:'confirmed',rosterCommitted:activity.roster,paymentVerified:activity.roster}:null;
 }};
 const app=createHostedOfferStagingSite(deps);
 const begin=(requestOrigin=origin)=>app(new Request(origin+'/api/offer-checkout/',{method:'POST',
   headers:{origin:requestOrigin,'content-type':'application/json'},body:JSON.stringify({intentId})}));
 const get=(id=checkoutId,cookie)=>app(new Request(origin+returnLink+id,{headers:cookie?{cookie}:{}}));
 return {deps,activity,app,begin,get};
}
test('exact Stripe test checkout sets a private proof; only the committed roster changes the return page',async()=>{
 const f=fixture();
 assert.throws(()=>createHostedOfferStagingSite({...f.deps,origin:'https://www.910cpr.com'}),/isolated_checkout_site_required/);
 assert.equal((await f.get()).status,404);
 assert.equal((await f.begin('https://wrong.example.test')).status,400);
 assert.equal(f.activity.calls,0);
 const start=await f.begin(),body=await start.json();
 assert.deepEqual(body,{checkoutUrl:stripe});
 const cookie=start.headers.get('set-cookie');
 const token=cookie.match(/^__Host-lw_preview_receipt=([0-9a-f]{64});/)?.[1];
 assert.ok(token); assert.match(cookie,/Path=\/; Secure; HttpOnly; SameSite=Lax/);
 assert.equal(f.activity.proofs[0].digest,createHash('sha256').update(token,'ascii').digest('hex'));
 assert.ok(!JSON.stringify(f.activity.proofs).includes(token));
 const cookieOnly=cookie.split(';')[0];
 assert.equal((await f.get('cs_test_NotOurOrder',cookieOnly)).status,404);
 assert.match(await (await f.get(checkoutId,cookieOnly)).text(),/Checking your registration/);
 f.activity.roster=true;
 const confirmation=await f.get(checkoutId,cookieOnly);
 const html=await confirmation.text();
 assert.match(html,/Registration confirmed/);assert.ok(!html.includes(token));
 assert.equal(confirmation.headers.get('cache-control'),'no-store');
});
test('no proof cookie or provider link leaks for a live, foreign or unbound checkout',async()=>{
 for(const options of [
   {providerUrl:'https://checkout.stripe.com/g/pay/cs_live_NotTest'},
   {providerUrl:'https://other.example.test/g/pay/cs_test_BoundTwoStudents'},
   {proofAccepted:false}
 ]) {
   const f=fixture(options),r=await f.begin();
   assert.equal(r.status,503);assert.equal(r.headers.get('set-cookie'),null);
   assert.ok(!('checkoutUrl' in await r.json()));
 }
});
