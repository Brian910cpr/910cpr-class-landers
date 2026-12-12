// Staging-only transport for the shared offer checkout. Inject private SQL
// adapters; never pass a database/Stripe key or raw row to the browser.
import {beginOfferPayment,reportOfferPayment} from './offer-payment-bridge.mjs';
import {dispatchVerifiedOfferEvent} from './offer-webhook-dispatch.mjs';
import {readBlsPreviewOptions} from './bls-public-addon-quote-gate.mjs';

const OFFER=/^lw-offer-v2-[0-9a-f]{64}$/;
const ID=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const TEST_SESSION=/^cs_test_[a-zA-Z0-9]+$/;
const JSON_HEADERS={'content-type':'application/json; charset=utf-8','cache-control':'no-store',
 'referrer-policy':'no-referrer','x-content-type-options':'nosniff'};
const send=(body,status=200)=>new Response(JSON.stringify(body),{status,headers:JSON_HEADERS});
const noOffer=()=>send({code:'offer_unavailable',message:'This time is no longer available to book online. Check the calendar for another time.'},409);
const failed=()=>send({message:'Online checkout could not start. No registration is confirmed.'},503);
async function smallBody(req,limit=12000){
 if(!req.body)throw Error('body_invalid');
 const reader=req.body.getReader(), decoder=new TextDecoder('utf-8',{fatal:true});
 let text='', size=0;
 try {
   for(;;){
     const {done,value}=await reader.read();
     if(done) return text+decoder.decode();
     size+=value.byteLength;
     if(size>limit){void reader.cancel().catch(()=>{});throw Error('body_large');}
     text+=decoder.decode(value,{stream:true});
   }
 } finally { reader.releaseLock(); }
}

export function createOfferCheckoutTransport({siteOrigin,lookupPublishedOffer,claimIntake,admitRequest,
  beginCreation,bindCheckout,stripe,loadHeldOrder,applyPaid,verifyWebhook,claimPromoIntake,readBlsCatalogPreview}) {
  const origin=new URL(siteOrigin);
  if(origin.protocol!=='https:'||origin.href!==origin.origin+'/')throw Error('invalid_site_origin');
  for (const fn of [lookupPublishedOffer,claimIntake,admitRequest,beginCreation,bindCheckout,loadHeldOrder,applyPaid,verifyWebhook])
    if(typeof fn!=='function')throw Error('incomplete_checkout_adapters');
  if(stripe?.mode!=='test')throw Error('staging_stripe_only');

  // Defense in depth: even a test adapter returning a live Session is rejected.
  const testSession=async promise=>{
    const s=await promise;
    if(!TEST_SESSION.test(s?.id||'')||s.livemode!==false)throw Error('staging_stripe_only');
    return s;
  };
  const provider={create:(params,key)=>testSession(stripe.create(params,key)),
    retrieve:id=>TEST_SESSION.test(id)?testSession(stripe.retrieve(id)):Promise.reject(Error('staging_stripe_only'))};
  const payment={beginCreation,bindCheckout,stripe:provider,siteOrigin};
  if(claimPromoIntake!=null&&typeof claimPromoIntake!=='function')throw Error('invalid_promo_adapter');
  if(readBlsCatalogPreview!=null&&typeof readBlsCatalogPreview!=='function')throw Error('invalid_addon_preview_adapter');
  const paymentReport={stripe:provider,loadHeldOrder,applyPaid};

  const handle=async function (req) {
    const u=new URL(req.url);
    if(u.origin!==origin.origin||u.pathname!=='/api/offer-checkout/')return send({message:'Not found.'},404);
    if(req.method==='GET'){
      const id=u.searchParams.get('offer')||'';
      if(!OFFER.test(id)||u.searchParams.getAll('offer').length!==1||[...u.searchParams.keys()].length!==1)
        return send({message:'Choose a time on the calendar.'},400);
      try{
        // Private adapter reads the same unexpired published revision as calendar.
        // No hold, resource calculation or provider call during link preview.
        const q=await lookupPublishedOffer(id);
        if(q?.offerId!==id||!Number.isSafeInteger(q.amountCents)||q.amountCents<=0||
            !Number.isSafeInteger(q.seatCount)||q.seatCount<1||
            ![q.course,q.location,q.startsAt,q.endsAt].every(v=>typeof v==='string'&&v.length>0))return noOffer();
        const base={offerId:q.offerId,course:q.course,location:q.location,startsAt:q.startsAt,endsAt:q.endsAt,
          amountCents:q.amountCents,currency:'usd',seatCount:q.seatCount,
          ...(q.courseId==='209809'?{courseId:q.courseId}:{})};
        // Preview-only diagnostic. This neither admits add-on purchases nor
        // changes the checkout UI. No option write exists on this route yet.
        if(readBlsCatalogPreview&&q.courseId==='209806'){
          const preview=await readBlsPreviewOptions({offerId:id,courseId:q.courseId,
            publishVersion:q.publishVersion,baseCents:q.amountCents,currency:'usd'},readBlsCatalogPreview);
          return send({...base,addOnPreview:{...preview,purchasable:false}});
        }
        return send(base);
      }catch{return failed();}
    }
    if(req.method!=='POST') return send({message:'Method not allowed.'},405);
    if(u.search||req.headers.get('origin')!==origin.origin||
      req.headers.get('content-type')?.split(';')[0].trim().toLowerCase()!=='application/json')
      return send({message:'Invalid checkout request.'},400);
    let body;
    try{
      body=JSON.parse(await smallBody(req));
    }catch(e){
      if(e?.message==='body_large') return send({message:'Request too large.'},413);
      return send({message:'Invalid checkout request.'},400);
    }
    const promo=body?.promo;
    if(Object.hasOwn(body??{},'promo')&&(!claimPromoIntake||!promo||typeof promo!=='object'||Array.isArray(promo)||
       Object.keys(promo).some(k=>!['code','studentIndexes','reviewedTotalCents'].includes(k))||
       typeof promo.code!=='string'||!/^[A-Za-z0-9_-]{3,80}$/.test(promo.code)||
       !Array.isArray(promo.studentIndexes)||!promo.studentIndexes.length||promo.studentIndexes.length>10||
       new Set(promo.studentIndexes).size!==promo.studentIndexes.length||
       !promo.studentIndexes.every(i=>Number.isSafeInteger(i)&&i>=0&&i<(body.students?.length??0))||
       !Array.isArray(body.students)||!body.students.every(student=>student&&typeof student==='object'&&
          !Array.isArray(student)&&Object.keys(student).every(k=>['firstName','lastName','email','phone'].includes(k)))||
       !Number.isSafeInteger(promo.reviewedTotalCents)||promo.reviewedTotalCents<1))
      return send({message:'Check the promotion and review the total before paying.'},400);
    if(!body||typeof body!=='object'||Array.isArray(body)||
       Object.keys(body).some(k=>!['offerId','intentId','seenUnitCents','payerEmail','payerPhone','students','promo'].includes(k))||
       typeof body.offerId!=='string'||!OFFER.test(body.offerId)||
       typeof body.intentId!=='string'||!ID.test(body.intentId)||
       !Number.isSafeInteger(body.seenUnitCents)||body.seenUnitCents<=0||
       typeof body.payerEmail!=='string'||(body.payerPhone!=null&&typeof body.payerPhone!=='string')||
       !Array.isArray(body.students)||body.students.length<1||body.students.length>10)
      return send({message:'Check the contact and class details.'},400);
    try{
      if(!await admitRequest(req,body.offerId))return send({message:'Please try again shortly.'},429);
      // Calendar atomically claims the offer, compares the displayed price,
      // validates/saves intake and commits the hold before initiating payment.
      // Promo adapter must atomically resolve the grant, compare the reviewed total
      // and commit the hold. Neither the raw code nor the reviewed amount goes to Stripe.
      const receipt=promo?await claimPromoIntake(body):null;
      const order=promo?receipt?.orderId:await claimIntake(body);
      if(order!==body.intentId)return failed();
      if(promo&&receipt.finalCents!==promo.reviewedTotalCents)throw Error('calendar_offer_price_changed');
      const chosen=promo?{...payment,beginCreation:async id=>{
        const hold=await beginCreation(id);
        if(hold?.final_cents!==receipt.finalCents)throw Error('calendar_offer_price_changed');
        return hold;
      }}:payment;
      const {checkoutUrl}=await beginOfferPayment(order,chosen);
      return send({checkoutUrl});
    }catch(e){
      if(e?.message==='promo_not_available')return send({code:'promo_not_available',message:'This promotion is not available. Review the price before paying.'},409);
      if(e?.message==='calendar_offer_price_changed') return send({code:'offer_price_changed',message:'The price changed. Refresh to review the new total before paying.'},409);
      if(['calendar_refresh_required','calendar_offer_unavailable','calendar_offer_conflict',
        'calendar_offer_full','offer_intent_conflict','hold_unavailable','held_room_unavailable'].includes(e?.message))return noOffer();
      if(['invalid_checkout_intake','invalid_checkout_student','duplicate_checkout_student'].includes(e?.message))
        return send({message:'Check the contact and student details.'},400);
      return failed();
    }
  };
  return {handle,callback:createOfferPaymentCallback({verifyWebhook,mode:'test',
    report:checkoutId=>reportOfferPayment(checkoutId,paymentReport)})};
}

export function createOfferPaymentCallback({verifyWebhook,report,mode}) {
  if(mode!=='test'||typeof verifyWebhook!=='function'||typeof report!=='function')
    throw Error('staging_callback_not_configured');
  return async req=>{
    if(req.method!=='POST')return send({message:'Method not allowed.'},405);
    let e;
    try{e=await verifyWebhook(req);}catch{return send({message:'Invalid notification.'},400);}
    const outcome=await dispatchVerifiedOfferEvent(e,{expectedLive:false,report});
    return outcome?send(outcome.body,outcome.status):send({message:'Invalid notification.'},400);
  };
}
