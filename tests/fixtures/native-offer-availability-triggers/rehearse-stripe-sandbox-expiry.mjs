// Explicit opt-in. Creates and expires one TEST Checkout Session, never pays
// it, does not use any 910CPR customer data, and does not touch a live calendar.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {stripeTestModeClient} from './stripe-test-mode-client.mjs';
import {beginOfferPayment} from './offer-payment-bridge.mjs';
import {reconcileDueHold} from './reconcile-due-hold.mjs';
const key=process.env.LW_STRIPE_SANDBOX_KEY;
const account=process.env.LW_STRIPE_SANDBOX_ACCOUNT;
test('actual Stripe sandbox: exact checkout opens, recovers and expires without payment',
  {skip:!key,timeout:60000},async()=>{
    const stripe=stripeTestModeClient(key);
    const hold={id:randomUUID(),state:'held',currency:'usd',final_cents:9500,checkout_id:null};
    const payment={
      stripe,siteOrigin:'https://example.com',
      beginCreation:async id=>{assert.equal(id,hold.id);return {...hold};},
      bindCheckout:async(id,checkoutId)=>{
        if(id!==hold.id||(hold.checkout_id&&hold.checkout_id!==checkoutId))return false;
        hold.checkout_id=checkoutId;
        return true;
      }
    };
    try{
      const first=await beginOfferPayment(hold.id,payment);
      assert.equal(new URL(first.checkoutUrl).origin,'https://checkout.stripe.com');
      assert.match(hold.checkout_id,/^cs_test_/);
      assert.deepEqual(await beginOfferPayment(hold.id,payment),first);
      const order={id:hold.id,checkoutId:hold.checkout_id,amount:hold.final_cents,livemode:false,
        currency:'usd',status:'held',claimToken:'isolated-test-only',
        holdExpiresAt:new Date(Date.now()-1000).toISOString()};
      let releaseCount=0;
      const outcome=await reconcileDueHold(order,{
        now:Date.now(),getCheckout:stripe.retrieve,expireCheckout:stripe.expire,
        ...(account ? {getPaymentIntent:id=>stripe.retrieveIntentForAccount(id,account)} : {}),
        finalizePaid:()=>{throw Error('test_should_never_pay');},
        releaseUnpaid:async(o,checkout)=>{
          assert.equal(o.id,hold.id);
          assert.equal(checkout.livemode,false);
          assert.equal(checkout.status,'expired');
          assert.equal(checkout.payment_status,'unpaid');
          releaseCount++;
          return true;
        }
      });
      assert.equal(outcome,'released');
      assert.equal(releaseCount,1);
    }finally{
      // No second provider mutation if the verified closure already happened.
      if(hold.checkout_id){
        const current=await stripe.retrieve(hold.checkout_id);
        if(current.status==='open'&&current.payment_status==='unpaid')await stripe.expire(current.id);
      }
    }
  });
