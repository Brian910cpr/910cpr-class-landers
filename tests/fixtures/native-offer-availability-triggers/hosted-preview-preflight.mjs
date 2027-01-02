// Read-only preflight for an explicitly provisioned isolated checkout.
// No checkout start, credentials, cookies, customer data, or production fallback.
import {createHash} from 'node:crypto';

const hex=/^[a-f0-9]{64}$/;
const offerPattern=/^lw-offer-v2-[a-f0-9]{64}$/;
const modulePath='/register/offer-123-preview.mjs';
const reserved=/^(?:localhost|.+\.(?:localhost|test|invalid))$/;
const production=/(?:^|\.)910cpr\.com$/;
const bounded=async (response,limit)=>{
 if(!response.body) throw Error('missing_preview_body');
 const reader=response.body.getReader();const chunks=[];let n=0;
 try{for(;;){const {value,done}=await reader.read();if(done)break;n+=value.byteLength;
  if(n>limit){await reader.cancel();throw Error('oversize_preview_body');}
  chunks.push(Buffer.from(value));}
 }finally{reader.releaseLock();}
 return Buffer.concat(chunks,n);
};
const privateDenied = new Set([401,403,404]);
export async function verifyHostedPreview({origin,offerId,expectedModuleSha256,read=fetch,readAnonymous=null}){
 const root=new URL(origin);
 if(root.protocol!=='https:'||root.href!==root.origin+'/'||root.username||root.password||
   reserved.test(root.hostname)||production.test(root.hostname)||root.hostname.endsWith('.')||
   !/^(?:[a-z0-9-]+\.)+[a-z0-9-]+$/.test(root.hostname)||/^[0-9.]+$/.test(root.hostname)||
   !offerPattern.test(offerId)||!hex.test(expectedModuleSha256)||typeof read!=='function'||
   (readAnonymous!==null&&(typeof readAnonymous!=='function'||readAnonymous===read)))
  throw Error('isolated_preview_pin_required');
 const get=async(path,type,code)=>{
  const url=new URL(path,root);
  const r=await read(url.href,{method:'GET',redirect:'manual',credentials:'omit',cache:'no-store'});
  if(r.status!==code||r.redirected||(r.url&&r.url!==url.href)||
    !type.test(r.headers.get('content-type')||'')||!/(?:^|,)\s*no-store(?:\s*,|$)/i.test(r.headers.get('cache-control')||''))
   throw Error('preview_route_not_verified:'+url.pathname);
  return bounded(r,256*1024);
 };
 const selectionPath='/register/?session='+offerId;
 if(readAnonymous!==null){
  // Anonymous control must use a genuinely independent signed-out transport.
  // Never follow a redirect or treat a deployed public 200 as private.
  for(const path of [selectionPath,modulePath]){
   const target=new URL(path,root).href;
   const r=await readAnonymous(target,{method:'GET',redirect:'manual',credentials:'omit',cache:'no-store'});
   if(!privateDenied.has(r.status)||r.redirected||(r.url&&r.url!==target))throw Error('anonymous_preview_not_denied');
   await r.body?.cancel();
  }
 }
 const html=(await get(selectionPath,/^text\/html\b/i,200)).toString('utf8');
 if(!html.includes(modulePath)) throw Error('missing_preview_module_route');
 const bytes=await get(modulePath,/^(?:text|application)\/javascript\b/i,200);
 if(createHash('sha256').update(bytes).digest('hex')!==expectedModuleSha256) throw Error('preview_build_mismatch');
 const state=(await get('/register/checkout/?payment=return&checkout=cs_test_PreflightNoReceipt',/^text\/html\b/i,404)).toString('utf8');
 if(!state.includes('<h1>Registration status unavailable</h1>')||state.includes('<h1>Registration confirmed</h1>'))
  throw Error('preview_receipt_route_mismatch');
 return {origin:root.origin,offerId,moduleSha256:expectedModuleSha256,receiptWithoutProof:'unavailable',privateBoundaryTested:readAnonymous!==null};
}
