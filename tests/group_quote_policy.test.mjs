import {test} from 'node:test';
import assert from 'node:assert/strict';
import {calculateGroupQuote as quote} from '../supabase/functions/group-request/quote-policy.mjs';

const now = 1000;
const input = {family:'bls', setting:'facility', headcount:12, verifiedServiceZone:true};
const testPackage = {family:'bls', setting:'facility', baseCents:12345, additionalPersonCents:1000, included:8,maxPeople:12};
const fixture = {version:'synthetic-only', expiresAtMs:1200, currency:'USD',rules:[testPackage]};
test('server-supplied rate computes exact cents without a date, slot hold, or payment',()=>{
  assert.deepEqual(quote({...input, price:1},fixture,now),{type:'estimate',booked:false,subtotalCents:16345,
    currency:'USD',headcount:12,priceVersion:'synthetic-only',expiresAtMs:1200});
  assert.equal(quote({...input,headcount:4},fixture,now).subtotalCents,12345);
});
test('unsupported family, bus, unknown service zone, excess headcount, and stale pricing request review',()=>{
  for(const incomplete of [{family:'pals'},{setting:'bus'},{verifiedServiceZone:false},{headcount:13},{headcount:1.1}]){
    assert.equal(quote({...input,...incomplete},fixture,now).type,'manual_quote');
  }
  assert.equal(quote(input,fixture,1200).reason,'rates_unavailable');
  assert.equal(quote(input,{...fixture,rules:[testPackage,testPackage]},now).reason,'package_review');
  for(const malformed of [{maxPeople:0},{baseCents:1.01},{additionalPersonCents:-2},{included:20}]){
    assert.equal(quote(input,{...fixture,rules:[{...testPackage,...malformed}]},now).reason,'rates_unavailable');
  }
});
