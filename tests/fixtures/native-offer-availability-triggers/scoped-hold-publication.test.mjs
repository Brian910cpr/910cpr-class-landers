import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {PGlite} from '@electric-sql/pglite';

test('holding one offer only suppresses its conflicting shared links until reconciliation',async()=>{
 const db=new PGlite();
 try{
 await db.exec(`create schema lw_offer_events;
   create role anon;create role authenticated;create role service_role;
   create table lw_offer_events.availability_dirty(generation bigint);`);
 for(const file of ['publication.sql','calendar-hold-first.sql','lookup-published-offer-checkout.sql'])
   await db.exec(await readFile(new URL(file,import.meta.url),'utf8'));
 const id=n=>'lw-offer-v2-'+String(n).repeat(64);
 const uuid=n=>'00000000-0000-4000-8000-'+String(n).padStart(12,'0');
 const query=async (sql,params=[]) => Object.values((await db.query(sql,params)).rows[0])[0];
 async function seed(n, hours, location, instructor, resource, scope) {
   await db.query(`insert into lw_offer_events.bookable_offer values($1,0,$2,$3,$4,$5,$6,null,
     now()+$7*interval '1 hour',now()+($7+2)*interval '1 hour',now()+$7*interval '1 hour',
     now()+($7+2)*interval '1 hour',now()+interval '8 minutes',4,9500,'usd')`,[id(n),uuid(100+n),uuid(location),uuid(instructor),uuid(resource),scope,hours]);
 }
 await seed(1,24,10,20,30,'block-a');
 await seed(2,24,10,20,30,'block-a');
 await seed(3,48,10,20,30,'block-b');
 await seed(4,25,11,20,31,'block-c'); // same instructor overlaps, different room
 await seed(5,25,10,21,30,'block-d'); // same room overlaps, different instructor
 await seed(6,25,11,21,31,'block-e'); // same day, independent
 const web=JSON.stringify({offers:[1,2,3,4,5,6].map(n=>({offerId:id(n),course:'Class '+n,location:'Room',amountCents:9500,seatCount:4}))});
 assert.equal(await query("select lw_offer_events.commit_publication(0,clock_timestamp(),clock_timestamp()+interval '8 minutes',$1,'fixture calendar','fixture csv')",[web]),true);
 const quote=n=>query('select lw_offer_events.lookup_published_offer_checkout($1)',[id(n)]);
 const claim=(n,i=n)=>query('select (lw_offer_events.claim_calendar_offer($1,$2,1,9500)).id',[uuid(i),id(n)]);
 for(const n of [1,2,3,4,5,6])assert.ok(await quote(n));
 assert.equal(await claim(1),uuid(1));
 for(const n of [1,2,4,5])assert.equal(await quote(n),null);
 await assert.rejects(claim(2),/calendar_offer_conflict/);
 await assert.rejects(claim(4),/calendar_offer_conflict/);
 await assert.rejects(claim(5),/calendar_offer_conflict/);
 assert.equal((await quote(3)).offerId,id(3));
 assert.equal((await quote(6)).offerId,id(6));
 assert.equal(await claim(3),uuid(3));
 assert.equal(await query('select count(*)::integer from lw_offer_events.fresh_publication'),0);
 await db.query("update lw_offer_events.offer_hold set expires_at=now()-interval '1 minute' where id=$1",[uuid(1)]);
 assert.equal(await quote(2),null); // elapsed is not released
 await db.query("update lw_offer_events.offer_hold set state='unpaid_released' where id=$1",[uuid(1)]);
 assert.equal((await quote(2)).offerId,id(2));
 assert.equal(await quote(3),null); // independent hold stays protected
 await db.query("update lw_offer_events.offer_hold set state='paid', checkout_id='cs_test_paid',payment_intent_id='pi_fixture' where id=$1",[uuid(3)]);
 assert.equal(await quote(6),null); // payment changes authoritative occupancy
 await assert.rejects(claim(6),/calendar_refresh_required/);
 const rev=await query('select source_revision from lw_offer_events.publication');
 await db.query('update lw_offer_events.bookable_offer set source_revision=$1',[rev]);
 assert.equal(await query("select lw_offer_events.commit_publication($1,clock_timestamp(),clock_timestamp()+interval '8 minutes',$2,'fixture calendar','fixture csv')",[rev,web]),true);
 assert.equal((await quote(6)).offerId,id(6));
 await db.exec('insert into lw_offer_events.availability_dirty values(1)');
 assert.equal(await quote(6),null); // unrelated canonical updates still require rebuild
 } finally {await db.close()}
});
