// Stage-only recovery copy and eligibility. Does not enqueue, schedule or
// send. A future worker must recheck booking, payment and consent atomically
// when claiming the one delivery idempotency key, not trust an old draft.
const UUID=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const EMAIL=/^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PHONE=/^\+[1-9][0-9]{7,14}$/;
const OFFER=/^lw-offer-v2-[0-9a-f]{64}$/;
const NAT=/^\d{3,16}$/;
const LW_SESSION=/^lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const SITE='https://www.910cpr.com';
const FAMILIES=Object.freeze({
 bls:'/bls.html',acls:'/acls.html',pals:'/pals.html',heartsaver:'/heartsaver.html',
 arc:'/arc.html',hsi:'/hsi.html',family:'/family-cpr.html',uscg:'/courses/uscg-first-aid-cpr-aed.html'
});
const maxFollowupAge=24*60*60*1000;
const maxAvailabilityAge=60*1000;
const recent=(t,now,max)=>Number.isSafeInteger(t)&&t<=now&&now-t<=max;
const count=(n,min)=>Number.isSafeInteger(n)&&n>=min&&n<=100;
const sameSelection=(a,s)=>a?.courseId===s.courseId&&a.startsAt===s.startsAt&&a.locationId===s.locationId;
function exactLink(selection,available,now){
 if(available?.state!=='available'||available.checkoutVerified!==true||!recent(available.checkedAt,now,maxAvailabilityAge)||
    !Number.isSafeInteger(available.expiresAt)||available.expiresAt<=now||
    !sameSelection(available,selection)||!count(selection.quantity,1)||!count(available.seatsRemaining,selection.quantity))
   return null;
 try{
   const url=new URL(available.registrationUrl);
   const session=url.searchParams.get('session')??'';
   if(url.origin!==SITE||url.pathname!=='/register/'||url.username||url.password||url.hash||url.searchParams.size!==1||
      (!OFFER.test(session)&&!NAT.test(session)&&!LW_SESSION.test(session))||session!==available.publicSessionId)return null;
   return url.href;
 }catch{return null;}
}
const titleText=x=>typeof x==='string'?x.replace(/[\r\n]+/g,' ').trim().slice(0,100):'';

export function planAbandonedCheckoutRecovery({order,contact,availability,now}={}){
 if(!Number.isSafeInteger(now)||!UUID.test(order?.id??'')||order.state!=='unpaid_released'||
    order.providerStatus!=='expired'||order.providerPaymentStatus!=='unpaid'||order.paymentObserved!==false||
    order.seatReserved!==false||order.replacementBooking!==false||order.recoveryAlreadyClaimed!==false||
    !recent(order.releasedAt,now,maxFollowupAge)||!recent(order.recheckedAt,now,maxAvailabilityAge)||
    !Number.isFinite(Date.parse(order.selection?.startsAt))||Date.parse(order.selection.startsAt)<=now||
    !order.selection?.courseId||!order.selection?.locationId||contact?.verifiedForOrder!==true||
    contact.doNotContact!==false)return null;
 const path=Object.hasOwn(FAMILIES,order.selection.family)?FAMILIES[order.selection.family]:null;
 if(!path)return null;
 const calendar=SITE+path;
 const link=exactLink(order.selection,availability,now);
 const gone=availability?.state==='unavailable'&&recent(availability.checkedAt,now,maxAvailabilityAge)&&
    sameSelection(availability,order.selection);
 const insufficient=availability?.state==='available'&&recent(availability.checkedAt,now,maxAvailabilityAge)&&
    Number.isSafeInteger(availability.expiresAt)&&availability.expiresAt>now&&sameSelection(availability,order.selection)&&
    count(order.selection.quantity,1)&&count(availability.seatsRemaining,0)&&availability.seatsRemaining<order.selection.quantity;
 const channel=contact.smsOptIn===true&&PHONE.test(contact.phone??'')?'sms':
   contact.emailAllowed===true&&EMAIL.test(contact.email??'')&&contact.email.length<=254?'email':null;
 if(!channel)return null;
 const course=titleText(order.selection.courseName)||'CPR class';
 const key='abandoned-checkout:'+order.id.toLowerCase();
 const target=channel==='sms'?contact.phone:contact.email;
 if(channel==='sms'){
   const intro='910CPR: Sorry you didn’t get to finish booking. No seat was reserved.';
   const next=link?'The time is open right now: '+link+'\nIf it fills, choose another time: ':
     gone?'That time is no longer available. Choose another time: ':
     insufficient?'That time no longer has enough seats for everyone. Choose another time: ':
     'We couldn’t verify that time is still open. See current times: ';
   return {key,channel,target,body:intro+' '+next+calendar};
 }
 const intro='Sorry you didn’t get to finish booking '+course+'. Your checkout ended before a seat was reserved.';
 const next=link?'That time is open right now, but it isn’t being held. If it still works for you, pick up here:\n'+link+'\n\nIf it fills before you get there, you can choose another time here:':
   gone?'That time is no longer available. Here’s the calendar for the same course so you can choose another time:':
   insufficient?'That time no longer has enough seats for everyone. Here’s the calendar for the same course so you can choose another time:':
   'We couldn’t verify that time is still open. You can see the current times for the same course here:';
 return {key,channel,target,subject:'Need another try at booking your 910CPR class?',
   body:intro+'\n\n'+next+'\n'+calendar+'\n\n910CPR'};
}
