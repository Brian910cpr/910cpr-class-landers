import {test} from 'node:test';
import assert from 'node:assert/strict';
import {buildProfileIntake} from './offer-profile-intake.mjs';

// Synthetic declaration/price results. Do not embed the installed resolver,
// private client or company data, or catalog keys from the live environment.
const offer={id:'lw-offer-v2-'+'a'.repeat(64),currency:'usd',amountCents:7500,seatsAvailable:2,internalCourseKey:'fixture-course'};
const profile={course_id:offer.internalCourseKey,profile_key:'fixture_profile',version:3};
const normalized={courseKey:profile.course_id,profileKey:profile.profile_key,profileVersion:3,baseCents:7500,
 currency:'usd',maxStudents:2,fields:[{key:'email',wire:'email',type:'email'},{key:'company',wire:'billingCode',type:'text'}]};
const pair=[
 {fields:{email:'a@example.test'},selectedChoices:['book']},
 {fields:{email:'b@example.test'},selectedChoices:[]}
];
const valid={offerId:offer.id,profileKey:profile.profile_key,profileVersion:3,displayTotalCents:16749,students:pair};
const resolver={
 checkoutSelection(view,fields,selectedChoices){
   if(selectedChoices.some(c=>!['book','upload','skills'].includes(c)))throw Error('option_unavailable');
   const book=selectedChoices.includes('book');
   return {fields,selectedChoices,addons:book?[{key:'fixtureBook',quantity:1}]:[],
     bindings:book?{manualChoice:'ebook'}:{},amountCents:view.baseCents+(book?1749:0),
     driver:selectedChoices.includes('skills')?'skills_reservation':'native_order'};
 },
 requiredUploadKeys(_profile,choices){return choices.includes('upload')?['test-document']:[];}
};
const submit=(body=valid,replace={})=>buildProfileIntake({offer,profile,normalized,body,...replace},resolver);

test('per-student options use the server price and preserve authorized bindings',()=>{
 const x=submit();
 assert.equal(x.amountCents,16749);
 assert.deepEqual(x.students.map(s=>s.amountCents),[9249,7500]);
 assert.deepEqual(x.students[0].addons,[{key:'fixtureBook',quantity:1}]);
 assert.deepEqual(x.students[0].bindings,{manualChoice:'ebook'});
 assert.deepEqual(x.students[1].addons,[]);
 assert.deepEqual(x.students[0].wire,{email:'a@example.test'});
});
for(const [title,body,replace,message] of [
 ['tampered displayed total',{...valid,displayTotalCents:15000},{},'offer_profile_total_changed'],
 ['stale profile version',{...valid,profileVersion:2},{},'offer_profile_changed'],
 ['wrong course/profile',valid,{offer:{...offer,internalCourseKey:'other'}},'offer_profile_changed'],
 ['capacity too low',valid,{offer:{...offer,seatsAvailable:1}},'invalid_offer_profile_intake'],
 ['retail with business billing',{...valid,students:[{...pair[0],fields:{...pair[0].fields,company:'test-payer'}},pair[1]]},{},'sponsor_path_required'],
 ['unsupported choice',{...valid,students:[{...pair[0],selectedChoices:['fake']},pair[1]]},{},'option_unavailable'],
 ['required upload',{...valid,students:[{...pair[0],selectedChoices:['book','upload']},pair[1]]},{},'offer_profile_upload_required'],
 ['wrong checkout driver',{...valid,students:[{...pair[0],selectedChoices:['book','skills']},pair[1]]},{},'offer_profile_wrong_driver'],
 ['unknown fields',{...valid,students:[{...pair[0],fields:{...pair[0].fields,priceCents:'1'}},pair[1]]},{},'invalid_offer_profile_intake']
])test('private profile intake refuses '+title,()=>assert.throws(()=>submit(body,replace),{message}));

test('two same-course sessions keep the eBook on its student and require review if the price changes',()=>{
 const later={...offer,id:'lw-offer-v2-'+'b'.repeat(64),amountCents:9000};
 const body={...valid,offerId:later.id,displayTotalCents:19749};
 assert.equal(submit().amountCents,16749);
 const priced=submit(body,{offer:later});
 assert.equal(priced.amountCents,19749);
 assert.deepEqual(priced.students.map(s=>s.amountCents),[10749,9000]);
 assert.deepEqual(priced.students.map(s=>s.addons),[[{key:'fixtureBook',quantity:1}],[]]);
 assert.throws(()=>submit({...body,displayTotalCents:16749},{offer:later}),{message:'offer_profile_total_changed'});
 assert.throws(()=>submit(body,{offer:{...later,amountCents:9100}}),{message:'offer_profile_total_changed'});
});
