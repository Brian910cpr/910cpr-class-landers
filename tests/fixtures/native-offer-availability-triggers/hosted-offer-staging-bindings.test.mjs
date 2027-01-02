import test from 'node:test';
import assert from 'node:assert/strict';
import {createStagingOfferHandler} from './hosted-offer-staging-bindings.mjs';

const id='12345678-a123-4567-b123-0123456789ab', sid='cs_test_Fixture123', account='acct_SandboxFixture';
const proof={id:sid,object:'checkout.session',mode:'payment',status:'complete',payment_status:'paid',
  livemode:false,client_reference_id:id,amount_total:9500,currency:'usd',payment_intent:'pi_Fixture123',
  metadata:{landerware_order_id:id,landerware_offer_order_id:id}};
const event={type:'checkout.session.completed',livemode:false,data:{object:proof}};
const key=['rk','test','fixture'].join('_');
function fixture({accountId=account,session=proof,receipt={status:'paid',classSessionId:id}}={}) {
  const calls=[];
  const config={enabled:true,stripeAccount:account,sandboxKey:key,
    fetcher:async (url,opt)=>{
      assert.equal(opt.method,'GET'); assert.equal(opt.redirect,'error');
      assert.equal(opt.headers.Authorization,'Bearer '+key); assert.equal(opt.headers['Stripe-Account'],undefined);
      calls.push(new URL(url).pathname);
      const data=url.endsWith('/account')?{id:accountId,object:'account'}:session;
      return {ok:true,json:async()=>data};
    },
    query:async (sql,p)=>{
      assert.equal(p[0],id);
      if(sql.includes('apply_offer_paid')){
        calls.push('apply');
        assert.equal(JSON.parse(p[1]).payment_intent,proof.payment_intent);
        assert.equal(JSON.parse(p[1]).customer_details,undefined);
        return {rows:[{receipt}]};
      }
      calls.push('hold');
      assert.match(sql,/where id = \$1::uuid/);
      return {rows:[{id,checkout_id:sid,state:'held',final_cents:9500,currency:'usd',quantity:1,
        snapshot:{course_id:'23dfcfa7-4224-46ed-8d45-64d43d5425db'}}]};
    }};
  return {config,calls};
}
test('checks direct Stripe account and exact session before private hold and paid commit',async()=>{
  const {config,calls}=fixture({session:{...proof,customer_details:{email:'synthetic@example.test'}}});
  assert.equal((await createStagingOfferHandler(config)(event)).body.status,'confirmed');
  assert.deepEqual(calls,['/v1/account','/v1/checkout/sessions/'+sid,'hold','apply']);
});
test('unauthorized account and wrong provider session never reach storage',async()=>{
  const wrongAccount=fixture({accountId:'acct_Wrong'});
  assert.equal((await createStagingOfferHandler(wrongAccount.config)(event)).status,503);
  assert.deepEqual(wrongAccount.calls,['/v1/account']);
  const wrongSession=fixture({session:{...proof,id:'cs_test_Other'}});
  assert.equal((await createStagingOfferHandler(wrongSession.config)(event)).status,503);
  assert.deepEqual(wrongSession.calls,['/v1/account','/v1/checkout/sessions/'+sid]);
});
test('missing settlement receipt retries instead of telling Stripe payment was processed',async()=>{
  const {config}=fixture({receipt:null});
  assert.equal((await createStagingOfferHandler(config)(event)).status,503);
});
test('disabled and non-sandbox configurations do not touch Stripe or database',async()=>{
  const {config,calls}=fixture();
  for (const overrides of [{enabled:false},{sandboxKey:['rk','live','fixture'].join('_')}])
    assert.equal((await createStagingOfferHandler({...config,...overrides})(event)).status,503);
  assert.deepEqual(calls,[]);
});
