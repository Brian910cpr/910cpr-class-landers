// Synthetic rehearsal only. No private-host publication or Stripe credentials here.
// authorize() must verify the deployed platform's private viewer before routing.
const VIRTUAL='https://checkout-preview.example.test';
const ALLOWED=new Map([
 ['/register/',['GET']], ['/register/offer-123-preview.mjs',['GET']],
 ['/register/checkout/',['GET']], ['/api/offer-checkout/',['GET','POST']],
 ['/assets/site-theme.css',['GET']]
]);
const token=/^__Host-lw_preview_receipt=[a-f0-9]{64}$/;
const missing=()=>new Response('Not found.',{status:404,headers:{'cache-control':'no-store','x-robots-tag':'noindex, nofollow'}});
export function bindPrivateCheckoutPreview({origin,authorize,fixture}){
 const expected=new URL(origin);
 const host=expected.hostname;
 if(expected.protocol!=='https:'||expected.href!==expected.origin+'/'||expected.username||expected.password||
  !/^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(host)||/^[0-9.]+$/.test(host)||
  /(?:^|\.)910cpr\.com$|\.(?:test|invalid|local|localhost)$/.test(host)||
  typeof authorize!=='function'||typeof fixture!=='function')
  throw Error('private_preview_binding_required');
 return async req=>{
  const u=new URL(req.url);
  if(u.origin!==expected.origin||!ALLOWED.get(u.pathname)?.includes(req.method))return missing();
  const post=req.method==='POST',source=req.headers.get('origin');
  if(post&&(source!==expected.origin||u.search||
    req.headers.get('content-type')?.split(';')[0].trim().toLowerCase()!=='application/json'))return missing();
  try{
   if(await authorize(req)!==true)return missing();
   const headers=new Headers();
   if(post){headers.set('origin',VIRTUAL);headers.set('content-type','application/json');}
   if(u.pathname==='/register/checkout/'){
    const matches=(req.headers.get('cookie')||'').split(';').map(v=>v.trim()).filter(v=>v.startsWith('__Host-lw_preview_receipt='));
    if(matches.length===1&&token.test(matches[0]))headers.set('cookie',matches[0]);
   }
   const forwarded=new Request(VIRTUAL+u.pathname+u.search,{method:req.method,headers,...(post?{body:req.body,duplex:'half'}:{})});
   const output=await fixture(forwarded);
   if(output.status>=300&&output.status<400)return missing();
   const outgoing=new Headers(output.headers);
   outgoing.delete('location');outgoing.delete('access-control-allow-origin');
   if(!post||output.status!==200||!/^__Host-lw_preview_receipt=[a-f0-9]{64}; Path=\/; Secure; HttpOnly; SameSite=Lax; Max-Age=1200$/.test(outgoing.get('set-cookie')||''))
    outgoing.delete('set-cookie');
   outgoing.set('cache-control','no-store');outgoing.set('x-robots-tag','noindex, nofollow');
   return new Response(output.body,{status:output.status,headers:outgoing});
  }catch{return missing();}
 };
}
