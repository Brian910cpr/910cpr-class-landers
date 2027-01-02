// Test-only webhook adapter, suitable for Stripe CLI forwarding to loopback.
// Its caller supplies the secret out of band and a private roster adapter.
// Never install this under the live registration webhook or log raw events.
import {createHmac,timingSafeEqual} from 'node:crypto';
import {dispatchVerifiedOfferEvent} from './offer-webhook-dispatch.mjs';

const reply=(status,body)=>new Response(JSON.stringify(body),{status,headers:{'content-type':'application/json','cache-control':'no-store'}});
const reject=()=>reply(400,{ok:false,error:'Invalid Stripe test notification'});
const testSession=/^cs_test_[a-zA-Z0-9]+$/;
const uuid=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const account=/^acct_[a-zA-Z0-9]+$/;
const maxBytes=256*1024;

async function boundedBody(req){
  if(!req.body)throw Error('missing_body');
  const chunks=[];let n=0;const reader=req.body.getReader();
  try{
    while(true){
      const {done,value}=await reader.read();if(done)break;
      n+=value.byteLength;
      if(n>maxBytes){void reader.cancel().catch(()=>{});throw Error('body_limit');}
      chunks.push(value);
    }
  }finally{reader.releaseLock();}
  return Buffer.concat(chunks,n);
}

export function createStripeSignedTestReceiver({signingSecret,scope,report,now=Date.now}){
 if(typeof signingSecret!=='string'||!/^whsec_[a-zA-Z0-9_\-]{12,120}$/.test(signingSecret)||
    typeof scope!=='function'||typeof report!=='function'||typeof now!=='function')
   throw Error('missing_test_receiver_configuration');
 return async req=>{
   if(req.method!=='POST')return reply(405,{ok:false});
   if(new URL(req.url).pathname!=='/webhooks/stripe/test-offer')return reply(404,{ok:false});
   const supplied=req.headers.get('stripe-signature');
   if(!supplied||supplied.length>2048)return reject();
   const parts=supplied.split(',').map(s=>s.trim().split('='));
   const timestamps=parts.filter(([k])=>k==='t').map(([,v])=>v);
   const timestamp=timestamps[0];
   if(timestamps.length!==1||typeof timestamp!=='string'||!/^\d{1,12}$/.test(timestamp)||
      !Number.isFinite(now())||Math.abs(Math.floor(now()/1000)-Number(timestamp))>300)return reject();
   const candidates=parts.filter(([k,v])=>k==='v1'&&/^[a-f0-9]{64}$/i.test(v||''));
   if(candidates.length===0||candidates.length>8)return reject();
   let raw,e;
   try{
     raw=await boundedBody(req);
     const mac=createHmac('sha256',signingSecret).update(timestamp+'.').update(raw).digest();
     if(!candidates.some(([,v])=>timingSafeEqual(mac,Buffer.from(v,'hex'))))return reject();
     e=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(raw));
   }catch{return reject();}
   const s=e?.data?.object;
   if(e?.livemode!==false)return reject();
   if(!s?.metadata||!Object.hasOwn(s.metadata,'landerware_offer_order_id'))return reply(200,{ok:true,status:'ignored'});
   if(s.livemode!==false||!testSession.test(s.id||'')||!uuid.test(s.client_reference_id||'')||
      (e.account!=null&&!account.test(e.account)))return reject();
   // Only this run's synthetic hold/session can be processed. The report
   // adapter independently queries the same test account for paid evidence.
   let permitted;
   try{permitted=await scope({checkoutId:s.id,holdId:s.client_reference_id,account:e.account??null});}
   catch{return reply(503,{ok:false,status:'retry'});}
   if(permitted!==true)return reply(200,{ok:true,status:'ignored'});
   const result=await dispatchVerifiedOfferEvent(e,{expectedLive:false,report});
   return result?reply(result.status,result.body):reject();
 };
}
