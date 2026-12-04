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
