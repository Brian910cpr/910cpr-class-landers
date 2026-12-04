// Staging-only contract. Inject the reviewed installed checkout profile functions;
// the same step must eventually run inside the private calendar-owned hold transaction.
const wireFields=new Set(['firstName','lastName','email','phone','onlineCompleted','onlineCompletionAcknowledged']);
const isRecord=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
const only=(x,keys)=>isRecord(x)&&Object.keys(x).every(k=>keys.includes(k));
const invalid=()=>{throw Error('invalid_offer_profile_intake');};

export function buildProfileIntake({offer,profile,normalized,body},{checkoutSelection,requiredUploadKeys}){
 if(!offer||offer.currency!=='usd'||!Number.isSafeInteger(offer.amountCents)||offer.amountCents<=0||
    !Number.isSafeInteger(offer.seatsAvailable)||offer.seatsAvailable<1||
    typeof offer.internalCourseKey!=='string'||offer.internalCourseKey!==profile?.course_id||
    normalized?.courseKey!==offer.internalCourseKey||normalized.currency!==offer.currency||
    !Number.isSafeInteger(normalized.baseCents)||normalized.baseCents<0||normalized.profileKey!==profile.profile_key||normalized.profileVersion!==profile.version||
    !Number.isSafeInteger(normalized.maxStudents)||normalized.maxStudents<1||normalized.maxStudents>10||
    typeof checkoutSelection!=='function'||typeof requiredUploadKeys!=='function')throw Error('offer_profile_changed');
 if(!only(body,['offerId','profileKey','profileVersion','displayTotalCents','students']))invalid();
 if(body.offerId!==offer.id||body.profileKey!==normalized.profileKey||body.profileVersion!==normalized.profileVersion)
   throw Error('offer_profile_changed');
 if(!Number.isSafeInteger(body.displayTotalCents)||body.displayTotalCents<=0||!Array.isArray(body.students)||
    !body.students.length||body.students.length>Math.min(normalized.maxStudents,offer.seatsAvailable))invalid();
 // Replace only the course default after matching the server-held offer and course profile.
 const sessionProfile={...normalized,baseCents:offer.amountCents};
 const fields=new Map(normalized.fields.map(f=>[f.key,f]));
 let amount=0;
 const students=body.students.map(input=>{
   if(!only(input,['fields','selectedChoices'])||!isRecord(input.fields)||!Array.isArray(input.selectedChoices)||
      input.selectedChoices.length>30||Object.entries(input.fields).some(([k,v])=>!fields.has(k)||typeof v!==(fields.get(k).type==='checkbox'?'boolean':'string')))invalid();
   // Never charge the retail total for a student who requested company billing.
   if(Object.entries(input.fields).some(([k,v])=>fields.get(k)?.wire==='billingCode'&&typeof v==='string'&&v.trim()))
     throw Error('sponsor_path_required');
   const chosen=checkoutSelection(sessionProfile,input.fields,input.selectedChoices);
   if(chosen.driver!=='native_order')throw Error('offer_profile_wrong_driver');
   if(requiredUploadKeys(sessionProfile,chosen.selectedChoices).length)throw Error('offer_profile_upload_required');
   if(!Number.isSafeInteger(chosen.amountCents)||chosen.amountCents<offer.amountCents)invalid();
   amount+=chosen.amountCents;
   if(!Number.isSafeInteger(amount)||amount>10000000)invalid();
   const wire={};
   for(const [key,f] of fields)if(wireFields.has(f.wire)&&Object.hasOwn(chosen.fields,key))wire[f.wire]=chosen.fields[key];
   return {wire,selectedChoices:chosen.selectedChoices,addons:chosen.addons,bindings:chosen.bindings,amountCents:chosen.amountCents};
 });
 if(body.displayTotalCents!==amount)throw Error('offer_profile_total_changed');
 return {offerId:offer.id,profileKey:normalized.profileKey,profileVersion:normalized.profileVersion,
   currency:offer.currency,amountCents:amount,students};
}
