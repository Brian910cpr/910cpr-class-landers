import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {previewQuote,startPreviewPayment,renderOfferPreview} from './offer-123-preview.mjs';
const fixture={offerId:'lw-offer-v2-'+'a'.repeat(64),course:'Heartsaver Test',location:'Shipyard fixture',
 startsAt:'2026-12-05T15:00:00Z',endsAt:'2026-12-05T17:00:00Z',amountCents:9500,currency:'usd',seatCount:2};
const entries=[{firstName:'Test',lastName:'One',email:'one@example.test',phone:'9105550100'},
 {firstName:'Test',lastName:'Two',email:'two@example.test',phone:'9105550101'}];
const intent='10000000-0000-4000-8000-000000000000';
const fixtureUrl='https://checkout.stripe.com/c/pay/cs_test_Example';
const getQuote=()=>previewQuote('?offer='+fixture.offerId,async (u,opts)=>{
 assert.equal(u,'/api/offer-checkout/?offer='+fixture.offerId);
 assert.equal(opts.cache,'no-store');return {ok:true,json:async()=>fixture};
});
test('existing register layout is reused without live backend, analytics or billing code values',{
 skip:!process.env.LW_REGISTER_SOURCE
},()=>{
 const source=readFileSync(process.env.LW_REGISTER_SOURCE,'utf8');
 const html=renderOfferPreview(source);
 for(const word of ['1. Your selected class','2. Students','3. Review','Add other students'])assert.ok(html.includes(word));
 assert.doesNotMatch(html,/wktwgcnwdvbebcobgyey|MaximBH|GTM-PQS8DCBH/);
 assert.match(html,/<div hidden><label>Promo or billing code \(optional\)<input data-billing-code maxlength="80" disabled/);
 assert.match(html,/No add-ons or billing codes are offered in this test preview/);
 assert.match(html,/data-same-for-all disabled/);
 assert.doesNotMatch(html,/Students, add-ons|choose their options|BLS Provider Manual eBook|AHA Heartsaver First Aid online|productOptions\(index,session\)/);
 assert.match(html,/students.children.length>=session.seatCount/);
 assert.throws(()=>renderOfferPreview(source.replace('const API=','let API=')),/registration_template_changed/);
});
test('valid offer previews and submits two students with only the displayed base price reference',async()=>{
 const q=await getQuote();
 assert.equal(q.price,95);assert.equal(q.seatCount,2);
 const checkout=await startPreviewPayment(q,intent,entries,async (u,o)=>{
  assert.equal(u,'/api/offer-checkout/');
  assert.equal(o.method,'POST');
  const actual=JSON.parse(o.body);
  assert.deepEqual(actual,{offerId:fixture.offerId,intentId:intent,seenUnitCents:9500,
   payerEmail:entries[0].email,payerPhone:entries[0].phone,students:entries});
  return {ok:true,json:async()=>({checkoutUrl:fixtureUrl})};
 });
 assert.equal(checkout,fixtureUrl);
});
test('unsupported options and too many students cannot reach checkout',async()=>{
 const q=await getQuote();
 for (const bad of [entries.concat(entries[0]),entries.map(e=>({...e,billingCode:'code'})),
   entries.map(e=>({...e,addons:[{key:'manual'}]}))]){
  let sent=0;
  await assert.rejects(startPreviewPayment(q,intent,bad,()=>{sent++;throw Error('unexpected');}),/insufficient_seats|preview_options_not_enabled/);
  assert.equal(sent,0);
 }
});
test('cannot load arbitrary links or redirect to live checkout',async()=>{
 for (const link of ['?session=12','?offer='+fixture.offerId+'&offer='+fixture.offerId]){
  await assert.rejects(previewQuote(link,()=>assert.fail()),/Choose a test offer/);
 }
 const q=await getQuote();
 for (const checkoutUrl of ['https://checkout.stripe.com/c/pay/cs_live_Example','https://example.test/c/pay/cs_test_Example']){
  await assert.rejects(startPreviewPayment(q,intent,entries,async()=>({ok:true,json:async()=>({checkoutUrl})})),/registration_failed/);
 }
});

test('calendar session links resolve only one stable offer identity',async()=>{
 const {previewOfferId}=await import('./offer-123-preview.mjs');
 const id='lw-offer-v2-'+'2'.repeat(64);
 assert.equal(previewOfferId('?session='+id),id);
 assert.equal(previewOfferId('?offer='+id),id);
 for(const qs of ['?session='+id+'&offer='+id,'?session='+id+'&session='+id,
                 '?session=14801194','?session='+id+'&fee=1','?session=']){
  let calls=0;
  await assert.rejects(previewQuote(qs,()=>{calls++}),/Choose a test offer/);
  assert.equal(calls,0);
 }
});

test('staging browser submits only the selected reviewed promo, never falling back to full price',async()=>{
 const q=await getQuote();
 const promo={code:'  Sample-Promo  ',studentIndexes:[1],reviewedTotalCents:17813};
 let calls=0;
 const payment=await startPreviewPayment(q,intent,entries,async (url,options)=>{
   calls++;
   const body=JSON.parse(options.body);
   assert.deepEqual(body.promo,{...promo,code:'Sample-Promo'});
   assert.equal(body.seenUnitCents,9500);
   assert.deepEqual(body.students,entries);
   return {ok:true,json:async()=>({checkoutUrl:fixtureUrl})};
 },promo);
 assert.equal(payment,fixtureUrl);
 assert.equal(calls,1);
 for(const invalid of [{studentIndexes:[1,1]},{studentIndexes:[2]},{reviewedTotalCents:19000}]){
   await assert.rejects(startPreviewPayment(q,intent,entries,()=>assert.fail(),{...promo,...invalid}),/promo_review_invalid/);
 }
 for(const code of ['promo_not_available','offer_price_changed','offer_unavailable']){
   let attempts=0;
   await assert.rejects(startPreviewPayment(q,intent,entries,async ()=>{
     attempts++;
     return {ok:false,status:409,json:async()=>({code})};
   },promo),new RegExp(code));
   assert.equal(attempts,1);
 }
});
