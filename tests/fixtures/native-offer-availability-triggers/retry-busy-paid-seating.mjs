// Private recurring worker only. The queue's claim must commit before this
// worker reads Stripe. reportOfferPayment retrieves exact current evidence
// again and delegates all schedule/seat authority to the original finalizer.
import {reportOfferPayment} from './offer-payment-bridge.mjs';

export async function retryBusyPaidSeating({claimOne, payment}, max=5) {
  if (!Number.isInteger(max) || max<1 || max>10) throw Error('invalid_paid_retry_limit');
  const counts={claimed:0,confirmed:0,pendingReview:0};
  for(let i=0;i<max;i++){
    const row=await claimOne();
    if(!row) break;
    counts.claimed++;
    try {
      const result=await reportOfferPayment(row.checkout_id,{
        ...payment,
        loadHeldOrder:(orderId)=>orderId===row.order_id ? payment.loadHeldOrder(orderId) : null
      });
      if(result.status==='confirmed') counts.confirmed++;
      else counts.pendingReview++;
    } catch {
      // Keep the exact review record in place. Never refund or release here,
      // and do not include PII, checkout IDs or provider errors in the report.
      counts.pendingReview++;
    }
  }
  return counts;
}
