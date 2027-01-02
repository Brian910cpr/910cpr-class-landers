import assert from 'node:assert/strict';
import test from 'node:test';
import {createOfferCheckoutTransport} from './offer-checkout-transport.mjs';
import {previewQuote,startPreviewPayment} from './offer-123-preview.mjs';
const siteOrigin='https://pilot.example.com';
const base=siteOrigin+'/api/offer-checkout/';
const offerId='lw-offer-v2-'+'5'.repeat(64);
const intentId='a1ebc1fa-ad89-4158-9494-111889600001';
const customer={intentId,offerId,seenUnitCents:9500,payerEmail:'customer@example.com',
 students:[{firstName:'Test',lastName:'Student',email:'test@example.com',phone:'9105550102'}]};
const request=(body=customer,h={})=>new Request(base,{method:'POST',headers:{origin:siteOrigin,'content-type':'application/json',...h},body:JSON.stringify(body)});
function setup(flags={}){
 const selected=flags.offerId||offerId, amount=flags.amountCents||9500, typedIntent=flags.intentId||intentId;
 const trace=[];
 let hold, intake;
 const q={offerId:selected,course:'AHA Heartsaver First Aid CPR AED',location:'Shipyard Room B',startsAt:'2030-01-01T15:00:00Z',
  endsAt:'2030-01-01T17:00:00Z',amountCents:amount,seatCount:4,internalResource:'not for browser',
  courseId:flags.courseId,publishVersion:'synthetic-published-version'};
 const id='cs_test_pilot';
 const session={id,mode:'payment',status:'open',payment_status:'unpaid',livemode:false,currency:'usd',amount_total:9500,
   client_reference_id:typedIntent,metadata:{landerware_offer_order_id:typedIntent,landerware_order_id:typedIntent},
   url:'https://checkout.stripe.com/c/pay/cs_test_pilot'};
 let confirmed=false;
 const adapters={siteOrigin,lookupPublishedOffer:async()=>{trace.push('quote');return flags.noQuote?null:q;},
   ...(flags.readBlsCatalogPreview&&{readBlsCatalogPreview:flags.readBlsCatalogPreview}),
   admitRequest:async()=>{trace.push('admit');return !flags.throttled;},
   claimIntake:async body=>{trace.push('calendar claim');if(flags.claimError)throw Error(flags.claimError);
     if(body.offerId!==selected)throw Error('calendar_offer_unavailable');
     if(body.seenUnitCents!==amount)throw Error('calendar_offer_price_changed');
     intake=structuredClone(body);
     hold={id:typedIntent,state:'held',currency:'usd',final_cents:q.amountCents*body.students.length};
     session.amount_total=hold.final_cents;return typedIntent;},
   ...(flags.promo&&{claimPromoIntake:async body=>{
     trace.push('promo hold');
     if(body.promo.code!=='SamplePromo')throw Error('promo_not_available');
     if(body.promo.reviewedTotalCents!==18063)throw Error('calendar_offer_price_changed');
     hold={id:typedIntent,state:'held',currency:'usd',final_cents:flags.wrongHold?19000:18063};
     session.amount_total=hold.final_cents;
     return {orderId:typedIntent,finalCents:18063};
   }}),
   beginCreation:async ()=>{trace.push('creation intent');if(flags.roomPaused)throw Error('held_room_unavailable');return hold;},
   bindCheckout:async (_,s)=>{trace.push('bound');hold.checkout_id=s;return !flags.bindRefused;},
   stripe:{mode:'test',create:async(p,key)=>{trace.push('stripe create');
       assert.equal(p.get('line_items[0][price_data][unit_amount]'),String(hold.final_cents));assert.equal(key,'calendar-offer:'+typedIntent);
       assert.ok(![...p.values()].includes(customer.payerEmail));
       assert.ok(![...p.values()].includes('SamplePromo'));
       assert.deepEqual([...p.entries()].filter(([k])=>k.startsWith('payment_method_types')), [['payment_method_types[0]','card']]);
       return {...session, ...(flags.stripeLive?{id:'cs_live_wrong',livemode:true}:{})};},
     retrieve:async()=>{trace.push('stripe retrieve');return {...session,status:'complete',payment_status:'paid',payment_intent:'pi_exactPilot'};}},
   verifyWebhook:async input=>{trace.push('verify webhook');if(input.headers.get('stripe-signature')!=='fixture-signature')throw Error('signature');
     return {type:'checkout.session.completed',livemode:false,data:{object:{...session,object:'checkout.session',payment_status:'paid'}}};},
   loadHeldOrder:async()=>hold,
   applyPaid:async x=>{assert.equal(x.checkoutId,id);assert.equal(x.amountCents,hold.final_cents);
     if(!confirmed){trace.push('paid canonical roster');confirmed=true;}return {status:'paid',classSessionId:'cce15e24-9f0a-4b00-9600-000000000002'};}
 };
 return {...createOfferCheckoutTransport(adapters),trace,adapters,getIntake:()=>intake};
}
test('opening a published offer is read-only and returns no internal fields',async()=>{
 const {handle,trace}=setup();const r=await handle(new Request(base+'?offer='+offerId));
 assert.equal(r.status,200);assert.equal(r.headers.get('cache-control'),'no-store');
 const q=await r.json();assert.equal(q.amountCents,9500);assert.ok(!('internalResource' in q));assert.deepEqual(trace,['quote']);
});
test('calendar holds before Stripe, and verified test webhook seats once despite replay',async()=>{
 const {handle,callback,trace}=setup();const r=await handle(request());
 assert.equal(r.status,200);assert.equal((await r.json()).checkoutUrl,'https://checkout.stripe.com/c/pay/cs_test_pilot');
 assert.deepEqual(trace,['admit','calendar claim','creation intent','stripe create','bound']);
 const event=()=>new Request(siteOrigin+'/api/offer-paid/',{method:'POST',headers:{'stripe-signature':'fixture-signature'},body:'fixture'});
 assert.equal((await callback(event())).status,200);assert.equal((await callback(event())).status,200);
 assert.equal(trace.filter(x=>x==='paid canonical roster').length,1);
 const bad=await callback(new Request(siteOrigin+'/api/offer-paid/',{method:'POST',body:'fake'}));
 assert.equal(bad.status,400);
});
test('unknown offer, cross-origin submission, and extra browser fee cannot begin payment',async()=>{
 const blank=setup({noQuote:true});
 assert.equal((await blank.handle(new Request(base+'?offer='+offerId))).status,409);
 assert.deepEqual(blank.trace,['quote']);
 const closed=setup();
 assert.equal((await closed.handle(request(customer,{origin:'https://different.example.com'}))).status,400);
 assert.equal((await closed.handle(request({...customer,amountCents:1}))).status,400);
 assert.equal((await closed.handle(request({...customer,payerEmail:'x'.repeat(12001)}))).status,413);
 assert.equal((await closed.handle(request({...customer,offerId:{toString:42}}))).status,400);
 assert.deepEqual(closed.trace,[]);
});
test('calendar conflict or throttling makes zero provider calls',async()=>{
 const stopped=setup({claimError:'calendar_offer_conflict'});
 assert.equal((await stopped.handle(request())).status,409);
 assert.deepEqual(stopped.trace,['admit','calendar claim']);
 const busy=setup({throttled:true});assert.equal((await busy.handle(request())).status,429);assert.deepEqual(busy.trace,['admit']);
});
test('staging cannot attach or redirect to a live Stripe session',async()=>{
 const guarded=setup({stripeLive:true});assert.equal((await guarded.handle(request())).status,503);
 assert.ok(!guarded.trace.includes('bound'));
 assert.throws(()=>createOfferCheckoutTransport({...guarded.adapters,stripe:{mode:'live'}}),/staging_stripe_only/);
});


test('shared 1-2-3 client and test transport preserve two students and charge the held total',async()=>{
 const {handle,callback,trace,getIntake}=setup();
 const fetchPreview=(path,options={})=>handle(new Request(new URL(path,siteOrigin),{
   ...options,headers:{...options.headers,...(options.method==='POST'?{origin:siteOrigin}:{})}
 }));
 const quote=await previewQuote('?offer='+offerId,fetchPreview);
 assert.equal(quote.price,95);
 assert.deepEqual(trace,['quote']);
 const students=[customer.students[0],{firstName:'Second',lastName:'Student',
   email:'second@example.test',phone:'9105550103'}];
 const checkoutUrl=await startPreviewPayment(quote,intentId,students,fetchPreview);
 assert.equal(checkoutUrl,'https://checkout.stripe.com/c/pay/cs_test_pilot');
 assert.deepEqual(getIntake().students,students);
 assert.equal(getIntake().payerEmail,students[0].email);
 assert.deepEqual(trace,['quote','admit','calendar claim','creation intent','stripe create','bound']);
 const event=()=>new Request(siteOrigin+'/api/offer-paid/',{method:'POST',
   headers:{'stripe-signature':'fixture-signature'},body:'fixture'});
 assert.equal((await callback(event())).status,200);
 assert.equal((await callback(event())).status,200);
 assert.equal(trace.filter(x=>x==='paid canonical roster').length,1);
});

test('shared 1-2-3 rejects unsolved options and a stale offer never creates payment',async()=>{
 const {handle,trace}=setup({claimError:'calendar_offer_unavailable'});
 const fetchPreview=(path,options={})=>handle(new Request(new URL(path,siteOrigin),{
   ...options,headers:{...options.headers,...(options.method==='POST'?{origin:siteOrigin}:{})}
 }));
 const quote=await previewQuote('?offer='+offerId,fetchPreview);
 const student=customer.students[0];
 for(const unsupported of [{billingCode:'fixture-company'}, {addons:['fixture-manual']}]){
  await assert.rejects(startPreviewPayment(quote,intentId,[{...student,...unsupported}],fetchPreview),
    /preview_options_not_enabled/);
 }
 assert.deepEqual(trace,['quote']);
 await assert.rejects(startPreviewPayment(quote,intentId,[student],fetchPreview),/offer_unavailable/);
 assert.deepEqual(trace,['quote','admit','calendar claim']);
});

test('two sessions of the same course carry independent prices through the shared checkout', async()=>{
 const anotherId='lw-offer-v2-'+'6'.repeat(64);
 const otherIntent='a1ebc1fa-ad89-4158-9494-111889600002';
 const first=setup();
 const second=setup({offerId:anotherId,amountCents:11000,intentId:otherIntent});
 const oneCheckout=(path,options={})=>{
   const url=new URL(path,siteOrigin), body=options.body&&JSON.parse(options.body);
   const target=(url.searchParams.get('offer')||body?.offerId)===anotherId?second:first;
   return target.handle(new Request(url,{...options,headers:{...options.headers,...(body?{origin:siteOrigin}:{})}}));
 };
 const a=await previewQuote('?session='+offerId,oneCheckout);
 const b=await previewQuote('?session='+anotherId,oneCheckout);
 assert.equal(a.course,b.course);
 assert.deepEqual([a.amountCents,b.amountCents],[9500,11000]);
 await assert.rejects(startPreviewPayment({...b,amountCents:a.amountCents},otherIntent,customer.students,oneCheckout),/offer_price_changed/);
 assert.equal(second.trace.filter(x=>x==='stripe create').length,0);
 await startPreviewPayment(a,intentId,customer.students,oneCheckout);
 await startPreviewPayment(b,otherIntent,customer.students,oneCheckout);
 assert.equal(first.getIntake().seenUnitCents,9500);
 assert.equal(second.getIntake().seenUnitCents,11000);
 assert.equal(first.trace.filter(x=>x==='stripe create').length,1);
 assert.equal(second.trace.filter(x=>x==='stripe create').length,1);
});

const promoOrder={...customer,students:[customer.students[0],{firstName:'Second',lastName:'Student',email:'second@example.test'}],
 promo:{code:'SamplePromo',studentIndexes:[0],reviewedTotalCents:18063}};
test('scoped promo checkout uses only the committed and reviewed server total',async()=>{
 const {handle,trace}=setup({promo:true});
 assert.equal((await handle(request(promoOrder))).status,200);
 assert.deepEqual(trace,['admit','promo hold','creation intent','stripe create','bound']);
});
test('stale, invalid or changed promo cannot silently charge the regular amount',async()=>{
 for(const [flags,promo,status,trace] of [
   [{},{},400,[]],[{promo:true},{studentIndexes:[0,0]},400,[]],
   [{promo:true},{reviewedTotalCents:19000},409,['admit','promo hold']],
   [{promo:true},{code:'Unavailable'},409,['admit','promo hold']],
   [{promo:true,wrongHold:true},{},409,['admit','promo hold','creation intent']]
 ]){
   const stage=setup(flags);
   assert.equal((await stage.handle(request({...promoOrder,promo:{...promoOrder.promo,...promo}}))).status,status);
   assert.deepEqual(stage.trace,trace);
 }
 const mixed=setup({promo:true});
 const existing=promoOrder.students;
 const body={...promoOrder,students:[{...existing[0],billingCode:'corporate'},existing[1]]};
 assert.equal((await mixed.handle(request(body))).status,400);
 assert.deepEqual(mixed.trace,[]);
});

test('staging GET can preview mapped BLS options without holding, paying or exposing product state',async()=>{
 const {handle,trace}=setup({courseId:'209806',amountCents:7500,readBlsCatalogPreview:async q=>{
   assert.equal(q.publishVersion,'synthetic-published-version');
   assert.equal(q.offerId,offerId);
   return {...q,entries:[{key:'manual_option',display_name:'eManual',unit_amount:2000,active:true}],
     state:new Map([['manual_option',{available:true,product_id:'private_example',fulfillment_mode:'digital_code',inventory_required:true}]])};
 }});
 const r=await handle(new Request(base+'?offer='+offerId));
 assert.equal(r.status,200);const q=await r.json();
 assert.equal(q.amountCents,7500);
 assert.equal(q.addOnPreview.purchasable,false);
 assert.deepEqual(q.addOnPreview.options,[{key:'manual_option',label:'eManual',amountCents:2000}]);
 assert.doesNotMatch(JSON.stringify(q),/private_example/);
 assert.equal((await handle(request({...customer,addOnKeysBySeat:[['manual_option']]}))).status,400);
 assert.deepEqual(trace,['quote']);
});
test('failed add-on read preserves the base quote and Heartsaver does not call the BLS reader',async()=>{
 let calls=0;
 const readBlsCatalogPreview=async()=>{calls++;throw Error('private catalog issue');};
 for(const courseId of ['209806','209809']){
  const {handle,trace}=setup({courseId,readBlsCatalogPreview});
  const r=await handle(new Request(base+'?offer='+offerId));assert.equal(r.status,200);
  const q=await r.json();
  if(courseId==='209806')assert.deepEqual(q.addOnPreview,{status:'temporarily_unavailable',options:[],purchasable:false});
  else assert.equal('addOnPreview' in q,false);
  assert.deepEqual(trace,['quote']);
 }
 assert.equal(calls,1);
});

test('room pause before provider start is unavailable; pause during create cannot return a checkout link',async()=>{
 const before=setup({roomPaused:true});
 const unavailable=await before.handle(request());
 assert.equal(unavailable.status,409);
 assert.deepEqual(before.trace,['admit','calendar claim','creation intent']);
 assert.deepEqual(await unavailable.json(),await (await setup({noQuote:true}).handle(new Request(base+'?offer='+offerId))).json());
 const during=setup({bindRefused:true});
 const response=await during.handle(request());
 assert.equal(response.status,503);
 assert.deepEqual(during.trace,['admit','calendar claim','creation intent','stripe create','bound']);
 assert.equal(response.headers.get('cache-control'),'no-store');
 assert.doesNotMatch(await response.text(),/checkoutUrl|checkout\.stripe\.com|cs_test_/);
});

test('checkout quote includes only the scoped Heartsaver public course identity',async()=>{
 for(const [courseId,expected] of [['209809','209809'],['209806',undefined],[undefined,undefined]]){
  const {handle,trace}=setup({courseId});
  const reply=await handle(new Request(base+'?offer='+offerId));
  assert.equal(reply.status,200);
  const body=await reply.json();
  assert.equal(body.courseId,expected);
  assert.ok(!('internalResource' in body));
  assert.deepEqual(trace,['quote']);
 }
});
