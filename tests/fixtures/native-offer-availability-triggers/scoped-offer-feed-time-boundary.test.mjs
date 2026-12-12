import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createScopedOfferFeed} from './scoped-offer-feed.mjs';

const origin='https://checkout.fixture.test';
const t=Date.parse('2026-12-07T15:00:00Z');
const iso=n=>new Date(n).toISOString();
const id=n=>'lw-offer-v2-'+String(n).repeat(64);
const offer=(n,start)=>({offerId:id(n),course:'BLS',location:'Fixture room',
 startsAt:iso(start),endsAt:iso(start+7200000),amountCents:7500,seatCount:1});
const paths=['/offers.json','/landerware-sessions.ics','/go/live-offers'];
const readBody=async (response,path)=>{
 const body=await response.text();
 return path.endsWith('.ics')?body.replace(/\r\n /g,''):body;
};
function setup({validUntil=iso(t+60000),offers=[offer(1,t),offer(2,t+1800000)]}={}){
 const run=createScopedOfferFeed({origin,clock:()=>t,readSnapshot:async()=>({
  revision:4,observedAt:iso(t-60000),validUntil,offers
 })});
 return path=>run(new Request(origin+path));
}
test('a just-started offer disappears across all feeds without dropping the next verified class',async()=>{
 const request=setup();
 for(const path of paths){
  const r=await request(path);assert.equal(r.status,200,path);
  assert.equal(r.headers.get('x-landerware-revision'),'4');
  const clean=await readBody(r,path);
  assert.equal(clean.includes(id(1)),false);
  assert.equal(clean.includes(origin+'/register/?session='+id(2)),true);
 }
});
test('stale snapshots and malformed rows still fail closed',async()=>{
 for(const request of [setup({validUntil:iso(t)}),setup({offers:[{...offer(1,t),endsAt:'invalid'},offer(2,t+1800000)]})])
  for(const path of paths)assert.equal((await request(path)).status,503,path);
});

test('all three feeds withdraw a fresh-looking snapshot when authority changes',async()=>{
 let sourceRevision=4, publishedRevision=4;
 const trace=[];
 const authoritative=[offer(2,t+1800000)];
 const run=createScopedOfferFeed({origin,clock:()=>t,readSnapshot:async()=>{
   trace.push('snapshot');
   return {revision:publishedRevision,observedAt:iso(t-100),validUntil:iso(t+60000),offers:authoritative};
 },readCurrentRevision:async()=>{trace.push('revision');return {sourceRevision,publishedRevision};}});
 for(const path of paths){
   const current=await run(new Request(origin+path));
   assert.equal(current.status,200);
   assert.ok((await readBody(current,path)).includes(origin+'/register/?session='+id(2)),path);
 }
 sourceRevision=5; // Newly committed capacity change, publication hasn't caught up.
 for(const path of paths){
   const blocked=await run(new Request(origin+path));
   assert.equal(blocked.status,503);
   assert.ok(!(await blocked.text()).includes(id(2)));
 }
 publishedRevision=5;
 authoritative.splice(0,1,offer(3,t+3600000));
 for(const path of paths){
   const current=await run(new Request(origin+path));
   assert.equal(current.headers.get('x-landerware-revision'),'5');
   const body=await readBody(current,path);
   assert.ok(body.includes(origin+'/register/?session='+id(3)),path);assert.ok(!body.includes(id(2)),path);
 }
 assert.deepEqual(trace,Array.from({length:9},()=>['snapshot','revision']).flat());
});

test('a reader already holding an old snapshot cannot leak it after a newer revision is published',async()=>{
 const current={sourceRevision:5,publishedRevision:5};
 const run=createScopedOfferFeed({origin,clock:()=>t,readSnapshot:async()=>({
   revision:4,observedAt:iso(t-100),validUntil:iso(t+60000),offers:[offer(2,t+1800000)]
 }),readCurrentRevision:async()=>current});
 for(const path of paths){
   const response=await run(new Request(origin+path));
   assert.equal(response.status,503,path);
   assert.equal(response.headers.get('cache-control'),'no-store');
   assert.equal(response.headers.has('x-landerware-revision'),false);
   assert.deepEqual(await response.json(),{error:'availability_temporarily_unverified'});
 }
});

test('an offer crossing its start during the final revision read leaves other starts visible',async()=>{
 for(const path of paths){
   let now=t-1;
   const run=createScopedOfferFeed({origin,clock:()=>now,readSnapshot:async()=>({
     revision:4,observedAt:iso(t-60000),validUntil:iso(t+60000),
     offers:[offer(1,t),offer(2,t+1800000)]
   }),readCurrentRevision:async()=>{now=t;return 4;}});
   const response=await run(new Request(origin+path));
   assert.equal(response.status,200,path);
   const body=await readBody(response,path);
   assert.equal(body.includes(id(1)),false,path);
   assert.equal(body.includes(origin+'/register/?session='+id(2)),true,path);
 }
});

test('unqualified local wall clocks cannot become different offered times across consumers',async()=>{
 for(const request of [
  setup({validUntil:'2026-12-07T15:01:00'}),
  setup({offers:[{...offer(2,t+1800000),startsAt:'2026-12-07T15:30:00'}]})
 ]){
  for(const path of paths){
   const response=await request(path);
   assert.equal(response.status,503,path);
   assert.ok(!(await response.text()).includes(id(2)),path);
  }
 }
 const request=setup({offers:[{...offer(2,t+1800000),
  startsAt:'2026-12-07T10:30:00.123456-05:00',endsAt:'2026-12-07T12:30:00.123456-05:00'}]});
 for(const path of paths){
  const response=await request(path);
  assert.equal(response.status,200,path);
  const body=await readBody(response,path);
  assert.ok(body.includes(origin+'/register/?session='+id(2)),path);
  if(path.endsWith('.ics'))assert.match(body,/DTSTART:20261207T153000Z/);
  if(!path.endsWith('.ics'))assert.match(body,/10:30/);
 }
});

test('all feeds enforce the same bounded lease even if an adapter reports a long expiry',async()=>{
 const max=15*60*1000, seen=iso(t-60000), good=iso(t-60000+max);
 for(const path of paths){
  for(const [expiry,status] of [[good,200],[iso(t-60000+max+1),503]]){
   const run=createScopedOfferFeed({origin,clock:()=>t,readSnapshot:async()=>({
    revision:4,observedAt:seen,validUntil:expiry,offers:[offer(2,t+1800000)]
   }),readCurrentRevision:async()=>4});
   const res=await run(new Request(origin+path));
   assert.equal(res.status,status,path);
   const body=await readBody(res,path);
   assert.equal(body.includes(id(2)),status===200,path);
  }
 }
});
