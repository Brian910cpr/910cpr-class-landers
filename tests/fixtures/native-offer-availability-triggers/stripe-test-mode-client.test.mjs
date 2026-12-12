import {test} from 'node:test';
import assert from 'node:assert/strict';
import {stripeTestModeClient} from './stripe-test-mode-client.mjs';
const good={object:'checkout.session',id:'cs_test_example',livemode:false};
test('test mode guard rejects production keys and live IDs before traffic',async()=>{
  let hits=0;
  const fetcher=async()=>{hits++;};
  assert.throws(()=>stripeTestModeClient('sk_live_example',fetcher),/test_key_required/);
  const client=stripeTestModeClient('rk_test_example',fetcher);
  await assert.rejects(client.retrieve('cs_live_example'),/test_checkout_required/);
  await assert.rejects(client.expire('cs_test_x/../customers'),/test_checkout_required/);
  assert.equal(hits,0);
});
test('test client follows no redirects and rejects mismatched or live response evidence',async()=>{
  let result={...good};
  const client=stripeTestModeClient('rk_test_example',async(url,opt)=>{
    assert.equal(url,'https://api.stripe.com/v1/checkout/sessions/cs_test_example');
    assert.equal(opt.redirect,'error');
    return {ok:true,json:async()=>result};
  });
  assert.deepEqual(await client.retrieve(good.id),good);
  result={...good,livemode:true};
  await assert.rejects(client.retrieve(good.id),/unexpected_stripe_test_response/);
  result={...good,id:'cs_test_other'};
  await assert.rejects(client.retrieve(good.id),/stripe_test_checkout_mismatch/);
});

test('exact same-account test intent retrieval is read-only and redacts provider credentials',async()=>{
 const calls=[];
 const intent={id:'pi_CanceledTrial',object:'payment_intent',status:'canceled',livemode:false,
   amount:9500,currency:'usd',amount_received:0,amount_capturable:0};
 const client=stripeTestModeClient('rk_test_example',async(url,opt)=>{
   calls.push(url);
   assert.equal(opt.method,'GET');
   assert.equal(opt.redirect,'error');
   assert.equal(opt.headers['Stripe-Account'],undefined);
   return {ok:true,json:async()=>url.endsWith('/account')?{object:'account',id:'acct_TestFixture'}:{...intent,client_secret:'never-return',customer:'never-return'}};
 });
 await assert.rejects(client.retrieveIntentForAccount('pi_x/../customers','acct_TestFixture'),/test_payment_intent_required/);
 assert.deepEqual(calls,[]);
 await assert.rejects(client.retrieveIntentForAccount(intent.id,'acct_Other'),/stripe_test_account_mismatch/);
 assert.deepEqual(calls,['https://api.stripe.com/v1/account']);
 assert.deepEqual(await client.retrieveIntentForAccount(intent.id,'acct_TestFixture'),intent);
 assert.equal(calls.at(-1),'https://api.stripe.com/v1/payment_intents/pi_CanceledTrial');
});
test('live-mode and mismatched PaymentIntent responses are rejected',async()=>{
 for(const response of [{id:'pi_Exact',livemode:true},{id:'pi_Other',livemode:false}]){
  const client=stripeTestModeClient('rk_test_example',async url=>({ok:true,
    json:async()=>url.endsWith('/account')?{object:'account',id:'acct_TestFixture'}:{object:'payment_intent',...response}}));
  await assert.rejects(client.retrieveIntentForAccount('pi_Exact','acct_TestFixture'),/unexpected_stripe_test_intent_response/);
 }
});
