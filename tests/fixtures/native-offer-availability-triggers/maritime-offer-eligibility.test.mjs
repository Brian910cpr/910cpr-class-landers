import test from 'node:test';
import assert from 'node:assert/strict';
import {verifyMaritimeOffer as check} from './maritime-offer-eligibility.mjs';
const now=Date.parse('2031-01-03T12:00Z'), startsAt='2031-01-04T15:00:00Z', endsAt='2031-01-04T17:00:00Z';
const publicSessionId='lw-offer-v2-'+'c'.repeat(64);
const registrationUrl='https://www.910cpr.com/register/?session='+publicSessionId;
const offer={visibility:'public',registrationBackend:'landerware',publicSessionId,registrationUrl,checkoutVerified:true,
 seatsRemaining:1,startsAt,endsAt,format:'classroom',expiresAt:now+300000,courseId:'hs-demo',instructorId:'fixture-i',locationId:'fixture-l'};
const proof={publicSessionId,program:'AMERHA-216',verified:true,fullRequiredSections:true,marinerDocumentationReady:true,
 format:'classroom',minimumScheduledMinutes:120,validThrough:Date.parse(endsAt),courseId:offer.courseId,
 instructorId:offer.instructorId,locationId:offer.locationId};
test('a verified full-Curriculum maritime session can use an existing exact native checkout',()=>{
 assert.deepEqual(check(offer,proof,now),{eligible:true,registrationUrl});
});
test('generic Heartsaver inventory, legacy sessions and mismatched formats are not maritime bookings',()=>{
 for (const o of [{...offer,visibility:'unlisted'}, {...offer,registrationBackend:'enrollware'},
  {...offer,registrationUrl:'https://www.910cpr.com/register/?session=12345'},
  {...offer,checkoutVerified:false},{...offer,seatsRemaining:0}]){
   assert.deepEqual(check(o,proof,now),{eligible:false,reason:'public_native_checkout_unverified'});
 }
 for (const p of [{...proof,program:'Heartsaver'},{...proof,publicSessionId:'12345'},
  {...proof,fullRequiredSections:false},{...proof,format:'blended'},{...proof,marinerDocumentationReady:false},
  {...proof,locationId:'elsewhere'},{...proof,instructorId:'another'},{...proof,minimumScheduledMinutes:121}]){
   assert.deepEqual(check(offer,p,now),{eligible:false,reason:'maritime_coverage_unverified'});
 }
 assert.equal(check({...offer,expiresAt:now},proof,now).eligible,false);
});
