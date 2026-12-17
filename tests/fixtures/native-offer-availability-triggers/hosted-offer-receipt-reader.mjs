// Staging-only readback. Wire lookup solely to a committed private receipt view.
// It may not finalize payment, consult Stripe, release a hold, or send notifications.
import {createHash} from 'node:crypto';

const authPattern=/^Bearer ([0-9a-f]{64})$/;
const checkoutPattern=/^cs_test_[a-zA-Z0-9]{1,240}$/;
const headers={'content-type':'application/json; charset=utf-8','cache-control':'no-store',
 'referrer-policy':'no-referrer','x-content-type-options':'nosniff'};
const send=(status,code=200)=>new Response(JSON.stringify({status}),{status:code,headers});
export function createHostedOfferReceiptReader({lookup,siteOrigin,clock=Date.now}) {
 const origin=new URL(siteOrigin);
 if(origin.protocol!=='https:'||origin.href!==origin.origin+'/'||typeof lookup!=='function')
  throw Error('receipt_reader_incomplete');
 return async request=>{
  const u=new URL(request.url);
  if(u.origin!==origin.origin||u.pathname!=='/api/offer-receipt/'||u.search)
   return send('unavailable',404);
  if(request.method!=='GET')return send('unavailable',405);
  const agentOrigin=request.headers.get('origin');
  if(agentOrigin&&agentOrigin!==origin.origin)return send('unavailable',403);
  const token=authPattern.exec(request.headers.get('authorization')??'')?.[1];
  const checkout=request.headers.get('x-offer-checkout-id')??'';
  if(!token||!checkoutPattern.test(checkout))return send('unavailable',404);
  let row;
  try {row=await lookup(createHash('sha256').update(token,'ascii').digest('hex'));}
  catch {return send('unavailable',503);}
  if(!row||row.mode!=='test'||row.checkout!==checkout||
     !Number.isSafeInteger(row.expiresAt)||row.expiresAt<=clock())return send('unavailable',404);
  if(row.status==='confirmed'&&row.rosterCommitted===true&&row.paymentVerified===true)return send('confirmed');
  if(row.status==='payment_review'&&row.paymentVerified===true)return send('paid_needs_review');
  if(row.status==='expired'&&row.paymentVerified===false)return send('expired_unpaid');
  return send('verifying');
 };
}
