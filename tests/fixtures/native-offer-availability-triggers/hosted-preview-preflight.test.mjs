import assert from 'node:assert/strict';
import test from 'node:test';
import {createHash} from 'node:crypto';
import {verifyHostedPreview} from './hosted-preview-preflight.mjs';

const origin='https://sandbox-preview.example.net',offerId='lw-offer-v2-'+'d'.repeat(64);
const source='export const proof = "fixture";',expectedModuleSha256=createHash('sha256').update(source).digest('hex');
const fixture=(change=null)=>{
 const calls=[];
 return {calls,read:async(url,options)=>{
  calls.push({url,options});const path=new URL(url).pathname;
  const r=path==='/register/'?['<script src="/register/offer-123-preview.mjs"></script>','text/html',200]:
   path==='/register/offer-123-preview.mjs'?[source,'text/javascript',200]:
   ['<h1>Registration status unavailable</h1>','text/html',404];
  const [body,type,status]=change?.(path,r)||r;
  return new Response(body,{status,headers:{'content-type':type,'cache-control':'no-store'}});
 }};
};
const pin={origin,offerId,expectedModuleSha256};
test('read-only preflight pins module bytes and denies anonymous receipt on this origin',async()=>{
 const f=fixture();
 assert.equal((await verifyHostedPreview({...pin,read:f.read})).receiptWithoutProof,'unavailable');
 assert.equal(f.calls.length,3);
 assert.ok(f.calls.every(x=>x.url.startsWith(origin+'/')&&x.options.method==='GET'&&x.options.redirect==='manual'&&x.options.credentials==='omit'&&!x.options.headers));
});
test('wrong scope and production hosts stop before any request',async()=>{
 const f=fixture();
 for (const host of ['https://www.910cpr.com','https://910cpr.com.','https://127.0.0.1','https://preview.invalid','http://sandbox-preview.example.net','https://sandbox-preview.example.net/path'])
  await assert.rejects(verifyHostedPreview({...pin,origin:host,read:f.read}),/isolated_preview_pin_required/);
 await assert.rejects(verifyHostedPreview({...pin,offerId:'untrusted',read:f.read}),/isolated_preview_pin_required/);
 assert.deepEqual(f.calls,[]);
});
test('generic page, redirect, altered module, and misleading anonymous return fail closed',async()=>{
 for(const [path,body,type,code,pattern] of [
 ['/register/','generic register','text/html',200,/missing_preview_module_route/],
 ['/register/','go sign in','text/html',302,/preview_route_not_verified/],
 ['/register/offer-123-preview.mjs','different build','text/javascript',200,/preview_build_mismatch/],
 ['/register/checkout/','<h1>Registration confirmed</h1>','text/html',404,/preview_receipt_route_mismatch/],
 ['/register/checkout/','generic checkout','text/html',200,/preview_route_not_verified/]]){
  const f=fixture((p,r)=>p===path?[body,type,code]:r);
  await assert.rejects(verifyHostedPreview({...pin,read:f.read}),pattern);
 }
});

test('private preflight separately checks anonymous denial and authorized build',async()=>{
 const authorized=fixture();const seen=[];
 const readAnonymous=async(url,opts)=>{seen.push({url,opts});return new Response('denied',{status:403});};
 const result=await verifyHostedPreview({...pin,read:authorized.read,readAnonymous});
 assert.equal(result.privateBoundaryTested,true);
 assert.equal(seen.length,2);assert.equal(authorized.calls.length,3);
 assert.ok(seen.every(x=>x.opts.credentials==='omit'&&x.opts.redirect==='manual'));
});
test('anonymous page or module exposure cannot pass private preflight',async()=>{
 const authorized=fixture();let n=0;
 const anonymous=async()=>new Response('Wrongly public',{status:++n===1?403:200});
 await assert.rejects(verifyHostedPreview({...pin,read:authorized.read,readAnonymous:anonymous}),/anonymous_preview_not_denied/);
 assert.deepEqual(authorized.calls,[]);
 await assert.rejects(verifyHostedPreview({...pin,read:authorized.read,readAnonymous:authorized.read}),/isolated_preview_pin_required/);
});
