// Invoke inside the shared Stripe webhook AFTER its raw-body signature and
// account/environment verification, BEFORE any public-order/retail lookup.
// An offer hold has no canonical public order until paid seating commits.
// Return null only for a non-offer event, so offer events never fall through.
const ID=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const PAID_TYPES=new Set(['checkout.session.completed','checkout.session.async_payment_succeeded']);
const KNOWN_UNPAID_TYPES=new Set(['checkout.session.async_payment_failed','checkout.session.expired']);
const bad=()=>({status:400,body:{ok:false,error:'Invalid offer payment evidence'}});
const retry=()=>({status:503,body:{ok:false,error:'Offer payment reconciliation pending'}});
const ack=status=>({status:200,body:{ok:true,status}});

export async function dispatchVerifiedOfferEvent(event,{expectedLive,report}){
  const session=event?.data?.object;
  const m=session?.metadata;
  if (!m || !Object.hasOwn(m,'landerware_offer_order_id')) return null;
  const id=m.landerware_offer_order_id;
  if(typeof expectedLive!=='boolean' || typeof report!=='function')return retry();
  const sessionPrefix=expectedLive?'cs_live_':'cs_test_';
  if(typeof id!=='string'||!ID.test(id)||m.landerware_order_id!==id||session.client_reference_id!==id||
     session.object!=='checkout.session'||session.mode!=='payment'||event.livemode!==expectedLive||
     session.livemode!==expectedLive||typeof session.id!=='string'||
     !session.id.startsWith(sessionPrefix)||!/^[a-zA-Z0-9]+$/.test(session.id.slice(sessionPrefix.length)))return bad();
  // Unpaid is not evidence that a payment can never settle. The worker
  // checks current provider state and decides if/when a hold can reopen.
  if(KNOWN_UNPAID_TYPES.has(event.type))return ack('awaiting_provider_reconciliation');
  if(!PAID_TYPES.has(event.type))return ack('ignored');
  if(event.type==='checkout.session.completed' && session.payment_status==='unpaid')return ack('payment_pending');
  if(session.payment_status!=='paid')return bad();
  try{
    const outcome=await report(session.id);
    if(outcome?.status==='confirmed')return ack('confirmed');
    // applyPaid returns payment_review only after its durable review write.
    if(outcome?.status==='payment_review')return ack('payment_review');
    return retry();
  }catch{return retry();}
}
