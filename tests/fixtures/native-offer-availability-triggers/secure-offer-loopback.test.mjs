import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {request} from 'node:https';
import {startSecureOfferLoopback} from './secure-offer-loopback.mjs';
import {createSecureOfferBrowserPreviewSite} from './offer-123-preview-site.mjs';
import {createHostedOfferStagingSite} from './hosted-offer-staging-site.mjs';

test('one loopback TLS endpoint keeps the verified return alive after checkout',async()=>{
 const temp=await mkdtemp(join(tmpdir(),'lw-tls-fixture-'));
 const hostname='secure-checkout.example.test';
 const key=join(temp,'key.pem'),cert=join(temp,'cert.pem');
 let listener;
 try{
  await promisify(execFile)('openssl',['req','-x509','-newkey','rsa:2048','-noenc','-days','1',
    '-subj','/CN='+hostname,'-addext','subjectAltName=DNS:'+hostname,'-keyout',key,'-out',cert]);
  const tls={key:await readFile(key),cert:await readFile(cert)};
  const offer='lw-offer-v2-'+'d'.repeat(64),checkoutId='cs_test_TlsFixture';
  const html=await readFile(process.env.LW_REGISTER_SOURCE??new URL('../../../docs/register/index.html',import.meta.url),'utf8');
  const previewModule=await readFile(new URL('offer-123-preview.mjs',import.meta.url),'utf8');
  let receiptHash,receiptProof,checkoutCalls=0;
  listener=await startSecureOfferLoopback({hostname,tls,makeHandler:origin=>{
   const stage=createHostedOfferStagingSite({origin,
    checkout:async()=>{checkoutCalls++;return Response.json({checkoutUrl:'https://checkout.stripe.com/c/pay/'+checkoutId});},
    persistProof:async p=>{receiptHash=p.digest;receiptProof={mode:'test',checkout:p.checkoutId,expiresAt:p.expiresAt,status:'verifying'};return true;},
    lookupProof:async h=>h===receiptHash?receiptProof:null});
   return createSecureOfferBrowserPreviewSite({origin,offerId:offer,registerSource:html,previewModule,
     readAsset:async()=>null,checkout:stage,readReturn:stage});
  }});
  const send=(path,{method='GET',headers={},body=null,ca=tls.cert,serverName=hostname}={})=>new Promise((resolve,reject)=>{
   const req=request({hostname:'127.0.0.1',servername:serverName,port:listener.port,path,method,ca,
     headers:{host:new URL(listener.origin).host,...headers}},res=>{
    const chunks=[];res.on('data',c=>chunks.push(c));res.on('end',()=>resolve({status:res.statusCode,headers:res.headers,body:Buffer.concat(chunks).toString()}));
   });
   req.on('error',reject);req.end(body);
  });
  assert.equal((await send('/register/?session='+offer)).status,200);
  assert.equal((await send('/register/?session='+offer,{headers:{host:'unrelated.example.test'}})).status,404);
  await assert.rejects(send('/register/?session='+offer,{ca:null}),/self.signed|verify/i);
  await assert.rejects(send('/register/?session='+offer,{serverName:'wrong.example.test'}),/hostname|altnames/i);
  const body=JSON.stringify({intentId:'00000000-0000-4000-8000-000000000099',offerId:offer,
   payerEmail:'one@example.test',students:[{email:'one@example.test'},{email:'two@example.test'}]});
  const started=await send('/api/offer-checkout/',{method:'POST',body,headers:{origin:listener.origin,
   'content-type':'application/json','content-length':String(Buffer.byteLength(body))}});
  assert.equal(started.status,200);
  const cookie=started.headers['set-cookie']?.[0]?.split(';')[0];
  assert.match(cookie??'',/^__Host-lw_preview_receipt=[0-9a-f]{64}$/);
  const route='/register/checkout/?payment=return&checkout='+checkoutId;
  assert.equal((await send(route)).status,404);
  assert.match((await send(route,{headers:{cookie}})).body,/Checking your registration/);
  receiptProof={...receiptProof,status:'confirmed',rosterCommitted:true,paymentVerified:true};
  assert.match((await send(route,{headers:{cookie}})).body,/Registration confirmed/);
  assert.equal(checkoutCalls,1);
 }finally{if(listener)await listener.close();await rm(temp,{recursive:true,force:true});}
});
