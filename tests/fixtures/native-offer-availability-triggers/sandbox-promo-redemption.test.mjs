import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';

test('finite promo uses are held, replay-safe, and reopen only after explicit unpaid release',async()=>{
 const db=new PGlite();
 const order=i=>'00000000-0000-4000-8000-'+String(i).padStart(12,'0');
 const course=order(90), other=order(91);
 try{
 await db.exec(`create role anon;create role authenticated;create role service_role;
 create schema lw_offer_events;
 create table lw_offer_events.publication(singleton boolean);
 insert into lw_offer_events.publication values(true);
 create table lw_offer_events.offer_hold(id uuid primary key,final_cents integer,quantity integer,state text,snapshot jsonb,expires_at timestamptz);
 `);
 await db.exec(await readFile(new URL('./sandbox-promo-redemption.sql',import.meta.url),'utf8'));
 await db.query("insert into lw_offer_events.sandbox_promo_grant values ('g','r',$1,true,now()-interval '1 day',now()+interval '1 day',1)",[course]);
 const add=(q,i,c=course)=>q.query("insert into lw_offer_events.offer_hold values($1,8500,1,'held',jsonb_build_object('course_id',$2::text),now()+interval '15 minutes')",[order(i),c]);
 const take=(q,i,uses=1)=>q.query("select (lw_offer_events.freeze_sandbox_promo_redemption($1,'g','r',$2,8500)).*",[order(i),uses]);
 await db.transaction(async q=>{await add(q,1);await take(q,1);});
 await take(db,1);
 await assert.rejects(db.transaction(async q=>{await add(q,2);await take(q,2);}),/promo_not_eligible/);
 assert.equal((await db.query('select id from lw_offer_events.offer_hold')).rows.length,1);
 await db.query("update lw_offer_events.offer_hold set expires_at=now()-interval '1 second'");
 await assert.rejects(db.transaction(async q=>{await add(q,2);await take(q,2);}),/promo_not_eligible/);
 await db.query("update lw_offer_events.offer_hold set state='unpaid_released'");
 await assert.rejects(take(db,1),/promo_not_eligible/);
 await assert.rejects(db.transaction(async q=>{await add(q,2,other);await take(q,2);}),/promo_not_eligible/);
 await db.transaction(async q=>{await add(q,2);await take(q,2);});
 await db.query("update lw_offer_events.offer_hold set state='paid' where id=$1",[order(2)]);
 await take(db,2);
 await assert.rejects(db.transaction(async q=>{await add(q,3);await take(q,3);}),/promo_not_eligible/);
 assert.equal((await db.query('select order_id from lw_offer_events.sandbox_promo_redemption')).rows.length,2);
 }finally{await db.close();}
});
