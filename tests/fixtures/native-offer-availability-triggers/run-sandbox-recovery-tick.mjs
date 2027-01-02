// Isolated Sandbox fixture only. There is no public route or live deployment.
// claimDue must atomically lease a bounded set of already-bound orders;
// recordAttempt must accept only the same, still-current lease token.
import {randomUUID} from 'node:crypto';
import {reconcileMissedSandboxNotice} from './reconcile-missed-sandbox-notice.mjs';

const uuid=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const maxAttempts=5, leaseMs=180000, maxBatch=3;
const isBlocked=e=>['payment_not_bound','sandbox_notice_binding_changed','invalid_sandbox_reconciliation'].includes(e?.message);
export async function runSandboxRecoveryTick({enabled,account,claimDue,recordAttempt,payment,clock=Date.now}={}) {
 if(enabled!==true)return {status:'disabled',attempts:[]};
 if(!/^acct_[A-Za-z0-9]{1,120}$/.test(account??'')||payment?.account!==account||
   [claimDue,recordAttempt,payment.loadBoundOrder,payment.retrieve,payment.applyPaid,clock].some(fn=>typeof fn!=='function'))
   throw Error('sandbox_recovery_worker_configuration_required');
 const now=clock();
 if(!Number.isSafeInteger(now)||now<0)throw Error('invalid_sandbox_recovery_clock');
 const token=randomUUID();
 const batch=await claimDue({now,leaseUntil:now+leaseMs,limit:maxBatch,token,maxAttempts});
 if(!Array.isArray(batch)||batch.length>maxBatch||new Set(batch.map(x=>x?.orderId)).size!==batch.length||
   batch.some(x=>x?.token!==token||!uuid.test(x.orderId??'')||
     !Number.isSafeInteger(x.attempt)||x.attempt<1||x.attempt>maxAttempts))
   throw Error('invalid_sandbox_recovery_leases');
 const attempts=[];
 for(const job of batch){
   let disposition,reason;
   try{
     const tracked=await reconcileMissedSandboxNotice(payment,job.orderId);
     switch(tracked.status) {
       case 'confirmed':case 'already_settled':disposition='done';reason=tracked.status;break;
       case 'payment_review':case 'not_eligible':disposition='review';reason=tracked.status;break;
       case 'processing':disposition='retry';reason='provider_unsettled';break;
       default:disposition='review';reason='unexpected_result';
     }
   }catch(e){
     disposition=isBlocked(e)?'review':'retry';
     reason=isBlocked(e)?'binding_not_verified':'provider_or_settlement_unavailable';
   }
   if(disposition==='retry'&&job.attempt===maxAttempts){disposition='review';reason='attempt_limit';}
   const at=clock();
   if(!Number.isSafeInteger(at)||at<now)throw Error('invalid_sandbox_recovery_clock');
   const nextAt=disposition==='retry'?at+15000*2**(job.attempt-1):null;
   const saved=await recordAttempt({orderId:job.orderId,token,disposition,reason,at,nextAt});
   attempts.push(saved===true?disposition:'lease_lost');
 }
 return {status:'checked',attempts};
}
