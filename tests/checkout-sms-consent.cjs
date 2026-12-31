const assert=require('node:assert/strict');
const fs=require('node:fs');
const read=p=>fs.readFileSync(p,'utf8');
const ui=read('docs/assets/generic-checkout.js');
const shared=read('supabase/functions/_shared/checkout-profile.mjs').replace(/^export /gm,'');
const src=read('supabase/functions/public-registration/generic.mjs').replace(/^import .*$/gm,'').replace(/^export /gm,'');
const api=Function('shared','const {normalizeCheckoutProfile,checkoutSelection}=shared;'+src+';return {genericCheckout,smsRecord,sameSms}')(Function(shared+';return {normalizeCheckoutProfile,checkoutSelection}')());
const {smsOptions,smsInput}=Function(ui.slice(ui.indexOf('function smsOptions'),ui.indexOf('function addStudent'))+';return {smsOptions,smsInput}')();
const html=smsOptions(0);
assert.equal(html.match(/type="checkbox"/g).length,2);
assert(!html.includes(' checked')&&!html.includes(' required='));
assert(html.includes('/privacy-terms/')&&html.includes('automated marketing'));
for(const a of [false,true])for(const b of [false,true]){
 const card={querySelector:q=>({checked:q.includes('class')?a:b})};
 const fields={phone:'910-555-0100'},student=smsInput(card,fields),data=api.smsRecord(student,fields);
 assert.equal(!!data.smsConsent,a||b);
 if(a||b){
  assert.equal(data.smsConsent.mobile,'+19105550100');assert.equal(data.smsConsent.classTexts,a);assert.equal(data.smsConsent.renewal,b);
  assert(!api.sameSms(data,student,{phone:'9105550101'}));assert(!api.sameSms(data,{},fields));
 }
 assert(api.sameSms(data,student,fields));
}
assert.throws(()=>api.smsRecord({smsConsent:{version:'910cpr-sms-v1',classTexts:'true',renewal:false}},{phone:'9105550100'}));
assert.throws(()=>api.smsRecord({smsConsent:{version:'910cpr-sms-v1',classTexts:true,renewal:false}},{phone:''}));
console.log('SMS: all combinations, matching retries, malformed flags and phone isolation passed');