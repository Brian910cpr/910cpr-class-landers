// Disposable fixture only. canonicalState is produced by a private read of
// landerware_public_addon_state (not by a browser), and quote initiation must
// still revalidate prices and reserve digital stock in the hold transaction.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {chooseQuoteOptions,readBlsPreviewOptions} from './bls-public-addon-quote-gate.mjs';


const revision = input => createHash('sha256').update(input).digest('hex');
const offer = {offerId:'synthetic_offer',courseId:'209806',baseCents:7500,currency:'usd'};
const rows = [
  {key:'manual_option',display_name:'eManual',unit_amount:2000,active:true},
  {key:'fa_option',display_name:'First Aid',unit_amount:5000,active:true},
];
const digital = {available:true,product_id:'synthetic_private_manual',fulfillment_mode:'digital_code',inventory_required:true};
const service = {available:true,product_id:'synthetic_private_service',fulfillment_mode:'manual',inventory_required:false};
const blocked = {available:false,reason:'product_mapping_required'};
const quote = (left,right,items=rows) => chooseQuoteOptions(offer,items,new Map([['manual_option',left],['fa_option',right]]),revision);

test('unmapped add-ons are omitted without removing the base class quote', () => {
  const r = quote(blocked,blocked);
  assert.equal(r.publicQuote.baseCents,7500);
  assert.deepEqual(r.publicQuote.options,[]);
  assert.equal(r.privateBlocked.length,2);
  assert.doesNotMatch(JSON.stringify(r.publicQuote), /product_mapping_required/);
});
test('both proven modes expose label, key and cents but no private metadata', () => {
  const r = quote(digital,service);
  assert.equal(r.publicQuote.options.length,2);
  assert.deepEqual(Object.keys(r.publicQuote.options[0]).sort(),['amountCents','key','label']);
  assert.doesNotMatch(JSON.stringify(r.publicQuote), /synthetic_private|inventory_required|fulfillment_mode/);
});
test('stock change affects only its option and requires quote review', () => {
  const a = quote(digital,service).publicQuote;
  const b = quote({available:false,reason:'stock_required'},service).publicQuote;
  assert.notEqual(a.revision,b.revision);
  assert.deepEqual(b.options.map(x=>x.key),['fa_option']);
  assert.equal(b.baseCents,a.baseCents);
});
test('unverified response and contradictory stock modes are distinct from explicit unavailability', () => {
  assert.throws(()=>quote(undefined,service),/catalog_unverified/);
  assert.throws(()=>quote({...digital,inventory_required:false},service),/catalog_unverified/);
});
test('same-price canonical product remap invalidates quote without disclosing mapping', () => {
  const a=quote(digital,service).publicQuote;
  const b=quote({...digital,product_id:'synthetic_remap'},service).publicQuote;
  assert.deepEqual(a.options,b.options);
  assert.notEqual(a.revision,b.revision);
  assert.doesNotMatch(JSON.stringify(b),/synthetic_remap/);
});
test('orders of returned catalog rows do not change quote identity', () => {
  assert.equal(quote(digital,service).publicQuote.revision,quote(digital,service,[...rows].reverse()).publicQuote.revision);
});

test('preview reads only exact server offer/version and returns no blocked details', async()=>{
  const scope={...offer,publishVersion:'version-1'};
  const result=await readBlsPreviewOptions(scope,async query=>{
    assert.deepEqual(query,{offerId:offer.offerId,courseId:'209806',publishVersion:'version-1'});
    return {...query,entries:rows,state:new Map([['manual_option',digital],['fa_option',blocked]])};
  });
  assert.equal(result.status,'verified');
  assert.equal(result.options.length,1);
  assert.match(result.revision,/^[a-f0-9]{64}$/);
  assert.doesNotMatch(JSON.stringify(result),/private|product_mapping_required/);
});
test('wrong version or failed lookup withholds add-ons rather than leaking details', async()=>{
  const scope={...offer,publishVersion:'version-2'};
  assert.deepEqual(await readBlsPreviewOptions(scope,async q=>({...q,publishVersion:'version-1'})),
    {status:'temporarily_unavailable',options:[]});
  assert.deepEqual(await readBlsPreviewOptions(scope,async()=>{throw Error('internal details');}),
    {status:'temporarily_unavailable',options:[]});
});
test('Heartsaver and BLS Renewal never call the BLS option resolver', async()=>{
  let calls=0;
  for(const courseId of ['209809','359474']) {
    assert.deepEqual(await readBlsPreviewOptions({...offer,courseId,publishVersion:'version-1'},async()=>{calls++;}),
      {status:'not_applicable',options:[]});
  }
  assert.equal(calls,0);
});
