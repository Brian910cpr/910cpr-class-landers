import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
const offer='lw-offer-v2-'+'a'.repeat(64),id='ee88f143-7a29-4ceb-aa8d-3ba8db50fef9',other='0b64346c-4335-4cd9-bb47-839fe07d4c4c';
test('an add-on snapshot and exact priced hold commit together or leave no hold',async()=>{
 const db=new PGlite();
 try{
 await db.exec(`create role anon;create role authenticated;create role service_role;create schema lw_offer_events;
 create table lw_offer_events.publication(singleton bool primary key, source_revision bigint,canonical_revision bigint,published_revision bigint,valid_until timestamptz);
 insert into lw_offer_events.publication values(true,1,1,1,now()+interval '1 day');`);
 for(const f of ['calendar-hold-first.sql','sandbox-manual-option-snapshot.sql','sandbox-manual-option-hold.sql'])
  await db.exec(await readFile(new URL(f,import.meta.url),'utf8'));
 await db.exec('alter table lw_offer_events.offer_hold add column checkout_create_started_at timestamptz');
 await db.query(`insert into lw_offer_events.bookable_offer values($1,1,$2,$2,$2,$2,'fixture',null,
 now()+interval '1 day',now()+interval '26 hours',now()+interval '1 day',now()+interval '26 hours',now()+interval '10 hours',2,9500,'usd')`,[offer,id]);
 const p={total:20800,profileSnapshot:{offerId:offer,inputs:[{},{}]},students:[
  {unit_amount:11300,selected_options:{clientIndex:0},selected_addons:[{key:'fixture-book',inventory_required:false}]},
  {unit_amount:9500,selected_options:{clientIndex:1},selected_addons:[]}]};
 const claim=async (order,value,price=9500)=>(await db.query('select q.final_cents from lw_offer_events.claim_sandbox_manual_option_hold($1,$2,2,$3,$4) q',[order,offer,price,value])).rows[0].final_cents;
 const invalid=structuredClone(p);invalid.students[0].selected_addons[0].inventory_required=true;
 await assert.rejects(claim(id,invalid),/sandbox_option_inventory_unsupported/);
 assert.equal((await db.query('select count(*)::int n from lw_offer_events.offer_hold')).rows[0].n,0);
 await assert.rejects(claim(id,p,9400),/calendar_offer_price_changed/);
 assert.equal(await claim(id,p),20800);
 assert.equal(await claim(id,p),20800);
 const edited=structuredClone(p);edited.students[0].selected_addons[0].key='other';
 await assert.rejects(claim(id,edited),/sandbox_option_snapshot_conflict/);
 await assert.rejects(claim(other,p),/calendar_refresh_required|calendar_offer_full/);
 const {rows:[n]}=await db.query('select (select count(*)::int from lw_offer_events.offer_hold) holds,(select count(*)::int from lw_offer_events.sandbox_manual_option_snapshot) projections');
 assert.deepEqual(n,{holds:1,projections:1});
 }finally{await db.close();}
});
