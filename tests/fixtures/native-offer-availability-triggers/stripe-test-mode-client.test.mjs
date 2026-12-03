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
