import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createHostedOfferReceiptReader} from './hosted-offer-receipt-reader.mjs';
import {createSandboxPreviewReturn} from './sandbox-preview-return.mjs';

test('Sandbox return reads only the bound test roster and never trusts the browser payment marker',async()=>{
 const siteOrigin='https://preview.example.test';
 const checkout='cs_test_Expected', token='3'.repeat(64),now=6700000000000;
 const secretHeader={cookie:'__Host-lw_preview_receipt='+token};
 let lookups=0, dbStatus='confirmed', rosterCommitted=false;
 const receiptReader=createHostedOfferReceiptReader({siteOrigin,clock:()=>now,lookup:async key=>{
   lookups++;
   if(key!==createHash('sha256').update(token).digest('hex'))return null;
   return {mode:'test',checkout,expiresAt:now+10000,status:dbStatus,rosterCommitted};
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
 const confirm=await get(prefix+checkout,secretHeader);
 const html=await confirm.text();
 assert.match(html,/Registration confirmed/);
 assert.ok(!html.includes(token)&&!html.includes(checkout));
 dbStatus='payment_review';
 assert.match(await (await get(prefix+checkout,secretHeader)).text(),/Do not start another payment/);
});
