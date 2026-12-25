import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHostedOfferStagingSite} from './hosted-offer-staging-site.mjs';
import {createScopedOfferSqlReadAdapter} from './scoped-offer-sql-read-adapter.mjs';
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
 const pilotCourse='23dfcfa7-4224-46ed-8d45-64d43d5425db';
 const query=async (sql,params=[]) => Object.values((await db.query(sql,params)).rows[0])[0];
 async function seed(n, hours, location, instructor, resource, scope) {
   await db.query(`insert into lw_offer_events.bookable_offer values($1,0,$2,$3,$4,$5,$6,null,
     now()+$7*interval '1 hour',now()+($7+2)*interval '1 hour',now()+$7*interval '1 hour',
     now()+($7+2)*interval '1 hour',now()+interval '8 minutes',4,9500,'usd')`,[id(n),n===3?pilotCourse:uuid(100+n),uuid(location),uuid(instructor),uuid(resource),scope,hours]);
 }
 await seed(1,24,10,20,30,'block-a');
 await seed(2,24,10,20,30,'block-a');
 await seed(3,48,10,20,30,'block-b');
 await seed(4,25,11,20,31,'block-c'); // same instructor overlaps, different room
 await seed(5,25,10,21,30,'block-d'); // same room overlaps, different instructor
 await seed(6,25,11,21,31,'block-e'); // same day, independent
 const web=JSON.stringify({offers:[1,2,3,4,5,6].map(n=>({offerId:id(n),course:'Class '+n,location:'Room',amountCents:9500,seatCount:4,...([2,3].includes(n)?{courseId:'209809'}:{})}))});
 assert.equal(await query("select lw_offer_events.commit_publication(0,clock_timestamp(),clock_timestamp()+interval '8 minutes',$1,'fixture calendar','fixture csv')",[web]),true);
 const reads=createScopedOfferSqlReadAdapter({query:db.query.bind(db)});
 const quote=n=>reads.lookupOffer(id(n));
 assert.equal(await reads.lookupOffer('not-an-offer'),null);
 const claim=(n,i=n)=>query('select (lw_offer_events.claim_calendar_offer($1,$2,1,9500)).id',[uuid(i),id(n)]);
 const origin='https://scoped-checkout.example.test';
 let changeAfterRead=false;
 const stage=createHostedOfferStagingSite({origin,persistProof:async()=>false,lookupProof:async()=>null,
   readOfferFeed:async()=> {
     const candidate=await reads.readSnapshot();
     if(changeAfterRead) {
       changeAfterRead=false;
       await db.exec('insert into lw_offer_events.availability_dirty values(1)');
     }
     return candidate;
   },
   readOfferRevision:reads.readCurrentRevision,
   checkout:async req=>{
     const row=await reads.lookupOffer(new URL(req.url).searchParams.get('offer'));
     return new Response(JSON.stringify(row),{status:row?200:409});
   }
 });
 assert.equal(await query("select has_function_privilege('anon', 'lw_offer_events.read_scoped_offer_revision()', 'EXECUTE')"),false);
 assert.equal(await reads.readCurrentRevision(),0);
 const paths=['/offers.json','/landerware-sessions.ics','/go/live-offers'];
 const get=p=>stage(new Request(origin+p));
 const link=n=>origin+'/register/?session='+id(n);
 async function assertParity(want){
   const replies=await Promise.all(paths.map(get));
   for(const r of replies){assert.equal(r.status,200);assert.equal(r.headers.get('cache-control'),'no-store')}
   assert.equal(new Set(replies.map(r=>r.headers.get('x-landerware-revision'))).size,1);
   const webRows=(await replies[0].json()).offers;
   assert.deepEqual(webRows.map(r=>r.offerId).sort(),want.map(id).sort());
   assert.deepEqual(webRows.map(r=>r.registrationUrl).sort(),want.map(link).sort());
   const cal=(await replies[1].text()).replace(/\r\n /g,'');
   assert.deepEqual(cal.split('\r\n').filter(l=>l.startsWith('URL:')).map(l=>l.slice(4)).sort(),want.map(link).sort());
   const csv=await replies[2].text();
   assert.deepEqual([...csv.matchAll(/"([^"]+\/register\/\?session=[^"]+)"/g)].map(m=>m[1]).sort(),want.map(link).sort());
   for(const n of want)assert.equal((await get('/api/offer-checkout/?offer='+id(n))).status,200);
 }
 await assertParity([1,2,3,4,5,6]);
 const identities=(await (await get('/offers.json')).json()).offers.filter(x=>x.courseId);
 assert.deepEqual(identities.map(x=>[x.offerId,x.courseId]),[[id(3),'209809']]);
 assert.equal((await quote(3)).courseId,'209809');
 assert.equal((await quote(2)).courseId,undefined,'A label in web JSON cannot override the bound course');
 for(const n of [1,2,3,4,5,6])assert.ok(await quote(n));
 assert.equal(await claim(1),uuid(1));
 await assertParity([3,6]);
 for(const n of [1,2,4,5])assert.equal(await quote(n),null);
 await assert.rejects(claim(2),/calendar_offer_conflict/);
 await assert.rejects(claim(4),/calendar_offer_conflict/);
 await assert.rejects(claim(5),/calendar_offer_conflict/);
 assert.equal((await quote(3)).offerId,id(3));
 assert.equal((await quote(6)).offerId,id(6));
 assert.equal(await claim(3),uuid(3));
 await assertParity([6]);
 assert.equal(await query('select count(*)::integer from lw_offer_events.fresh_publication'),0);
 await db.query("update lw_offer_events.offer_hold set expires_at=now()-interval '1 minute' where id=$1",[uuid(1)]);
 assert.equal(await quote(2),null); // elapsed is not released
 await db.query("update lw_offer_events.offer_hold set state='unpaid_released' where id=$1",[uuid(1)]);
 assert.equal((await quote(2)).offerId,id(2));
 await assertParity([1,2,4,5,6]);
 assert.equal(await quote(3),null); // independent hold stays protected
 await db.query("update lw_offer_events.offer_hold set state='paid', checkout_id='cs_test_paid',payment_intent_id='pi_fixture' where id=$1",[uuid(3)]);
 assert.equal(await quote(6),null); // payment changes authoritative occupancy
 for(const p of paths)assert.equal((await get(p)).status,503);
 await assert.rejects(claim(6),/calendar_refresh_required/);
 const rev=await query('select source_revision from lw_offer_events.publication');
 await db.query('update lw_offer_events.bookable_offer set source_revision=$1',[rev]);
 assert.equal(await query("select lw_offer_events.commit_publication($1,clock_timestamp(),clock_timestamp()+interval '8 minutes',$2,'fixture calendar','fixture csv')",[rev,web]),true);
 assert.equal((await quote(6)).offerId,id(6));
 await assertParity([1,2,3,4,5,6]);
 changeAfterRead=true;
 const raced=await get('/go/live-offers');
 assert.equal(raced.status,503); // stale response must stop before delivery
 assert.equal(await reads.readCurrentRevision(),null);
 assert.deepEqual(await raced.json(),{error:'availability_temporarily_unverified'});
 assert.equal(await quote(6),null); // unrelated canonical updates still require rebuild
 } finally {await db.close()}
});

test('private read adapter never turns missing, malformed or mismatched evidence into availability',async()=>{
 let calls=0, response={rows:[{value:null}]};
 const one='lw-offer-v2-'+'0'.repeat(64);
 const other='lw-offer-v2-'+'1'.repeat(64);
 const reads=createScopedOfferSqlReadAdapter({query:async(sql,args)=>{
  calls++;
  if(args.length)assert.deepEqual(args,[one]);
  assert.match(sql,/^select lw_offer_events\.(read_scoped_offer_feed\(\)|read_scoped_offer_revision\(\)|lookup_published_offer_checkout\(\$1\)) as value$/);
  return response;
 }});
 assert.equal(await reads.lookupOffer('malformed'),null);
 assert.equal(calls,0);
 assert.equal(await reads.readCurrentRevision(),null);
 assert.equal(await reads.readSnapshot(),null);
 response={rows:[{value:0}]};assert.equal(await reads.readCurrentRevision(),0);
 response={rows:[{value:'0'}]};await assert.rejects(reads.readCurrentRevision(),/invalid_private_feed_revision/);
 response={rows:[]};await assert.rejects(reads.readSnapshot(),/invalid_private_read_result/);
 response={rows:[{value:{offerId:other}}]};await assert.rejects(reads.lookupOffer(one),/invalid_private_offer_lookup/);
});
