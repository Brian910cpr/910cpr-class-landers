// Local test fixture. Never configure this as the production checkout route.
import {randomBytes} from 'node:crypto';
import {renderOfferPreview,previewOfferId} from './offer-123-preview.mjs';

const ASSETS=new Map([
 ['/assets/site-theme.css','text/css; charset=utf-8'],
 ['/assets/registration-checkout-ux.css','text/css; charset=utf-8'],
 ['/images/logo.png','image/png']
]);
const CHECKOUT_PATH='/api/offer-checkout/';
const headers={'cache-control':'no-store','referrer-policy':'no-referrer','x-content-type-options':'nosniff',
 'x-robots-tag':'noindex, nofollow','x-frame-options':'DENY'};
const send=(body,status,type,extra={})=>new Response(body,{status,headers:{...headers,'content-type':type,...extra}});
const missing=()=>send('Not found.',404,'text/plain; charset=utf-8');

export function createOfferPreviewSite({origin,registerSource,previewModule,readAsset,checkout}) {
 const site=new URL(origin);
 if(site.href!==site.origin+'/' || site.protocol!=='http:' || site.hostname!=='127.0.0.1' || !site.port ||
    typeof registerSource!=='string'||typeof previewModule!=='string'||typeof checkout!=='function'||typeof readAsset!=='function')
  throw Error('private_loopback_preview_required');
 const fragment=renderOfferPreview(registerSource);
 if(fragment.split('<script type="module">').length!==2)throw Error('unexpected_preview_module');
 return async req=>{
   const url=new URL(req.url);
   if(url.origin!==site.origin)return missing();
   if(url.pathname===CHECKOUT_PATH){
     if(!['GET','POST'].includes(req.method))return send('Method not allowed.',405,'text/plain; charset=utf-8');
     if(req.method==='POST'&&req.headers.get('origin')!==site.origin)
       return send('Invalid origin.',403,'text/plain; charset=utf-8');
     try{
       const r=await checkout(req);
       // No browser redirects, cookies or cross-origin headers from the adapter.
       if(r.status>=300&&r.status<400)return send('Invalid checkout response.',502,'text/plain; charset=utf-8');
       return send(r.body,r.status,'application/json; charset=utf-8');
     }catch{return send('Preview checkout unavailable.',503,'text/plain; charset=utf-8');}
   }
   if(req.method!=='GET')return send('Method not allowed.',405,'text/plain; charset=utf-8');
   if(url.pathname==='/register/'){
     try{previewOfferId(url.search);}catch{return missing();}
     const nonce=randomBytes(18).toString('base64');
     const policy="default-src 'none'; script-src 'self' 'nonce-"+nonce+"'; connect-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
     return send(fragment.replace('<script type="module">','<script type="module" nonce="'+nonce+'">'),
       200,'text/html; charset=utf-8',{'content-security-policy':policy});
   }
   if(url.pathname==='/register/offer-123-preview.mjs'&&!url.search)
     return send(previewModule,200,'text/javascript; charset=utf-8');
   const type=ASSETS.get(url.pathname);
   if(!type)return missing();
   try{const asset=await readAsset(url.pathname);return asset==null?missing():send(asset,200,type);}
   catch{return missing();}
 };
}

const syntheticEmail=/^[a-z0-9][a-z0-9._+-]{0,63}@example\.test$/i;
const maxIntakeBytes=12000;

// Rewrite only an already-authorized local browser checkout to the reserved
// simulated HTTPS origin used by the in-process transport. Never fetch it.
export function bindLocalPreviewCheckout({offerId,transport,virtualOrigin='https://pilot.example.com'}){
 previewOfferId('?session='+encodeURIComponent(offerId));
 const target=new URL(virtualOrigin);
 if(target.origin!=='https://pilot.example.com'||target.href!==target.origin+'/'||typeof transport!=='function')
   throw Error('private_transport_binding_required');
 const invalid=()=>send(JSON.stringify({message:'Use synthetic student information in the preview.'}),400,'application/json; charset=utf-8');
 return async req=>{
   const url=new URL(req.url);
   if(url.pathname!==CHECKOUT_PATH)return missing();
   const next=new URL(CHECKOUT_PATH+url.search,target);
   if(req.method==='GET'){
     if(url.searchParams.size!==1||url.searchParams.get('offer')!==offerId)return missing();
     return transport(new Request(next));
   }
   if(req.method!=='POST'||url.search||req.headers.get('origin')!==url.origin||
      req.headers.get('content-type')?.split(';')[0].trim().toLowerCase()!=='application/json'||!req.body) return invalid();
   const reader=req.body.getReader(),decoder=new TextDecoder('utf-8',{fatal:true});
   let raw='',received=0;
   try{
     for(;;){
       const {done,value}=await reader.read();
       if(done){raw+=decoder.decode();break;}
       received+=value.byteLength;
       if(received>maxIntakeBytes){void reader.cancel().catch(()=>{});return invalid();}
       raw+=decoder.decode(value,{stream:true});
     }
     const payload=JSON.parse(raw);
     const people=payload?.students;
     if(payload?.offerId!==offerId||!syntheticEmail.test(payload.payerEmail??'')||
        !Array.isArray(people)||people.length!==2||!people.every(p=>syntheticEmail.test(p?.email??''))) return invalid();
   }catch{return invalid();}
   finally{reader.releaseLock();}
   return transport(new Request(next,{method:'POST',headers:{origin:target.origin,'content-type':'application/json'},body:raw}));
 };
}
