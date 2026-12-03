const assert = require('node:assert/strict');
const { test } = require('node:test');
const { fetchCurrentPublication } = require('../docs/assets/resolved-selector-availability.js');
const now = Date.parse('2026-12-02T21:33:00Z');
const path = '/data/block-selector-availability/bls.json';
const fixture = (generatedAt, validUntil) => ({pageKey:'bls', schemaVersion:'selector-resolved-availability.v1',
  generatedAt, validUntil, dates:[{date:'2026-12-05',startTimes:[{courses:[{offerType:'dynamic_appointment'}]}]}]});
const expired = fixture('2026-12-02T21:15:45Z','2026-12-02T21:30:45Z');
const fresh = fixture('2026-12-02T21:31:02Z','2026-12-02T21:46:01Z');
function requestFor(select, seen) {
  return async url => {seen.push(url);return {ok:true,json:async()=>select(url)};};
}
test('one alternate cache key recovers newly published but initially cached-out dates',async()=>{
  const seen=[];
  const request=requestFor(url=>url.includes('?retry=')?fresh:expired,seen);
  assert.equal(await fetchCurrentPublication(path+'?v=old',{request,now:()=>now}),fresh);
  assert.deepEqual(seen,[path+'?v=old',path+'?current='+Math.floor(now/30000),path+'?retry='+Math.floor(now/30000)]);
});
test('both cache keys expired does not resurrect dynamic starts',async()=>{
  const seen=[];
  await assert.rejects(fetchCurrentPublication(path,{latest:true,request:requestFor(()=>expired,seen),now:()=>now}), /awaiting refresh/);
  assert.equal(seen.length,2);
});
test('a fresh primary feed avoids any extra request',async()=>{
  const seen=[];
  assert.equal(await fetchCurrentPublication(path,{latest:true,request:requestFor(()=>fresh,seen),now:()=>now}),fresh);
  assert.equal(seen.length,1);
});
