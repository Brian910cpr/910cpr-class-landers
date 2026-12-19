// Staging guard. A base Heartsaver offering alone does not prove AMERHA-216
// coverage. The policy and proof here must come from authorized private records.
const PUBLIC_ID=/^(?:lw-offer-v2-[a-f0-9]{64}|[0-9]{3,16})$/;
const parseTime=v=>typeof v==='string'?Date.parse(v):NaN;
export function verifyMaritimeOffer(offer, proof, now) {
 const fail=(reason)=>({eligible:false,reason});
 if(offer?.visibility!=='public'||offer.registrationBackend!=='landerware'||
    !PUBLIC_ID.test(offer.publicSessionId??'')||offer.checkoutVerified!==true||
    !Number.isSafeInteger(offer.seatsRemaining)||offer.seatsRemaining<1)
   return fail('public_native_checkout_unverified');
 const from=parseTime(offer.startsAt), to=parseTime(offer.endsAt);
 if(!Number.isSafeInteger(now)||!Number.isFinite(from)||!Number.isFinite(to)||from<=now||to<=from||
    !Number.isSafeInteger(offer.expiresAt)||offer.expiresAt<=now)
   return fail('time_unavailable');
 if(proof?.program!=='AMERHA-216'||proof.verified!==true||proof.fullRequiredSections!==true||
    proof.marinerDocumentationReady!==true||proof.publicSessionId!==offer.publicSessionId||
    proof.courseId!==offer.courseId||!offer.courseId||
    proof.instructorId!==offer.instructorId||!offer.instructorId||
    proof.locationId!==offer.locationId||!offer.locationId||
    !['classroom','blended'].includes(offer.format)||proof.format!==offer.format||
    !Number.isSafeInteger(proof.minimumScheduledMinutes)||proof.minimumScheduledMinutes<1||
    (to-from)/60000<proof.minimumScheduledMinutes||
    !Number.isSafeInteger(proof.validThrough)||proof.validThrough<to)
   return fail('maritime_coverage_unverified');
 let url;
 try{url=new URL(offer.registrationUrl);}catch{return fail('public_native_checkout_unverified');}
 if(url.origin!=='https://www.910cpr.com'||url.pathname!=='/register/'||
    url.username||url.password||url.hash||url.searchParams.size!==1||
    url.searchParams.get('session')!==offer.publicSessionId)
   return fail('public_native_checkout_unverified');
 return {eligible:true,registrationUrl:url.href};
}
