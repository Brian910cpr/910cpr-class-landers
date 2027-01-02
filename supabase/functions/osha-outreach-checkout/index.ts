
import Stripe from 'npm:stripe@18.5.0';
import {approvedCatalog,normalizeOrder,signedPayment,stripeCheckoutBody,uuid} from './domain.mjs';

const env=(k:string)=>Deno.env.get(k)||'';
const live=env('OSHA_CHECKOUT_MODE')==='live';
const mode=env('OSHA_CHECKOUT_MODE');
const testOrigin=env('OSHA_SANDBOX_ORIGIN');
const site=live?'https://www.910cpr.com':testOrigin;
const key=env('OSHA_STRIPE_SECRET_KEY');
const serviceKey=env('SUPABASE_SERVICE_ROLE_KEY');
const db=env('SUPABASE_URL')+'/rest/v1/';
const secret=env('OSHA_STRIPE_WEBHOOK_SECRET');
const properMode=(live||mode==='sandbox')&&/^https:\/\/[a-z0-9.-]+(?::[0-9]+)?$/i.test(site)&&
 (live||!['https://910cpr.com','https://www.910cpr.com'].includes(site))&&
 new RegExp('^(sk|rk)_'+(live?'live':'test')+'_').test(key);
const stripe=properMode?new Stripe(key,{httpClient:Stripe.createFetchHttpClient()}):null;
const provider=Stripe.createSubtleCryptoProvider();

async function content(req:Request){
 if(!req.body)throw Error('bad_request');
 const reader=req.body.getReader(), chunks=[];let total=0;
 try{
  while(true){const {done,value}=await reader.read();if(done)break;total+=value.byteLength;if(total>65536){await reader.cancel();throw Error('request_too_large');}chunks.push(value);}
 }finally{reader.releaseLock();}
 const bytes=new Uint8Array(total);let i=0;for(const sub of chunks){bytes.set(sub,i);i+=sub.byteLength;}
 return new TextDecoder('utf-8',{fatal:true}).decode(bytes);
}
async function query(path:string,body?:object){
 const r=await fetch(db+path,{method:body?'POST':'GET',headers:{'content-type':'application/json',apikey:serviceKey,authorization:'Bearer '+serviceKey},...(body?{body:JSON.stringify(body)}:{}),signal:AbortSignal.timeout(12000)});
 const t=await r.text();const data=t?JSON.parse(t):null;
 if(!r.ok){throw Error(data?.message==='idempotency_conflict'?'idempotency_conflict':data?.message==='catalog_unavailable'?'catalog_unavailable':data?.message==='price_changed'?'price_changed':'service_unavailable');}
 return data;
}
const rpc=(name:string,body:object)=>query('rpc/osha_outreach_'+name,body);
function validStripeUrl(raw:string){
 const u=new URL(raw);
 if(u.origin!=='https://checkout.stripe.com'||!u.pathname.startsWith('/c/pay/'))throw Error('service_unavailable');
 return u.href;
}
Deno.serve(async req=>{
 const route=new URL(req.url).pathname.split('/').filter(Boolean).at(-1);
 const origin=req.headers.get('origin')||'';
 const cors=origin===site?{'Access-Control-Allow-Origin':site,'Access-Control-Allow-Headers':'content-type','Access-Control-Allow-Methods':'GET, POST, OPTIONS',Vary:'Origin'}:{};
 const response=(data:object,status=200)=>Response.json(data,{status,headers:{...cors,'Cache-Control':'no-store'}});
 if(req.method==='OPTIONS')return new Response(null,{status:origin===site?204:403,headers:cors});
 if(!stripe||!serviceKey||!secret.startsWith('whsec_'))return response({error:'checkout_unavailable'},503);
 if(route==='webhook'&&req.method==='POST'){
  let event;
  try{const signature=req.headers.get('stripe-signature')||'';event=await stripe.webhooks.constructEventAsync(await content(req),signature,secret,300,provider);}
  catch{return response({error:'invalid_signature'},400);}
  try{
   const paid=signedPayment(event,live);
   if(!paid)return response({received:true});
   await rpc('settle',{p_order:paid.orderId,p_session:paid.sessionId,p_payment:paid.paymentIntent,p_event:paid.eventId,p_amount:paid.amount,p_live:paid.live});
   return response({received:true});
  }catch{
   // Retryable, including a payment delivered before checkout's session bind. Do not emit PII.
   return response({error:'payment_not_reconciled'},503);
  }
 }
 if(origin&&origin!==site)return response({error:'origin_not_allowed'},403);
 if(route==='status'&&req.method==='GET'){
  const token=new URL(req.url).searchParams.get('receipt');
  if(!uuid(token))return response({error:'invalid_receipt'},400);
  try{
   const [row]=await query('osha_outreach_orders?select=paid_at&public_receipt=eq.'+token+'&live=eq.'+live+'&limit=1');
   return row?response({status:row.paid_at?'paid':'pending'}):response({error:'receipt_not_found'},404);
  }catch{return response({error:'service_unavailable'},503);}
 }
 if(env('OSHA_SALES_APPROVED')!=='1')return response({error:'checkout_unavailable'},503);
 try{
  if((route!=='catalog'||req.method!=='GET')&&(route!=='start'||req.method!=='POST'))return response({error:'not_found'},404);
  if(route==='start'&&origin!==site)return response({error:'origin_not_allowed'},403);
  const catalog=approvedCatalog(await query('osha_outreach_catalog?select=variant_key,hsi_sku,unit_cents,enabled&enabled=eq.true'));
  if(route==='catalog')return response({products:Object.entries(catalog).map(([id,{hours,sector,language,unitCents,label}])=>({id,hours,sector,language,unitCents,label}))});
  const clean=normalizeOrder(JSON.parse(await content(req)),catalog);
  const prepared=await rpc('prepare',{p_key:clean.requestKey,p_email:clean.payerEmail,p_students:clean.students,p_live:live,p_expected:clean.expectedTotal});
  const order=Array.isArray(prepared)?prepared[0]:prepared;
  if(!order?.id)throw Error('service_unavailable');
  if(order.paid_at)return response({paid:true,receipt:order.public_receipt});
  // Follow Stripe's persisted idempotency result only within its guaranteed replay window.
  if(!order.stripe_session&&Date.now()-Date.parse(order.created_at)>23*3600*1000)return response({error:'order_expired'},409);
  let checkout;
  if(order.stripe_session)checkout=await stripe.checkout.sessions.retrieve(order.stripe_session);
  else {
   // REST uses the same Stripe account; the immutable order snapshot controls every amount.
   const stripeResponse=await fetch('https://api.stripe.com/v1/checkout/sessions',{method:'POST',
     headers:{'Authorization':'Bearer '+key,'Content-Type':'application/x-www-form-urlencoded','Idempotency-Key':'osha-outreach-'+order.id},
     body:stripeCheckoutBody(order,site),signal:AbortSignal.timeout(15000)});
   checkout=await stripeResponse.json();
   if(!stripeResponse.ok||!checkout.id)throw Error('service_unavailable');
   if(checkout.livemode!==live||checkout.client_reference_id!==order.id||checkout.amount_total!==order.amount||checkout.currency!=='usd')throw Error('service_unavailable');
   await rpc('bind',{p_order:order.id,p_session:checkout.id,p_live:live});
  }
  if(checkout.payment_status==='paid')return response({receipt:order.public_receipt});
  if(checkout.status!=='open'||!checkout.url)return response({error:'order_expired'},409);
  return response({checkoutUrl:validStripeUrl(checkout.url),receipt:order.public_receipt});
 }catch(e){
  const problem=e instanceof Error?e.message:'';
  const known=['invalid_order','invalid_variant','invalid_student','duplicate_student_email','invalid_payer','idempotency_conflict','request_too_large','price_changed'];
  if(known.includes(problem))return response({error:problem},400);
  if(e instanceof SyntaxError)return response({error:'invalid_order'},400);
  return response({error:problem==='catalog_unavailable'?'checkout_unavailable':'service_unavailable'},503);
 }
});
