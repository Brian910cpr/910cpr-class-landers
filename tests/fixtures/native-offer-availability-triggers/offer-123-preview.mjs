// Fixture only. Build from the existing 1-2-3 page into a separate, same-origin
// sandbox surface. The public registration page and production APIs are unchanged.
const OFFER=/^lw-offer-v2-[0-9a-f]{64}$/;
const INTENT=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const CHECKOUT=/^\/[cg]\/pay\/cs_test_[a-zA-Z0-9]+\/?$/;
const ENDPOINT='/api/offer-checkout/';

// Calendar links use the same session query parameter as the existing
// registration page. The old offer alias is accepted only by this isolated
// fixture so earlier test links still work; never combine the two.
export function previewOfferId(search) {
 const entries=[...new URLSearchParams(search)];
 const [key,offer]=entries[0]||[];
 if(entries.length!==1 || !['session','offer'].includes(key) || !OFFER.test(offer??''))
   throw Error('Choose a test offer from the preview calendar.');
 return offer;
}
export async function previewQuote(search, request=fetch) {
 const offer=previewOfferId(search);
 const response=await request(ENDPOINT+'?offer='+encodeURIComponent(offer),{cache:'no-store'});
 if(!response.ok) throw Error('This test time is no longer available.');
 const q=await response.json();
 if(q?.offerId!==offer || q.currency!=='usd' || !Number.isSafeInteger(q.amountCents) || q.amountCents<1 ||
    !Number.isSafeInteger(q.seatCount) || q.seatCount<1 ||
    ![q.course,q.location].every(x=>typeof x==='string'&&x.trim()) ||
    ![q.startsAt,q.endsAt].every(x=>typeof x==='string'&&Number.isFinite(Date.parse(x))) ||
    Date.parse(q.endsAt)<=Date.parse(q.startsAt)) throw Error('The preview could not verify this test time.');
 return Object.freeze({offerId:offer,course:q.course,location:q.location,startsAt:q.startsAt,endsAt:q.endsAt,
  amountCents:q.amountCents,price:q.amountCents/100,seatCount:Math.min(10,q.seatCount)});
}
export async function startPreviewPayment(quote,intentId,entries,request=fetch,reviewedPromo=null) {
 if(!OFFER.test(quote?.offerId??'') || !INTENT.test(intentId??'') || !Number.isSafeInteger(quote.amountCents) ||
    !Number.isSafeInteger(quote.seatCount) || quote.amountCents<1 ||
    !Array.isArray(entries)||entries.length<1||entries.length>Math.min(10,quote.seatCount))
   throw Error('insufficient_seats');
 if(entries.some(e=>!e || e.billingCode || e.addons?.length ||
    (e.manualChoice&&e.manualChoice!=='own-copy') || (e.firstAidChoice&&e.firstAidChoice!=='none')))
   throw Error('preview_options_not_enabled');
 let promo;
 if(reviewedPromo!==null) {
   if(!reviewedPromo||typeof reviewedPromo!=='object'||Array.isArray(reviewedPromo)||
      Object.keys(reviewedPromo).some(k=>!['code','studentIndexes','reviewedTotalCents'].includes(k))||
      typeof reviewedPromo.code!=='string'||!/^[A-Za-z0-9][A-Za-z0-9-]{3,39}$/.test(reviewedPromo.code.trim())||
      !Array.isArray(reviewedPromo.studentIndexes)||reviewedPromo.studentIndexes.length<1||
      new Set(reviewedPromo.studentIndexes).size!==reviewedPromo.studentIndexes.length||
      reviewedPromo.studentIndexes.some(i=>!Number.isSafeInteger(i)||i<0||i>=entries.length)||
      !Number.isSafeInteger(reviewedPromo.reviewedTotalCents)||reviewedPromo.reviewedTotalCents<1||
      reviewedPromo.reviewedTotalCents>=quote.amountCents*entries.length)throw Error('promo_review_invalid');
   promo={code:reviewedPromo.code.trim(),studentIndexes:[...reviewedPromo.studentIndexes],reviewedTotalCents:reviewedPromo.reviewedTotalCents};
 }
 const students=entries.map(({firstName,lastName,email,phone})=>({firstName,lastName,email,phone}));
 const response=await request(ENDPOINT,{method:'POST',headers:{'content-type':'application/json'},
   body:JSON.stringify({offerId:quote.offerId,intentId,seenUnitCents:quote.amountCents,
      payerEmail:students[0].email,payerPhone:students[0].phone,students,...(promo?{promo}:{})})});
 if(!response.ok) {
   if(response.status===409){const failure=await response.json().catch(()=>null);if(failure?.code==='offer_price_changed')throw Error('offer_price_changed');if(failure?.code==='promo_not_available')throw Error('promo_not_available');if(failure?.code==='offer_unavailable')throw Error('offer_unavailable');throw Error('insufficient_seats')}
   throw Error('registration_failed');
 }
 const p=await response.json();
 let u;try{u=new URL(p?.checkoutUrl)}catch{throw Error('registration_failed')}
 if(u.origin!=='https://checkout.stripe.com'||u.username||u.password||!CHECKOUT.test(u.pathname))
    throw Error('registration_failed');
 return u.href;
}
function replaceExact(source,old,next){
 if(!source.includes(old)||source.indexOf(old)!==source.lastIndexOf(old))throw Error('registration_template_changed');
 return source.replace(old,next);
}
function replaceBetween(source,first,last,change) {
 const i=source.indexOf(first),j=source.indexOf(last,i+first.length);
 if(i<0||j<0||source.indexOf(first,i+1)>=0)throw Error('registration_template_changed');
 return source.slice(0,i)+change+source.slice(j);
}
export function renderOfferPreview(source){
 let s=replaceBetween(source,"const API=","const esc=",[
  "import {previewQuote,startPreviewPayment} from './offer-123-preview.mjs';",
  "const app=document.getElementById('app'),params=new URLSearchParams(location.search),sessionId=params.get('session')||params.get('offer')||'';",
  ""
 ].join('\n'));
 s=replaceExact(s,'<script>\nimport {previewQuote','<script type="module">\nimport {previewQuote');
 s=replaceBetween(s,'const COMPANY_BILLING_CODES=','function studentHtml(',"const COMPANY_BILLING_CODES=[];\n");
 s=replaceExact(s,'${productOptions(index,session)}','');
 s=replaceExact(s,'2. Students, add-ons &amp; options','2. Students');
 s=replaceExact(s,'Enter each student and choose their options. Your selected class stays the same.',
  'Enter each student attending this class. This test preview uses the class fee only.');
 s=replaceExact(s,'Before options or billing-code adjustments.','No add-ons or billing codes are offered in this test preview.');
 s=replaceExact(s,'Estimate based on your selections. The server validates the final amount before payment.',
  'The server checks the class fee before payment.');
 s=replaceBetween(s,'async function load(){',' function render(session)',"async function load(){render(await previewQuote(location.search));}\n");
 s=replaceExact(s,"const time=when(session.startsAt,session.endsAt),storageKey=","const time=when(session.startsAt,session.endsAt),storageKey=");
 s=replaceExact(s,'<div class="eyebrow checkout-step">1. Your selected class','<p class="fine">Test preview. Do not enter real student information.</p><div class="eyebrow checkout-step">1. Your selected class');
 // Retain the inherited listeners' elements without offering inactive controls.
 s=replaceExact(s,'<label>Promo or billing code (optional)<input data-billing-code maxlength="80"',
  '<div hidden><label>Promo or billing code (optional)<input data-billing-code maxlength="80" disabled');
 s=replaceExact(s,'${same}<p class="student-total"','${same}</div><p class="student-total"');
 s=replaceExact(s,'type="checkbox" data-same-for-all','type="checkbox" data-same-for-all disabled');
 s=replaceExact(s,'Start with three characters to see a participating company.','Billing and promo codes are not enabled in this test preview.');
 s=replaceExact(s,'form.querySelectorAll(\'input,select,button\').forEach(control=>control.disabled=value);','form.querySelectorAll(\'input,select,button\').forEach(control=>control.disabled=value||(control.hasAttribute("data-billing-code")||control.hasAttribute("data-same-for-all")));');
 s=replaceExact(s,'cards.length>=10','cards.length>=session.seatCount');
 s=replaceExact(s,'students.children.length>=10','students.children.length>=session.seatCount');
 s=replaceBetween(s,'const order=entries(),r=await fetch','}catch(err){',"const checkoutUrl=await startPreviewPayment(session,key,entries());status.className='status ok';status.textContent='Opening Stripe test checkout…';location.assign(checkoutUrl)");
 s=replaceExact(s,"const messages={invalid_billing_code:","const messages={offer_unavailable:'This time is no longer available to book online. Check the calendar for another time.',offer_price_changed:'This session’s price changed. Refresh to review the new total before paying. You haven’t been charged.',invalid_billing_code:");
 s=s.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi,tag=>tag.includes("previewQuote,startPreviewPayment")?tag:"");
 s=s.replace(/<noscript\b[^>]*>[\s\S]*?<\/noscript>/gi,"");
 if(/wktwgcnwdvbebcobgyey|GTM-PQS8DCBH|const COMPANY_BILLING_CODES=\[\{/.test(s))throw Error('live_dependency_in_preview');
 return s;
}
