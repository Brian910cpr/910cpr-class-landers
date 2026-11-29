import {test} from 'node:test';
import assert from 'node:assert/strict';
import {calculateGroupQuote as quote} from '../supabase/functions/group-request/quote-policy.mjs';

const now = 1000;
const input = {provider:'aha', family:'bls', setting:'facility', headcount:12, verifiedServiceZone:true};
const testPackage = {provider:'aha', family:'bls', setting:'facility', baseCents:12345, additionalPersonCents:1000, included:8,maxPeople:12};
const fixture = {version:'synthetic-only', expiresAtMs:1200, currency:'USD',rules:[testPackage]};
test('server-supplied rate computes exact cents without a date, slot hold, or payment',()=>{
  assert.deepEqual(quote({...input, price:1},fixture,now),{type:'estimate',booked:false,subtotalCents:16345,
    currency:'USD',headcount:12,provider:'aha',family:'bls',priceVersion:'synthetic-only',expiresAtMs:1200});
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

test('ACLS and PALS remain written quote only even if pricing is supplied',()=>{
  for(const family of ['acls','pals']) {
    assert.deepEqual(quote({...input,family},{...fixture,rules:[{...testPackage,family}]},now),
      {type:'manual_quote',reason:'custom_program',booked:false});
  }
});

test('each certifier and course requires its own rate, never the AHA rate by default',()=>{
  for (const provider of ['arc','hsi']) for (const family of ['bls','cpr-aed']) {
    const selected={...input,provider,family};
    assert.equal(quote(selected,fixture,now).type,'manual_quote');
    const exact={...testPackage,provider,family,baseCents:22000};
    const priced=quote(selected,{...fixture,rules:[testPackage,exact]},now);
    assert.equal(priced.subtotalCents,26000);
    assert.equal(priced.provider,provider);
    assert.equal(priced.family,family);
  }
});
