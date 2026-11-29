import {test} from 'node:test';
import assert from 'node:assert/strict';
import {calculateGroupQuote as quote} from '../supabase/functions/group-request/quote-policy.mjs';

const now = 1000;
const input = {provider:'aha', family:'heartsaver', setting:'facility', headcount:12, verifiedServiceZone:true};
const testPackage = {provider:'aha', family:'heartsaver', setting:'facility', baseCents:12345, additionalPersonCents:1000, included:8,maxPeople:12};
const fixture = {version:'synthetic-only', expiresAtMs:1200, currency:'USD',rules:[testPackage]};
test('server-supplied rate computes exact cents without a date, slot hold, or payment',()=>{
  assert.deepEqual(quote({...input, price:1},fixture,now),{type:'estimate',booked:false,subtotalCents:16345,
    currency:'USD',headcount:12,provider:'aha',family:'heartsaver',priceVersion:'synthetic-only',expiresAtMs:1200});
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

const bls = {...input, family:'bls', materialOption:'book'};
const blsRule = {provider:'aha', family:'bls', setting:'facility', courseKey:'aha-bls-group',
  durationMinutes:300, instructorCents:35000, cardsAndSuppliesUnitCents:2000, maxPeople:12,
  materialRates:[{sku:'25-1102',unitCents:2020},{sku:'25-3553',unitCents:3800}]};
const blsPolicy = {...fixture, rules:[testPackage,blsRule]};

test('trusted BLS Group rates yield one instructor charge and exactly one selected item per participant', ()=>{
  const result = quote({...bls, price:1, instructorCents:1, cardsAndSuppliesUnitCents:0, materialSku:'wrong', durationMinutes:60},blsPolicy,now);
  assert.deepEqual(result,{type:'estimate',booked:false,courseKey:'aha-bls-group',durationMinutes:300,
    instructorCents:35000,cardsAndSuppliesUnitCents:2000,subtotalCents:83240,currency:'USD',headcount:12,provider:'aha',family:'bls',
    materialOption:'book',materialSku:'25-1102',materialUnitCents:2020,materialsCents:24240,cardsAndSuppliesCents:24000,
    priceVersion:'synthetic-only',expiresAtMs:1200});
  assert.equal(quote({...bls,materialOption:'heartcode'},blsPolicy,now).subtotalCents,104600);
  assert.equal(quote({...bls,headcount:1},blsPolicy,now).subtotalCents,39020);
});
test('BLS Group refuses missing material prices, invalid course mapping, capacity, or cross-setting rates', ()=>{
  for (const materialOption of ['', '__proto__', 'BLS Provider Manual', null]) {
    assert.equal(quote({...bls,materialOption},blsPolicy,now).reason,'material_selection');
  }
  const oldBls = {...testPackage,family:'bls'};
  for (const rule of [oldBls,{...blsRule,cardsAndSuppliesUnitCents:0},{...blsRule,cardsAndSuppliesUnitCents:undefined},{...blsRule,instructorCents:34000},{...blsRule,durationMinutes:120},
    {...blsRule,materialRates:[blsRule.materialRates[0],blsRule.materialRates[0]]},
    {...blsRule,materialRates:[blsRule.materialRates[1]]}, {...blsRule,materialRates:[{sku:'25-1102',unitCents:2021}]}, {...blsRule,materialRates:[{sku:'25-1102',unitCents:0}]}]) {
    assert.equal(quote(bls,{...fixture,rules:[rule]},now).reason,'rates_unavailable');
  }
  assert.equal(quote({...bls,headcount:13},blsPolicy,now).reason,'headcount_review');
  assert.equal(quote({...bls,setting:'bus'},blsPolicy,now).reason,'package_review');
  assert.equal(quote(bls,blsPolicy,1200).reason,'rates_unavailable');
});
