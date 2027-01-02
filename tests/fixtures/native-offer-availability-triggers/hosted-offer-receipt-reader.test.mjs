import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createHash} from 'node:crypto';
import {createHostedOfferReceiptReader} from './hosted-offer-receipt-reader.mjs';
const siteOrigin='https://preview.example.test';
const endpoint=siteOrigin+'/api/offer-receipt/';
const token='b'.repeat(64);
const checkout='cs_test_abc';
const auth={'authorization':'Bearer '+token,'x-offer-checkout-id':checkout};
const row={mode:'test',checkout,expiresAt:100,status:'confirmed',rosterCommitted:true,paymentVerified:true,student:'never goes to the client'};
test('lookup receives only token digest; response has no private data and is never cached',async()=>{
 const handler=createHostedOfferReceiptReader({siteOrigin, clock:()=>50,lookup:async digest=>{
  assert.equal(digest,createHash('sha256').update(token).digest('hex'));return row;
 }});
 const result=await handler(new Request(endpoint,{headers:auth}));
 assert.equal(result.status,200);assert.equal(result.headers.get('cache-control'),'no-store');
 assert.deepEqual(await result.json(),{status:'confirmed'});
});
test('cross-origin, write, URL-token, and live checkout requests never reach private lookup',async()=>{
 const handler=createHostedOfferReceiptReader({siteOrigin,lookup:()=>assert.fail('private lookup not allowed')});
 for (const [u,init,status] of [
  [endpoint,{method:'POST',headers:auth},405],
  [endpoint,{headers:{...auth,origin:'https://other.example.test'}},403],
  [endpoint+'?receipt='+token,{headers:auth},404],
  [endpoint,{headers:{...auth,'x-offer-checkout-id':'cs_live_abc'}},404]
 ])assert.equal((await handler(new Request(u,init))).status,status);
});
test('missing or expired receipt uses the same answer',async()=>{
 for(const receipt of [null,{...row,expiresAt:50}]){
  const handler=createHostedOfferReceiptReader({siteOrigin,clock:()=>50,lookup:async()=>receipt});
  const result=await handler(new Request(endpoint,{headers:auth}));
  assert.equal(result.status,404);assert.deepEqual(await result.json(),{status:'unavailable'});
 }
});
