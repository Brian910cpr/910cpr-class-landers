import {test} from 'node:test';
import assert from 'node:assert/strict';
import {freezeSandboxManualOptions as freeze} from './sandbox-manual-option-projection.mjs';
const gen=()=>({
 q:{offerId:'fixture-offer',profileKey:'fixture-profile',profileVersion:3,unitCents:9500,currency:'usd',quantity:2},
 p:{offerId:'fixture-offer',profileKey:'fixture-profile',profileVersion:3,amountCents:20800,currency:'usd',students:[
  {wire:{email:'one@example.test'},amountCents:11300,addons:[{key:'book',quantity:1}],selectedChoices:['book'],bindings:{manualChoice:'book'}},
  {wire:{email:'two@example.test'},amountCents:9500,addons:[],selectedChoices:[],bindings:{}}]},
 c:new Map([['book',{unit_cents:1800,inventory_required:false,fulfillment:'manual',display_name:'Test printed book',manufacturer_sku:'TEST-SKU'}]])
});
test('one of two students keeps the add-on and independent native client index',()=>{
 const {q,p,c}=gen(),r=freeze(p,q,c);
 assert.equal(r.total,20800);
 assert.deepEqual(r.students,[{unit_amount:11300,selected_options:{clientIndex:0},selected_addons:[
  {key:'book',quantity:1,unit_cents:1800,display_name:'Test printed book',inventory_required:false,manufacturer_sku:'TEST-SKU'}]},
  {unit_amount:9500,selected_options:{clientIndex:1},selected_addons:[]}]);
 assert.equal(r.profileSnapshot.inputs[0].bindings.manualChoice,'book');
 assert.deepEqual(r.profileSnapshot.inputs[1].selectedChoices,[]);
 p.students[0].wire.email='changed@example.test';c.get('book').unit_cents=2100;
 assert.equal(r.profileSnapshot.inputs[0].fields.email,'one@example.test');
 assert.equal(r.students[0].selected_addons[0].unit_cents,1800);
 assert.throws(()=>{r.students[0].selected_addons[0].unit_cents=2100;},TypeError);
});
test('requires an explicitly manual non-inventory item',()=>{
 for(const v of [true,undefined]){const {q,p,c}=gen();c.get('book').inventory_required=v;
  assert.throws(()=>freeze(p,q,c),/sandbox_addon_inventory_or_fulfillment_unverified/);}
 const {q,p,c}=gen();c.delete('book');assert.throws(()=>freeze(p,q,c),/sandbox_addon_inventory_or_fulfillment_unverified/);
});
test('rejects changes to profile, order total, authoritative unit price, and duplicate option',()=>{
 for(const mutate of [(q,p)=>q.profileVersion++, (q,p)=>p.amountCents--,(q,p,c)=>c.get('book').unit_cents++,
  (q,p)=>p.students[0].addons.push({key:'book',quantity:1})]){const {q,p,c}=gen();mutate(q,p,c);
  assert.throws(()=>freeze(p,q,c),/sandbox_projection_mismatch/);}
});
