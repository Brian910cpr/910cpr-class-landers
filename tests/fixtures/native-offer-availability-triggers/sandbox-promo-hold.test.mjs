import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createOfferCheckoutTransport} from './offer-checkout-transport.mjs';
import {createHmac} from 'node:crypto';
import {makeSandboxPromoResolver} from './sandbox-promo-resolver.mjs';
import {PGlite} from '@electric-sql/pglite';
const offer='lw-offer-v2-'+'a'.repeat(64),id='ee88f143-7a29-4ceb-aa8d-3ba8db50fef9',other='0b64346c-4335-4cd9-bb47-839fe07d4c4c';
test('real fixture hold and selected promo seats commit atomically with exact replay',async()=>{
 const db=new PGlite();
 try{
 await db.exec(`create role anon;create role authenticated;create role service_role;create schema lw_offer_events;
 create table lw_offer_events.publication(singleton bool primary key, source_revision bigint,canonical_revision bigint,published_revision bigint,valid_until timestamptz);
 insert into lw_offer_events.publication values(true,1,1,1,now()+interval '1 day');`);
 for(const f of ['calendar-hold-first.sql','sandbox-promo-redemption.sql','sandbox-promo-hold.sql'])
  await db.exec(await readFile(new URL(f,import.meta.url),'utf8'));
 await db.query(`insert into lw_offer_events.bookable_offer values($1,1,$2,$2,$2,$2,'fixture',null,
 now()+interval '1 day',now()+interval '26 hours',now()+interval '1 day',now()+interval '26 hours',now()+interval '10 hours',2,9500,'usd')`,[offer,id]);
 await db.query("insert into lw_offer_events.sandbox_promo_grant values('g','r',$1,true,now()-interval '1 day',now()+interval '1 day',1)",[id]);
 await db.exec("insert into lw_offer_events.sandbox_promo_price_rule values('g','r','basis-points',1250)");
 const reviewed=async (cents)=>(await db.query("select q.final_cents from lw_offer_events.claim_sandbox_retail_promo_hold_reviewed($1,$2,2,9500,'g','r',array[1],$3) q",[id,offer,cents])).rows[0].final_cents;
 const claim=async (order,ix,price=9500)=>(await db.query("select q.final_cents from lw_offer_events.claim_sandbox_retail_promo_hold($1,$2,2,$3,'g','r',$4::integer[]) q",[order,offer,price,ix])).rows[0].final_cents;
 await assert.rejects(claim(id,[0,1]),/promo_not_eligible/);
 assert.equal((await db.query('select count(*)::int n from lw_offer_events.offer_hold')).rows[0].n,0);
 await assert.rejects(claim(id,[1],9400),/calendar_offer_price_changed/);
 await assert.rejects(reviewed(19000),/calendar_offer_price_changed/);
 const {rows:[failed]}=await db.query('select (select count(*)::int from lw_offer_events.offer_hold) holds,(select count(*)::int from lw_offer_events.sandbox_promo_redemption) uses');
 assert.deepEqual(failed,{holds:0,uses:0});
 // Run the staging HTTP path against the same transactional calendar DB.
 const siteOrigin='https://staging.example.test';
 let stripeCalls=0;
 const key=Buffer.alloc(32,37), nowMs=Date.now();
 const expectedFingerprint=createHmac('sha256',key).update('landerware:retail-promo:v1\0').update('EXAMPLEPROMO').digest('hex');
 const resolvePromo=makeSandboxPromoResolver({secret:key,now:()=>nowMs,lookup:async fingerprint=>{
   assert.match(fingerprint,/^[0-9a-f]{64}$/);
   return fingerprint===expectedFingerprint?{kind:'retail-promo',active:true,id:'g',revision:'r',profile:'hs-total',
    currency:'usd',startsMs:nowMs-1000,endsMs:nowMs+60000,studentIndexes:[1]}:null;
 }});
 const never=async()=>{throw Error('unexpected_adapter');};
 const {handle}=createOfferCheckoutTransport({siteOrigin,
   lookupPublishedOffer:never,admitRequest:async()=>true,claimIntake:never,
   claimPromoIntake:async body=>{
     if(body.offerId!==offer)throw Error('calendar_offer_unavailable');
     let grant;
     try{grant=await resolvePromo(body.promo.code,{profile:'hs-total',currency:'usd'});}
     catch(e){if(e.message==='promo_not_eligible')throw Error('promo_not_available');throw e;}
     if(body.promo.studentIndexes.some(index=>!grant.studentIndexes.includes(index)))throw Error('promo_not_available');
     const {rows:[hold]}=await db.query(`select id,final_cents from
       lw_offer_events.claim_sandbox_retail_promo_hold_reviewed($1,$2,$3,$4,$5,$6,$7::integer[],$8)`,
       [body.intentId,body.offerId,body.students.length,body.seenUnitCents,grant.id,grant.revision,body.promo.studentIndexes,body.promo.reviewedTotalCents]);
     return {orderId:hold.id,finalCents:hold.final_cents};
   },
   beginCreation:async id=>(await db.query('select * from lw_offer_events.offer_hold where id=$1',[id])).rows[0],
   bindCheckout:async (id,session)=>(await db.query(`update lw_offer_events.offer_hold set checkout_id=$2
      where id=$1 and (checkout_id is null or checkout_id=$2) returning id`,[id,session])).rows[0]?.id===id,
   stripe:{mode:'test',retrieve:never,create:async (params,key)=>{
     stripeCalls++;
     assert.equal(key,'calendar-offer:'+id);
     assert.equal(params.get('line_items[0][price_data][unit_amount]'),'17813');
     assert.ok(![...params.values()].includes('ExamplePromo'));
     return {id:'cs_test_RealSql',livemode:false,mode:'payment',currency:'usd',amount_total:17813,
      payment_status:'unpaid',status:'open',client_reference_id:id,
      metadata:{landerware_offer_order_id:id,landerware_order_id:id},url:'https://checkout.stripe.com/c/pay/cs_test_RealSql'};
   }},loadHeldOrder:never,applyPaid:never,verifyWebhook:never});
 const request=(reviewedTotalCents,code='ExamplePromo',studentIndexes=[1])=>new Request(siteOrigin+'/api/offer-checkout/',{
   method:'POST',headers:{origin:siteOrigin,'content-type':'application/json'},
   body:JSON.stringify({offerId:offer,intentId:id,seenUnitCents:9500,payerEmail:'fixture@example.test',
    students:[{firstName:'Test',lastName:'One',email:'one@example.test'},{firstName:'Test',lastName:'Two',email:'two@example.test'}],
    promo:{code,studentIndexes,reviewedTotalCents}})
 });
 for(const attempted of [request(17813,'InvalidPromo'),request(17813,'ExamplePromo',[0])]){
   const denied=await handle(attempted);
   assert.equal(denied.status,409);assert.equal((await denied.json()).code,'promo_not_available');
 }
 const stale=await handle(request(19000));
 assert.equal(stale.status,409);
 assert.equal((await stale.json()).code,'offer_price_changed');
 assert.equal(stripeCalls,0);
 assert.deepEqual((await db.query('select (select count(*)::int from lw_offer_events.offer_hold) holds,(select count(*)::int from lw_offer_events.sandbox_promo_redemption) uses')).rows[0],{holds:0,uses:0});
 const accepted=await handle(request(17813));
 assert.equal(accepted.status,200);
 assert.equal((await accepted.json()).checkoutUrl,'https://checkout.stripe.com/c/pay/cs_test_RealSql');
 assert.equal(stripeCalls,1);
 assert.equal((await db.query('select checkout_id from lw_offer_events.offer_hold where id=$1',[id])).rows[0].checkout_id,'cs_test_RealSql');
 assert.equal(await reviewed(17813),17813);
 await assert.rejects(reviewed(19000),/calendar_offer_price_changed/);
 assert.equal(await reviewed(17813),17813);
 await assert.rejects(claim(id,[0]),/promo_intent_conflict/);
 await assert.rejects(claim(other,[1]),/calendar_refresh_required|calendar_offer_full/);
 const {rows:[n]}=await db.query("select (select count(*)::int from lw_offer_events.offer_hold) holds,(select count(*)::int from lw_offer_events.sandbox_promo_redemption) uses,(select discounted_indexes from lw_offer_events.sandbox_promo_priced_seats) seats");
 assert.deepEqual(n,{holds:1,uses:1,seats:[1]});
 }finally{await db.close();}
});
