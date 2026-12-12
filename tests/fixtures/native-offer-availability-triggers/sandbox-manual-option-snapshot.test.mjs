import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';
const id='ee88f143-7a29-4ceb-aa8d-3ba8db50fef9',other='0b64346c-4335-4cd9-bb47-839fe07d4c4c';
test('draft option snapshot is private, exact, immutable and bound to the priced hold',async()=>{
 const db=new PGlite();
 try{
 await db.exec(`create role anon;create role authenticated;create role service_role;
 create schema lw_offer_events;create table lw_offer_events.publication(singleton bool primary key);
 insert into lw_offer_events.publication values(true);
 create table lw_offer_events.offer_hold(id uuid primary key,offer_id text,quantity int,final_cents int,state text,
 expires_at timestamptz,checkout_create_started_at timestamptz,checkout_id text,payment_intent_id text);`);
 await db.exec(await readFile(new URL('sandbox-manual-option-snapshot.sql',import.meta.url),'utf8'));
 await db.query(`insert into lw_offer_events.offer_hold values
  ($1,'fixture-offer',2,20800,'held',now()+interval '10 minutes',null,null,null),
  ($2,'fixture-offer',2,20800,'held',now()+interval '10 minutes',now(),null,null)`,[id,other]);
 const p={total:20800,profileSnapshot:{offerId:'fixture-offer',inputs:[{},{}]},students:[
  {unit_amount:11300,selected_options:{clientIndex:0},selected_addons:[{key:'fixture-book',inventory_required:false}]},
  {unit_amount:9500,selected_options:{clientIndex:1},selected_addons:[]}]};
 const save=async (order,value)=>(await db.query('select lw_offer_events.freeze_sandbox_manual_option_snapshot($1,$2) v',[order,value])).rows[0].v;
 await assert.rejects(save(id,{...p,total:20700}),/sandbox_option_projection_mismatch/);
 const wrong=structuredClone(p);wrong.students[0].selected_addons[0].inventory_required=true;
 await assert.rejects(save(id,wrong),/sandbox_option_inventory_unsupported/);
 await assert.rejects(save(other,p),/sandbox_option_snapshot_too_late/);
 assert.deepEqual(await save(id,p),p);
 await db.query('update lw_offer_events.offer_hold set checkout_create_started_at=now() where id=$1',[id]);
 assert.deepEqual(await save(id,p),p);
 const changed=structuredClone(p);changed.students[0].selected_addons[0].key='different-book';
 await assert.rejects(save(id,changed),/sandbox_option_snapshot_conflict/);
 const {rows:[counts]}=await db.query(`select (select count(*)::int from lw_offer_events.sandbox_manual_option_snapshot) n,
  has_table_privilege('anon','lw_offer_events.sandbox_manual_option_snapshot','SELECT') can_read,
  has_table_privilege('authenticated','lw_offer_events.sandbox_manual_option_snapshot','SELECT') customer_can_read`);
 assert.deepEqual(counts,{n:1,can_read:false,customer_can_read:false});
 }finally{await db.close();}
});
