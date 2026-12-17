// Test fixture only. Never infer a roster seat from the browser redirect.
const CHECKOUT=/^cs_test_[a-zA-Z0-9]{1,240}$/;
const TOKEN=/^[0-9a-f]{64}$/;
const COOKIE='__Host-lw_preview_receipt';
const headers={'content-type':'text/html; charset=utf-8','cache-control':'no-store',
 'content-security-policy':"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
 'referrer-policy':'no-referrer','x-content-type-options':'nosniff','x-robots-tag':'noindex, nofollow'};
const texts={
 confirmed:['Registration confirmed','Your registration is saved on the test roster.'],
 verifying:['Checking your registration','Payment does not reserve a seat until the roster is confirmed.'],
 paid_needs_review:['Registration needs review','The payment was recorded, but your seats are not confirmed. Do not start another payment.'],
 expired_unpaid:['This hold expired','No payment was recorded for this hold.'],
 canceled:['Checkout closed','Closing checkout does not confirm or release a seat.'],
 unavailable:['Registration status unavailable','Check again from your original checkout.']
};
const page=(k,status=200)=>{
 const [title,summary]=texts[k];
 return new Response('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+'</title><main><h1>'+title+'</h1><p>'+summary+'</p></main></html>',{status,headers});
};
export function createSandboxPreviewReturn({siteOrigin,receiptReader}){
 const origin=new URL(siteOrigin);
 if(origin.protocol!=='https:'||origin.href!==origin.origin+'/'||typeof receiptReader!=='function')
   throw Error('private_preview_return_incomplete');
 return async request=>{
   const u=new URL(request.url);
   if(u.origin!==origin.origin||u.pathname!=='/register/checkout/')return page('unavailable',404);
   if(request.method!=='GET')return page('unavailable',405);
   const flow=u.searchParams.get('payment');
   if(flow==='cancel'&&u.searchParams.size===1)return page('canceled');
   const checkout=u.searchParams.get('checkout');
   if(flow!=='return'||u.searchParams.size!==2||!CHECKOUT.test(checkout??''))return page('unavailable',404);
   const cookies=(request.headers.get('cookie')??'').split(';').map(s=>s.trim()).filter(s=>s.startsWith(COOKIE+'='));
   const token=cookies[0]?.slice(COOKIE.length+1);
   if(cookies.length!==1||!TOKEN.test(token??''))return page('unavailable',404);
   try{
      const proof=await receiptReader(new Request(origin.origin+'/api/offer-receipt/',{headers:{
        authorization:'Bearer '+token,'x-offer-checkout-id':checkout}}));
      if(!proof.ok)return page('unavailable',proof.status===503?503:404);
      const {status}=await proof.json();
      return Object.hasOwn(texts,status)&&status!=='canceled'&&status!=='unavailable'?page(status):page('unavailable',404);
   }catch{return page('unavailable',503);}
 };
}
