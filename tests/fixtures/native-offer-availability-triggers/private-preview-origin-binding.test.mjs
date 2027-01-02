import assert from 'node:assert/strict';
import test from 'node:test';
import {bindPrivateCheckoutPreview} from './private-preview-origin-binding.mjs';

import {readFileSync} from 'node:fs';
import {createSecureOfferBrowserPreviewSite} from './offer-123-preview-site.mjs';
import {createHostedOfferStagingSite} from './hosted-offer-staging-site.mjs';

const origin='https://checkout.example.net',path='/api/offer-checkout/',tok='__Host-lw_preview_receipt='+'a'.repeat(64), validCookie=tok+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=1200';
const post=(target=origin,actual=origin)=>new Request(target+path,{method:'POST',headers:{origin:actual,'content-type':'application/json',cookie:'platform=private',authorization:'Bearer platform','x-forwarded-host':'other.example.net'},body:'{"test":true}'});
test('forged or absent authorization cannot reach the trusted synthetic fixture',async()=>{
 let called=0;const bind=authorize=>bindPrivateCheckoutPreview({origin,authorize,fixture:async()=>{called++;return new Response('test');}});
 assert.throws(()=>bindPrivateCheckoutPreview({origin:'https://www.910cpr.com',authorize:()=>true,fixture:()=>null}),/private_preview_binding_required/);
 assert.equal((await bind(()=>false)(post())).status,404);
 assert.equal((await bind(()=>{throw Error('unknown');})(post())).status,404);
 assert.equal((await bind(()=>true)(post(origin,'https://foreign.example.net'))).status,404);
 assert.equal((await bind(()=>true)(post('https://foreign.example.net'))).status,404);
 assert.equal(called,0);
});
test('authorized same-origin test POST preserves body, not viewer credentials',async()=>{
 const h=bindPrivateCheckoutPreview({origin,authorize:r=>r.headers.get('authorization')==='Bearer platform',fixture:async r=>{
  assert.equal(r.url,'https://checkout-preview.example.test'+path);
  assert.equal(r.headers.get('origin'),'https://checkout-preview.example.test');
  assert.equal(r.headers.get('cookie'),null); assert.equal(r.headers.get('authorization'),null);
  assert.equal(r.headers.get('x-forwarded-host'),null);
  assert.deepEqual(await r.json(),{test:true});
  return Response.json({checkoutUrl:'https://checkout.stripe.com/c/pay/cs_test_Fixture'},{headers:{'set-cookie':validCookie}});
 }});
 const out=await h(post());assert.equal(out.status,200);assert.equal(out.headers.get('set-cookie'),validCookie);assert.equal(out.headers.get('cache-control'),'no-store');
});
test('return sees only an exact single proof cookie and no outside routes or redirects',async()=>{
 const seen=[];
 const h=bindPrivateCheckoutPreview({origin,authorize:()=>true,fixture:r=>{seen.push(r.headers.get('cookie'));return r.url.includes('redirect')?Response.redirect('https://other.example.net'):new Response('fixture');}});
 const get=(query,cookie)=>new Request(origin+'/register/checkout/?'+query,{headers:{cookie}});
 assert.equal((await h(get('payment=return','platform=secret; '+tok))).status,200);
 assert.equal((await h(get('payment=return',tok+'; '+tok))).status,200);
 assert.equal((await h(get('payment=redirect',tok))).status,404);
 assert.equal((await h(new Request(origin+'/api/prod-charge/'))).status,404);
 assert.deepEqual(seen,[tok,null,tok]);
});

test('actual rich checkout fixture runs behind the hosted-origin binding, with payment and roster both required',async()=>{
 const virtual='https://checkout-preview.example.test',offerId='lw-offer-v2-'+'a'.repeat(64),checkoutId='cs_test_Hosted';
 const source=readFileSync(process.env.LW_REGISTER_SOURCE||new URL('../../../docs/register/index.html',import.meta.url),'utf8');
 const previewModule=readFileSync(new URL('./offer-123-preview.mjs',import.meta.url),'utf8');
 let proof=null,receipt=null,starts=0;
 const stage=createHostedOfferStagingSite({origin:virtual,checkout:async req=>{starts++;return Response.json({checkoutUrl:'https://checkout.stripe.com/c/pay/'+checkoutId});},persistProof:async p=>{proof=p;receipt={checkout:p.checkoutId,expiresAt:p.expiresAt,mode:'test',status:'verifying'};return true;},lookupProof:async digest=>digest===proof?.digest?receipt:null});
 const fixture=createSecureOfferBrowserPreviewSite({origin:virtual,offerId,registerSource:source,previewModule,readAsset:async()=>null,checkout:stage,readReturn:stage});
 const h=bindPrivateCheckoutPreview({origin,authorize:r=>r.headers.get('authorization')==='Bearer viewer',fixture});
 const headers={authorization:'Bearer viewer'};
 assert.equal((await h(new Request(origin+'/register/?session='+offerId))).status,404);
 const selection=await h(new Request(origin+'/register/?session='+offerId,{headers}));
 assert.equal(selection.status,200);assert.match(await selection.text(),/offer-123-preview\.mjs/);
 const payload={offerId,intentId:'00000000-0000-4000-8000-000000000009',payerEmail:'one@example.test',students:[{email:'one@example.test'},{email:'two@example.test'}]};
 const start=await h(new Request(origin+path,{method:'POST',headers:{...headers,origin,'content-type':'application/json'},body:JSON.stringify(payload)}));
 assert.equal(start.status,200);
 const cookie=start.headers.get('set-cookie')?.split(';')[0];assert.ok(cookie);
 const ret=(proofCookie)=>h(new Request(origin+'/register/checkout/?payment=return&checkout='+checkoutId,{headers:{...headers,...(proofCookie?{cookie:proofCookie}:{})}}));
 assert.equal((await ret(null)).status,404);
 assert.match(await (await ret(cookie)).text(),/Checking your registration/);
 receipt={...receipt,status:'confirmed',rosterCommitted:true};
 assert.match(await (await ret(cookie)).text(),/Checking your registration/);
 receipt={...receipt,paymentVerified:true};
 assert.match(await (await ret(cookie)).text(),/Registration confirmed/);
 assert.equal(starts,1);
});
