// Staging fixture only: return-page orchestration, never a payment authority.
// Private storage must bind one proof to an already committed, exact open order.
import {createHash,randomBytes} from 'node:crypto';
import {createHostedOfferReceiptReader} from './hosted-offer-receipt-reader.mjs';
import {createScopedOfferFeed} from './scoped-offer-feed.mjs';
import {createSandboxPreviewReturn} from './sandbox-preview-return.mjs';

const UUID=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const STRIPE_PATH=/^\/[cg]\/pay\/(cs_test_[A-Za-z0-9]{1,240})\/?$/;
const COOKIE='__Host-lw_preview_receipt';
// Readback has no power to extend the separate 15-minute calendar hold.
const READBACK_MAX_AGE_SECONDS=20 * 60;
const JSON_HEADERS={'content-type':'application/json; charset=utf-8','cache-control':'no-store',
 'referrer-policy':'no-referrer','x-content-type-options':'nosniff','x-robots-tag':'noindex, nofollow'};
const response=(x,status,extra={})=>new Response(JSON.stringify(x),{status,headers:{...JSON_HEADERS,...extra}});
const fail=()=>response({message:'Checkout status couldn’t start. No registration is confirmed.'},503);
const boundedJSON=async (req,limit)=>{
 if(!req.body) throw Error('missing_body');
 const reader=req.body.getReader();let count=0,t='';
 const decoder=new TextDecoder('utf-8',{fatal:true});
 try {
   for(;;){
    const {done,value}=await reader.read();
    if(done)return JSON.parse(t+decoder.decode());
    count+=value.byteLength;
    if(count>limit){void reader.cancel().catch(()=>{});throw Error('body_too_large');}
    t+=decoder.decode(value,{stream:true});
   }
 } finally {reader.releaseLock();}
};

export function createHostedOfferStagingSite({origin,checkout,persistProof,lookupProof,readOfferFeed=null,readOfferRevision=null,clock=Date.now}){
 const o=new URL(origin);
 if(o.protocol!=='https:'||o.href!==o.origin+'/'||!['test','invalid'].some(t=>o.hostname.endsWith('.'+t))||
    [checkout,persistProof,lookupProof,clock].some(f=>typeof f!=='function')||
    (readOfferRevision!==null&&(typeof readOfferRevision!=='function'||typeof readOfferFeed!=='function')))
   throw Error('isolated_checkout_site_required');
 const feeds=readOfferFeed==null?null:createScopedOfferFeed({origin:o.origin,readSnapshot:readOfferFeed,readCurrentRevision:readOfferRevision,clock});
 const feedPaths=new Set(['/offers.json','/landerware-sessions.ics','/go/live-offers']);
 const receiptReader=createHostedOfferReceiptReader({siteOrigin:o.origin,lookup:lookupProof,clock});
 const readReturn=createSandboxPreviewReturn({siteOrigin:o.origin,receiptReader});
 return async req=>{
   const u=new URL(req.url);
   if(u.origin!==o.origin)return response({message:'Not found.'},404);
   if(feeds&&feedPaths.has(u.pathname))return feeds(req);
   if(u.pathname==='/register/checkout/')return readReturn(req);
   if(u.pathname!=='/api/offer-checkout/')return response({message:'Not found.'},404);
   if(req.method==='GET')return checkout(req);
   if(req.method!=='POST')return response({message:'Method not allowed.'},405);
   if(req.headers.get('origin')!==o.origin||u.search||req.headers.get('content-type')?.split(';')[0].trim().toLowerCase()!=='application/json')
     return response({message:'Invalid checkout request.'},400);
   let body;
   try {body=await boundedJSON(req,12000);} catch{return response({message:'Invalid checkout request.'},400);}
   if(!UUID.test(body?.intentId??''))return response({message:'Invalid checkout request.'},400);
   try {
     // Origin and parsed body were checked; keep the private admission scope
     // of the existing transport, and never use browser-supplied pricing here.
     const begin=await checkout(new Request(u,{method:'POST',headers:req.headers,body:JSON.stringify(body)}));
     if(!begin.ok||begin.status!==200)return begin.ok?fail():begin;
     const {checkoutUrl}=await boundedJSON(begin,6000);
     const stripe=new URL(checkoutUrl),match=STRIPE_PATH.exec(stripe.pathname);
     if(stripe.origin!=='https://checkout.stripe.com'||stripe.username||stripe.password||!match)return fail();
     const token=randomBytes(32).toString('hex'),digest=createHash('sha256').update(token,'ascii').digest('hex');
     // Transactional adapter must confirm the committed order-to-Checkout
     // binding before writing hash-only state. No such record means no redirect.
     const accepted=await persistProof({intentId:body.intentId,checkoutId:match[1],mode:'test',digest,expiresAt:clock()+READBACK_MAX_AGE_SECONDS*1000});
     if(accepted!==true)return fail();
     return response({checkoutUrl},200,{'set-cookie':COOKIE+'='+token+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age='+READBACK_MAX_AGE_SECONDS});
   }catch{return fail();}
 };
}
