import assert from 'node:assert/strict';
import test from 'node:test';
import {offerRef, offerBusinessReference} from '../supabase/functions/_shared/native-offer-admission.mjs';
import {checkoutOfferSelection,offerCheckoutURL,resolveCheckoutOffer} from '../supabase/functions/_shared/native-offer-handoff.mjs';

const now=Date.parse('2026-11-28T22:42:00Z');
const t=Date.parse('2026-12-01T15:00:00Z');
const course='210549', instructor='fixture-qualified-instructor', room='fixture-shipyard-b';
function heartCode(add={}){
 const offer={course,clientId:'910CPR',locationId:'4018',timeZone:'America/New_York',instructor,room,start:t,end:t+45*60000,...add};
 return {public:true,courseLabel:'AHA HeartCode BLS',locationLabel:'Wilmington; Shipyard Blvd',currency:'usd',offer,
  lockedRevision:'proof-1',evidence:{complete:true,revision:'proof-1',asOf:now-1000,validUntil:now+60_000,
  capability:{mode:'test',course,clientId:'910CPR',locationId:'4018',room,eligibleInstructors:[instructor],priceCents:5500,seatLimit:2,minutes:45,setupMinutes:0,turnMinutes:15,leadMinutes:1440},
  qualification:{course,instructor,start:t-60_000,end:t+60*60000},
  coverage:[{start:t-60_000,end:t+60*60000,instructor,room}],conflicts:[]}};
}
test('the actual 10 AM example round trips using only an offer ID; no class is needed for a quote',async()=>{
 const row=heartCode(), ref=await offerRef(row.offer);
 const selection=offerCheckoutURL(ref,'test');
 assert.equal(checkoutOfferSelection(selection),ref);
 assert.equal(offerCheckoutURL(ref,'live'),null);
 const r=await resolveCheckoutOffer({activation:'test',authorizedClientId:'910CPR',selection,now,resolveCurrent:async k=>{assert.equal(ref,k);return row}});
 assert.deepEqual(r,{ok:true,quote:{offerId:ref,course:'AHA HeartCode BLS',location:'Wilmington; Shipyard Blvd',startsAt:'2026-12-01T15:00:00.000Z',endsAt:'2026-12-01T15:45:00.000Z',priceCents:5500,currency:'usd',paymentReady:false}});
 assert.equal(await offerRef({...row.offer,kind:'a different scheduling category',sessionId:'any'}),ref);
});
test('the three same-time offers are separate; assignment is not part of any ID',async()=>{
 const row=heartCode(), a=await offerRef(row.offer);
 const ge={...row.offer,clientId:'GE',locationId:'ACE'};
 const psg={...row.offer,clientId:'PSG',locationId:'ILM'};
 assert.equal(new Set(await Promise.all([row.offer,ge,psg].map(offerRef))).size,3);
 assert.deepEqual([row.offer,ge,psg].map(offerBusinessReference),[
  '20261201-1000-210549-910CPR-4018','20261201-1000-210549-GE-ACE','20261201-1000-210549-PSG-ILM']);
 for(const changes of [{start:t+60000},{course:'209806'},{locationId:'OTHER'},{clientId:'OTHER'}])
  assert.notEqual(await offerRef({...row.offer,...changes}),a);
 for(const change of [{end:t+46*60000},{room:'room-c'},{instructor:'another'},{instructor:null,room:null}])
  assert.equal(await offerRef({...row.offer,...change}),a);
 for(const change of [{clientId:null},{locationId:null}])
  assert.equal(await offerRef({...row.offer,...change}),null);
});
test('same local time at fall-back has distinct underlying IDs',async()=>{
 const offer=heartCode().offer;
 const early={...offer,start:Date.parse('2026-11-01T01:30:00-04:00')};
 const late={...offer,start:Date.parse('2026-11-01T01:30:00-05:00')};
 assert.equal(offerBusinessReference(early),offerBusinessReference(late));
 assert.notEqual(await offerRef(early),await offerRef(late));
});
test('tenant and venue authorization remain binding even when an ID is known',async()=>{
 const row=heartCode(), ref=await offerRef(row.offer);
 const base={activation:'test',selection:offerCheckoutURL(ref,'test'),now};
 for(const authorizedClientId of [undefined,'GE'])
  assert.equal((await resolveCheckoutOffer({...base,authorizedClientId,resolveCurrent:()=>row})).reason,'offer_unavailable');
 const wrong={...row,evidence:{...row.evidence,capability:{...row.evidence.capability,locationId:'ACE'}}};
 assert.equal((await resolveCheckoutOffer({...base,authorizedClientId:'910CPR',resolveCurrent:()=>wrong})).reason,'unsupported_capability');
});
test('ambiguous locator, forged fields, wrong host, or mixed session and offer fail before lookup',async()=>{
 const row=heartCode(), ref=await offerRef(row.offer), u=offerCheckoutURL(ref,'test');
 for(const suffix of ['&session=1','&priceCents=1','&course=210549','&offer='+ref,'#anything']){
  let looked=false;
  const r=await resolveCheckoutOffer({activation:'test',authorizedClientId:'910CPR',selection:u+suffix,now,resolveCurrent:async()=>{looked=true;return row}});
  assert.deepEqual(r,{ok:false,reason:'invalid_offer'});assert.equal(looked,false);
 }
 assert.equal(checkoutOfferSelection('https://other.example'+u),null);
});
test('no mode, stale evidence, missing candidate, mismatch, and private candidate do not produce a quote',async()=>{
 const row=heartCode(), ref=await offerRef(row.offer);
 const req={activation:'test',authorizedClientId:'910CPR',selection:offerCheckoutURL(ref,'test'),now};
 assert.equal((await resolveCheckoutOffer({...req,activation:'live',resolveCurrent:()=>{throw Error('must not call')}})).reason,'disabled');
 for(const r of [null, {...row,public:false}, {...row,offer:{...row.offer,start:t+60000}}])
  assert.equal((await resolveCheckoutOffer({...req,resolveCurrent:()=>r})).reason,'offer_unavailable');
 assert.equal((await resolveCheckoutOffer({...req,now:now+60_000,resolveCurrent:()=>row})).reason,'stale_evidence');
});
test('qualified staffing can change before finalization without invalidating the offer link',async()=>{
 const row=heartCode(), ref=await offerRef(row.offer);
 const req={activation:'test',authorizedClientId:'910CPR',selection:offerCheckoutURL(ref,'test'),now};
 const before=await resolveCheckoutOffer({...req,resolveCurrent:()=>row});
 const alternate='fixture-alternate-qualified';
 row.offer.instructor=alternate;
 row.evidence.capability.eligibleInstructors=[alternate];
 row.evidence.qualification.instructor=alternate;
 row.evidence.coverage[0].instructor=alternate;
 const after=await resolveCheckoutOffer({...req,resolveCurrent:()=>row});
 assert.deepEqual(before,after);
 assert.equal(after.ok,true);
 row.evidence.qualification=null;
 assert.equal((await resolveCheckoutOffer({...req,resolveCurrent:()=>row})).reason,'qualification_outside_window');
});
