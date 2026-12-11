// Opt-in test harness only; this adapter deliberately cannot target live mode.
const API='https://api.stripe.com/v1/checkout/sessions';
const INTENTS_API='https://api.stripe.com/v1/payment_intents';
const TEST_INTENT=/^pi_[a-zA-Z0-9_]{1,240}$/;
const ACCOUNT_API='https://api.stripe.com/v1/account';
const SANDBOX=/^(sk|rk)_test_[a-zA-Z0-9]+$/;
const TEST_SESSION=/^cs_test_[a-zA-Z0-9]+$/;
const ACCOUNT=/^acct_[a-zA-Z0-9]{1,120}$/;
export function stripeTestModeClient(key,fetcher=fetch){
  if(!SANDBOX.test(key||'')) throw Error('test_key_required');
  const request=async (url,{method='GET',body,idempotencyKey}={})=>{
    const headers={Authorization:'Bearer '+key,'Stripe-Version':'2026-11-18.endive'};
    if(idempotencyKey) headers['Idempotency-Key']=idempotencyKey;
    const response=await fetcher(url,{method,headers,body,redirect:'error',signal:AbortSignal.timeout(15000)});
    if(!response.ok) throw Error('stripe_test_request_failed_'+response.status);
    return response.json();
  };
  const checkout=async (...args)=>{
    const data=await request(...args);
    if(data?.object!=='checkout.session'||data?.livemode!==false||!TEST_SESSION.test(data.id))
      throw Error('unexpected_stripe_test_response');
    return data;
  };
  const exact=async (id,action='')=>{
    if(!TEST_SESSION.test(id||'')) throw Error('test_checkout_required');
    const result=await checkout(API+'/'+id+action,{method:action?'POST':'GET'});
    if(result.id!==id) throw Error('stripe_test_checkout_mismatch');
    return result;
  };
  const verifyAccount=async expected=>{
    if(!ACCOUNT.test(expected||'')) throw Error('test_account_required');
    const account=await request(ACCOUNT_API);
    if(account?.object!=='account'||account?.id!==expected) throw Error('stripe_test_account_mismatch');
    return account;
  };
  return {
    create:(body,idempotencyKey)=>checkout(API,{method:'POST',body,idempotencyKey}),
    retrieve:id=>exact(id),
    retrieveForAccount:async (id,expected)=>{
      if(!TEST_SESSION.test(id||'')) throw Error('test_checkout_required');
      const account=await verifyAccount(expected);
      // No Stripe-Account override. Both reads use the same direct-account key.
      const s=await exact(id);
      // Return only fields consumed by offer settlement, not customer details.
      const {object,mode,status,payment_status,livemode,client_reference_id,amount_total,currency,payment_intent}=s;
      return {account:account.id,session:{id:s.id,object,mode,status,payment_status,livemode,client_reference_id,
        amount_total,currency,payment_intent,metadata:{landerware_order_id:s.metadata?.landerware_order_id,
          landerware_offer_order_id:s.metadata?.landerware_offer_order_id}}};
    },
    retrieveIntentForAccount:async (id,expected)=>{
      if(typeof id!=='string'||!TEST_INTENT.test(id)) throw Error('test_payment_intent_required');
      await verifyAccount(expected);
      const i=await request(INTENTS_API+'/'+id);
      if(i?.id!==id||i.object!=='payment_intent'||i.livemode!==false)
        throw Error('unexpected_stripe_test_intent_response');
      // Exclude client_secret, customer, charge and payment method details.
      const {object,status,livemode,amount,currency,amount_received,amount_capturable}=i;
      return {id,object,status,livemode,amount,currency,amount_received,amount_capturable};
    },
    expire:id=>exact(id,'/expire')
  };
}
