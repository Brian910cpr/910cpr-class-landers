// Isolated Stripe Sandbox ingress proof. No roster, payment or email credentials.
const path='/webhooks/stripe/sandbox-delivery';
const sql='INSERT INTO stripe_sandbox_receipt (event_id, session_id, order_id, amount_cents) VALUES (?1, ?2, ?3, ?4) ON CONFLICT (event_id) DO NOTHING';
const maxWindowMs=60*60*1000;
const output=(status)=>new Response(null,{status,headers:{'cache-control':'no-store'}});
const check=(v,p)=>typeof v==='string'&&p.test(v);
async function bodyBytes(req){
  if(!req.body)throw Error('empty');
  const reader=req.body.getReader(), parts=[];let size=0;
  try {for(;;){const {done,value}=await reader.read();if(done)break;
    size+=value.byteLength;if(size>262144){void reader.cancel().catch(()=>{});throw Error('size');}parts.push(value);
  }}finally{reader.releaseLock();}
  const bytes=new Uint8Array(size);let offset=0;
  for(const p of parts){bytes.set(p,offset);offset+=p.byteLength;}
  return bytes;
}
export async function receiveSandboxDelivery(req,env,now=Date.now()){
 const u=new URL(req.url);
 if(u.pathname!==path||u.search||req.method!=='POST')return output(404);
 const deadline=Number(env?.STRIPE_SANDBOX_EXPIRES_MS);
 if(env?.STRIPE_SANDBOX_ENABLED!=='true' || !check(env.STRIPE_SANDBOX_EXPIRES_MS,/^[0-9]{13}$/)||
    !Number.isSafeInteger(now)||!Number.isSafeInteger(deadline)||deadline<=now||deadline-now>maxWindowMs||
    !check(env.STRIPE_SANDBOX_SIGNING_SECRET,/^whsec_[A-Za-z0-9_-]{12,120}$/) ||
    !check(env.STRIPE_SANDBOX_SESSION,/^cs_test_[A-Za-z0-9]{1,250}$/) ||
    !check(env.STRIPE_SANDBOX_ORDER,/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i) ||
    !check(env.STRIPE_SANDBOX_ACCOUNT,/^acct_[A-Za-z0-9]+$/) ||
    env.STRIPE_SANDBOX_AMOUNT!=='19000'||typeof env.RECEIPTS?.prepare!=='function')return output(503);
 const rawSignature=req.headers.get('stripe-signature');
 if(!rawSignature||rawSignature.length>2048)return output(400);
 const headers=rawSignature.split(',').map(x=>x.trim().split('='));
 const stamps=headers.filter(([k])=>k==='t').map(([,v])=>v);
 const hashes=headers.filter(([k,v])=>k==='v1'&&check(v,/^[A-Fa-f0-9]{64}$/)).map(([,v])=>v);
 const [stamp]=stamps;
 if(stamps.length!==1||!check(stamp,/^[0-9]{1,12}$/)||!Number.isFinite(now)||
    Math.abs(Math.floor(now/1000)-Number(stamp))>300||!hashes.length||hashes.length>8)return output(400);
 let e;
 try {
   const bytes=await bodyBytes(req), enc=new TextEncoder(), prefix=enc.encode(stamp+'.');
   const message=new Uint8Array(prefix.length+bytes.length);message.set(prefix);message.set(bytes,prefix.length);
   const key=await crypto.subtle.importKey('raw',enc.encode(env.STRIPE_SANDBOX_SIGNING_SECRET),{name:'HMAC',hash:'SHA-256'},false,['verify']);
   const valid=await Promise.all(hashes.map(v=>crypto.subtle.verify('HMAC',key,Uint8Array.from(v.match(/../g),b=>Number.parseInt(b,16)),message)));
   if(!valid.some(Boolean))return output(400);
   e=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
 } catch{return output(400);}
 if(e?.livemode!==false||(e.account!=null&&e.account!==env.STRIPE_SANDBOX_ACCOUNT))return output(400);
 const s=e?.data?.object;
 if(e.type!=='checkout.session.completed'||s?.id!==env.STRIPE_SANDBOX_SESSION)return output(200);
 if(!check(e.id,/^evt_[A-Za-z0-9]{1,240}$/)||s.livemode!==false||s.mode!=='payment'||s.status!=='complete'||
    s.payment_status!=='paid'||s.amount_total!==19000||s.currency!=='usd'||s.client_reference_id!==env.STRIPE_SANDBOX_ORDER||
    s.metadata?.landerware_offer_order_id!==env.STRIPE_SANDBOX_ORDER||s.metadata?.landerware_order_id!==env.STRIPE_SANDBOX_ORDER)return output(400);
 // Acknowledge only after a durable receipt; never store body, contact or payment method.
 try {
   const result=await env.RECEIPTS.prepare(sql).bind(e.id,s.id,s.client_reference_id,s.amount_total).run();
   return output(result?.success===true?200:503);
 }catch{return output(503);}
}
export default {fetch:(req,env)=>receiveSandboxDelivery(req,env)};
