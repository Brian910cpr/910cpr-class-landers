// Staging-only recovery for a timed-out Stripe create whose response was
// lost. Never create, expire, settle, or release a hold here. The private
// caller must verify the Stripe account and enforce the claim at attachment.
const uuid=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const checkout=/^cs_test_[A-Za-z0-9]+$/;
const limit=25;
export async function recoverSandboxCheckoutBinding(order,{account,now,list,attachAndRead}={}){
 const begun=Date.parse(order?.createStartedAt),expires=Date.parse(order?.holdExpiresAt);
 if(!order||!uuid.test(order.id??'')||!uuid.test(order.claimToken??'')||order.checkoutId!=null||
    order.status!=='held'||order.livemode!==false||
    !/^acct_[A-Za-z0-9]+$/.test(account??'')||order.account!==account||
    order.currency!=='usd'||!Number.isSafeInteger(order.amount)||order.amount<1||
    !Number.isSafeInteger(now)||!Number.isFinite(begun)||!Number.isFinite(expires)||
    begun>=expires||expires>now||now-begun>86400000||
    typeof list!=='function'||typeof attachAndRead!=='function')return 'not_eligible';
 // Stripe creation times are seconds. An incomplete page is not evidence
 // there is only one match or that any hold can be reopened.
 const created={gte:Math.floor(begun/1000),lte:Math.floor(now/1000)};
 let results;
 try{results=await list({account,livemode:false,created,limit});}catch{return 'retry';}
 if(results?.object!=='list'||results.has_more!==false||!Array.isArray(results.data)||
    results.data.length>limit)return 'review';
 const candidates=results.data.filter(s=>s?.client_reference_id===order.id||
    s?.metadata?.landerware_order_id===order.id||s?.metadata?.landerware_offer_order_id===order.id);
 if(!candidates.length)return 'wait';
 if(candidates.length!==1)return 'review';
 const p=candidates[0];
 const settleable=(p.status==='open'||p.status==='expired')&&p.payment_status==='unpaid'||
    p.status==='complete'&&p.payment_status==='paid'&&/^pi_[A-Za-z0-9]+$/.test(p.payment_intent??'');
 if(p.object!=='checkout.session'||p.livemode!==false||!checkout.test(p.id??'')||p.mode!=='payment'||
    p.client_reference_id!==order.id||p.metadata?.landerware_order_id!==order.id||
    p.metadata?.landerware_offer_order_id!==order.id||p.amount_total!==order.amount||
    p.currency!==order.currency||!Number.isSafeInteger(p.created)||p.created<created.gte||
    p.created>created.lte||!settleable)return 'review';
 const saved=await attachAndRead({orderId:order.id,token:order.claimToken,checkoutId:p.id});
 return saved?.orderId===order.id&&saved?.checkoutId===p.id?'bound_for_reconciliation':'retry';
}
