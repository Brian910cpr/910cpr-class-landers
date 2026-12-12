import test from 'node:test';
import assert from 'node:assert/strict';
import {planAbandonedCheckoutRecovery} from './abandoned-checkout-recovery.mjs';

const now=Date.parse('2031-02-03T15:00Z');
const selection={family:'heartsaver',courseId:'209809',courseName:'AHA Heartsaver First Aid CPR AED',
 startsAt:'2031-02-05T15:00Z',locationId:'fixture-location',quantity:2};
const order={id:'d7373d9e-bb81-411f-add7-ceadf21c2608',state:'unpaid_released',
 providerStatus:'expired',providerPaymentStatus:'unpaid',paymentObserved:false,seatReserved:false,
 replacementBooking:false,recoveryAlreadyClaimed:false,releasedAt:now-3600000,recheckedAt:now-2000,selection};
const contact={verifiedForOrder:true,doNotContact:false,emailAllowed:true,email:'checkout@example.test',
 smsOptIn:false,phone:'+19105550101'};
const registrationUrl='https://www.910cpr.com/register/?session=lw-offer-v2-'+'a'.repeat(64);
const avail={state:'available',checkoutVerified:true,checkedAt:now-50,expiresAt:now+30000,
 courseId:selection.courseId,startsAt:selection.startsAt,locationId:selection.locationId,seatsRemaining:2,registrationUrl,publicSessionId:new URL(registrationUrl).searchParams.get('session')};
function plan(change={}){
 return planAbandonedCheckoutRecovery({order,contact,availability:avail,now,...change});
}
test('still-open time gets exact registration link plus the same course calendar',()=>{
 const result=plan();assert.equal(result.channel,'email');assert.equal(result.target,contact.email);
 assert.match(result.body,/Sorry you didn’t get to finish booking/);
 assert.match(result.body,/before a seat was reserved/);
 assert.ok(result.body.includes(registrationUrl));
 assert.match(result.body,/isn’t being held/);
 assert.match(result.body,/https:\/\/www\.910cpr\.com\/heartsaver\.html/);
});
test('a sold time is named unavailable; stale or unknown availability gets neutral guidance',()=>{
 const gone=plan({availability:{...avail,state:'unavailable'}});
 assert.match(gone.body,/time is no longer available/);assert.ok(!gone.body.includes(registrationUrl));
 for(const a of [{...avail,checkedAt:now-61000},{...avail,state:'unknown'},{...avail,checkoutVerified:false},
   {...avail,registrationUrl:'https://coastalcprtraining.enrollware.com/enroll?id=88'},
   {...avail,startsAt:'2031-02-07T15:00Z'}]){
   const unsure=plan({availability:a});assert.match(unsure.body,/couldn’t verify/);
   assert.ok(!unsure.body.includes(registrationUrl));
   assert.match(unsure.body,/\/heartsaver\.html/);
 }
});
test('SMS requires explicit opt-in and uses same dedupe key as the email fallback',()=>{
 assert.equal(plan().channel,'email');
 const text=plan({contact:{...contact,smsOptIn:true}});
 assert.equal(text.channel,'sms');assert.equal(text.key,plan().key);
 assert.match(text.body,/No seat was reserved/);
 assert.equal(plan({contact:{...contact,smsOptIn:true,phone:'bad-number'}}).channel,'email');
 assert.equal(plan({contact:{...contact,emailAllowed:false}}),null);
 assert.equal(plan({contact:{...contact,doNotContact:true}}),null);
});
test('skip paid, pending, replaced, duplicate, stale or unauthenticated contact',()=>{
 for(const change of [{paymentObserved:true},{providerStatus:'open'},{providerPaymentStatus:'paid'},
   {state:'held'},{seatReserved:true},{replacementBooking:true},{recoveryAlreadyClaimed:true},
   {recheckedAt:now-61000},{releasedAt:now-86400001},{selection:{...selection,startsAt:'2031-02-02T15:00Z'}}]){
   assert.equal(plan({order:{...order,...change}}),null);
 }
 assert.equal(plan({contact:{...contact,verifiedForOrder:false}}),null);
});

test('recovery needs enough freshly verified seats for the entire original party',()=>{
 for (const contactData of [contact,{...contact,smsOptIn:true}]){
   const fullParty=plan({contact:contactData});
   assert.ok(fullParty.body.includes(registrationUrl));
   const insufficient=plan({contact:contactData,availability:{...avail,seatsRemaining:1}});
   assert.match(insufficient.body,/no longer has enough seats for everyone/);
   assert.ok(!insufficient.body.includes(registrationUrl));
   assert.match(insufficient.body,/heartsaver\.html/);
   for (const seatsRemaining of [null,undefined,'2',-1,2.5]) {
     const uncertain=plan({contact:contactData,availability:{...avail,seatsRemaining}});
     assert.match(uncertain.body,/couldn’t verify/);
     assert.ok(!uncertain.body.includes(registrationUrl));
   }
 }
 assert.ok(!plan({order:{...order,selection:{...selection,quantity:undefined}}}).body.includes(registrationUrl));
 assert.match(plan({availability:{...avail,seatsRemaining:1,expiresAt:now}}).body,/couldn’t verify/);
});

test('a token from another session cannot appear in a recovery message',()=>{
 const otherId='lw-offer-v2-'+'b'.repeat(64);
 for (const availability of [{...avail,publicSessionId:otherId},{...avail,publicSessionId:undefined},
  {...avail,registrationUrl:'https://www.910cpr.com/register/?session=12345'}]){
   const message=plan({availability});
   assert.match(message.body,/couldn’t verify/);
   assert.doesNotMatch(message.body,/\/register\//);
   assert.match(message.body,/heartsaver\.html/);
 }
 const nativeUrl='https://www.910cpr.com/register/?session=14801194';
 const native=plan({availability:{...avail,registrationUrl:nativeUrl,publicSessionId:'14801194'}});
 assert.ok(native.body.includes(nativeUrl));
});

test('a verified canonical LanderWare session can be shared, but not a different token',()=>{
 const id='lw-f450a199-41f5-42f6-bd55-2a443ab1100f';
 const link='https://www.910cpr.com/register/?session='+id;
 const native={...avail,publicSessionId:id,registrationUrl:link};
 assert.ok(plan({availability:native}).body.includes(link));
 for(const availability of [{...native,publicSessionId:'lw-4454c905-35fd-4c56-aef9-10611b98660a'},
   {...native,registrationUrl:link+'&extra=x'},{...native,checkoutVerified:false}]){
   assert.doesNotMatch(plan({availability}).body,/\/register\//);
 }
});
