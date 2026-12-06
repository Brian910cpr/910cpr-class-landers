// Disposable fixture only. canonicalState is produced by a private read of
// landerware_public_addon_state (not by a browser), and quote initiation must
// still revalidate prices and reserve digital stock in the hold transaction.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';

function chooseQuoteOptions(offer, entries, state, revision) {
  if (!offer || offer.courseId !== '209806' || offer.currency !== 'usd' ||
      !Number.isSafeInteger(offer.baseCents) || offer.baseCents < 1 ||
      !Array.isArray(entries) || !(state instanceof Map) || typeof revision !== 'function')
    throw Error('catalog_unverified');
  const options = [], blocked = [], bindings = [], seen = new Set();
  for (const row of entries.filter(x=>x.active===true)) {
    if (!/^[a-z0-9_]+$/.test(row.key) || seen.has(row.key) ||
        !Number.isSafeInteger(row.unit_amount) || row.unit_amount<1 ||
        typeof row.display_name!=='string' || !row.display_name.trim()) throw Error('catalog_unverified');
    seen.add(row.key);
    const proof=state.get(row.key);
    if (!proof || typeof proof.available!=='boolean') throw Error('catalog_unverified');
    if (!proof.available) { blocked.push({key:row.key,reason:proof.reason}); continue; }
    if (typeof proof.product_id!=='string' || !proof.product_id ||
        !(proof.fulfillment_mode==='digital_code' && proof.inventory_required===true ||
          proof.fulfillment_mode==='manual' && proof.inventory_required===false)) throw Error('catalog_unverified');
    options.push({key:row.key,label:row.display_name,amountCents:row.unit_amount});
    bindings.push([row.key,proof.product_id,proof.fulfillment_mode,proof.inventory_required]);
  }
  options.sort((a,b)=>a.key.localeCompare(b.key));
  const opaqueRevision=revision(JSON.stringify([offer.offerId,offer.courseId,offer.baseCents,offer.currency,options,bindings.sort((a,b)=>a[0].localeCompare(b[0]))]));
  if (typeof opaqueRevision!=='string'||!/^[a-f0-9]{64}$/.test(opaqueRevision)) throw Error('catalog_unverified');
  return { publicQuote:{courseId:offer.courseId,baseCents:offer.baseCents,currency:offer.currency,options,revision:opaqueRevision}, privateBlocked:blocked };
}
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
