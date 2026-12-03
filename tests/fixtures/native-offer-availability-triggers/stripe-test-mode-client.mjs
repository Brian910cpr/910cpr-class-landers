// Opt-in test harness only; this adapter deliberately cannot target live mode.
const API='https://api.stripe.com/v1/checkout/sessions';
const SANDBOX=/^(sk|rk)_test_[a-zA-Z0-9]+$/;
const TEST_SESSION=/^cs_test_[a-zA-Z0-9]+$/;
export function stripeTestModeClient(key,fetcher=fetch){
  if(!SANDBOX.test(key||'')) throw Error('test_key_required');
  const request=async (url,{method='GET',body,idempotencyKey}={})=>{
    const headers={Authorization:'Bearer '+key,'Stripe-Version':'2026-11-18.endive'};
    if(idempotencyKey) headers['Idempotency-Key']=idempotencyKey;
    const response=await fetcher(url,{method,headers,body,redirect:'error',signal:AbortSignal.timeout(15000)});
    if(!response.ok) throw Error('stripe_test_request_failed_'+response.status);
    const data=await response.json();
    if(data?.object!=='checkout.session'||data?.livemode!==false||!TEST_SESSION.test(data.id))
      throw Error('unexpected_stripe_test_response');
    return data;
  };
  const exact=async (id,action='')=>{
    if(!TEST_SESSION.test(id||'')) throw Error('test_checkout_required');
    const result=await request(API+'/'+id+action,{method:action?'POST':'GET'});
    if(result.id!==id) throw Error('stripe_test_checkout_mismatch');
    return result;
  };
  return {
    create:(body,idempotencyKey)=>request(API,{method:'POST',body,idempotencyKey}),
    retrieve:id=>exact(id),
    expire:id=>exact(id,'/expire')
  };
}
