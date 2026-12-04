import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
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
 assert.equal(await reviewed(17813),17813);
 await assert.rejects(reviewed(19000),/calendar_offer_price_changed/);
 assert.equal(await reviewed(17813),17813);
 await assert.rejects(claim(id,[0]),/promo_intent_conflict/);
 await assert.rejects(claim(other,[1]),/calendar_refresh_required|calendar_offer_full/);
 const {rows:[n]}=await db.query("select (select count(*)::int from lw_offer_events.offer_hold) holds,(select count(*)::int from lw_offer_events.sandbox_promo_redemption) uses,(select discounted_indexes from lw_offer_events.sandbox_promo_priced_seats) seats");
 assert.deepEqual(n,{holds:1,uses:1,seats:[1]});
 }finally{await db.close();}
});
