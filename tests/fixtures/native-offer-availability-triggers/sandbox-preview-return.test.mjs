import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createHostedOfferReceiptReader} from './hosted-offer-receipt-reader.mjs';
import {createSandboxPreviewReturn} from './sandbox-preview-return.mjs';

test('Sandbox return reads only the bound test roster and never trusts the browser payment marker',async()=>{
 const siteOrigin='https://preview.example.test';
 const checkout='cs_test_Expected', token='3'.repeat(64),now=6700000000000;
 const secretHeader={cookie:'__Host-lw_preview_receipt='+token};
 let lookups=0, dbStatus='confirmed', rosterCommitted=false, paymentVerified=false;
 const receiptReader=createHostedOfferReceiptReader({siteOrigin,clock:()=>now,lookup:async key=>{
   lookups++;
   if(key!==createHash('sha256').update(token).digest('hex'))return null;
   return {mode:'test',checkout,expiresAt:now+10000,status:dbStatus,rosterCommitted,paymentVerified};
 }});
 const handle=createSandboxPreviewReturn({siteOrigin,receiptReader});
 const get=(q,headers={})=>handle(new Request(siteOrigin+'/register/checkout/'+q,{headers}));
 const prefix='?payment=return&checkout=';
 assert.match(await (await get('?payment=cancel')).text(),/Checkout closed/);
 assert.equal((await get(prefix+checkout)).status,404);
 assert.equal((await get(prefix+checkout+'&payment=return',secretHeader)).status,404);
 assert.equal((await get(prefix+'cs_live_NotTest',secretHeader)).status,404);
 assert.equal(lookups,0);
 assert.equal((await get(prefix+'cs_test_Other',secretHeader)).status,404);
 const checking=await get(prefix+checkout,secretHeader);
 assert.match(await checking.text(),/Checking your registration/);
 assert.equal(checking.headers.get('cache-control'),'no-store');
 rosterCommitted=true;
 const contradictory=await get(prefix+checkout,secretHeader);
 assert.match(await contradictory.text(),/Checking your registration/);
 paymentVerified=true;
 const confirm=await get(prefix+checkout,secretHeader);
 const html=await confirm.text();
 assert.match(html,/Registration confirmed/);
 assert.ok(!html.includes(token)&&!html.includes(checkout));
 dbStatus='payment_review';
 paymentVerified=false;
 assert.match(await (await get(prefix+checkout,secretHeader)).text(),/Checking your registration/);
 paymentVerified=true;
 const review=await (await get(prefix+checkout,secretHeader)).text();
 assert.match(review,/The payment was recorded, but your seats are not confirmed/);
 assert.match(review,/Do not start another payment/);
 assert.doesNotMatch(review,/Registration confirmed|cs_test_|<form|<button/);
 const wrong=await get(prefix+'cs_test_Wrong',secretHeader);
 assert.equal(wrong.status,404);
 assert.doesNotMatch(await wrong.text(),/The payment was recorded/);
});

test('Sandbox expiry stays pending unless the committed receipt explicitly says unpaid',async()=>{
 const siteOrigin='https://preview.example.test', checkout='cs_test_Expiry', token='6'.repeat(64);
 const base={mode:'test',checkout,expiresAt:100,status:'expired',rosterCommitted:false};
 let lookups=0,row=base;
 const handler=createSandboxPreviewReturn({siteOrigin,receiptReader:createHostedOfferReceiptReader({
  siteOrigin,clock:()=>50,lookup:async digest=>{
   assert.equal(digest,createHash('sha256').update(token).digest('hex'));
   lookups++;
   return row;
  }
 })});
 const page=async query=>(await handler(new Request(siteOrigin+'/register/checkout/'+query,{
  headers:{cookie:'__Host-lw_preview_receipt='+token}
 }))).text();
 assert.match(await page('?payment=cancel'),/Checkout closed/);
 assert.equal(lookups,0,'Cancel never reads or releases the hold');
 const status=()=>page('?payment=return&checkout='+checkout);
 for(const verified of [undefined,true,null]){
  row={...base,paymentVerified:verified};
  const html=await status();
  assert.match(html,/Checking your registration/);
  assert.doesNotMatch(html,/No payment was recorded|<button|<form|Registration confirmed/);
 }
 row={...base,paymentVerified:false};
 const expired=await status();
 assert.match(expired,/This hold expired/);
 assert.match(expired,/No payment was recorded for this hold/);
 assert.equal(await status(),expired,'Reload re-reads the same committed status');
 assert.doesNotMatch(expired,/cs_test_|<button|<form|Registration confirmed/);
});
