// Disposable fixture: a seat-hold timeout alone cannot release a digital code
// while an exact Stripe Checkout Session may still collect money.
import assert from 'node:assert/strict';
import test from 'node:test';

function canReleaseReservedCode(hold, evidence, now) {
  if (!hold || !Number.isFinite(now) ||
      !Number.isFinite(hold.expiresAtMs) || now < hold.expiresAtMs ||
      !['held','checkout_open','expired','cancelled'].includes(hold.status) ||
      hold.paymentObserved !== false || hold.registrationExists !== false ||
      hold.fulfilled !== false || hold.paymentMayRequireReview !== false) return false;
  // This branch requires a durable lock that excludes concurrent intent
  // creation, no authorized provider call before it, and no external binding.
  if (hold.createStarted === false && hold.checkoutId === null) return evidence == null;
  if (hold.createStarted !== true || typeof hold.checkoutId !== 'string' || !hold.checkoutId)
    return false; // timeout between provider creation and durable bind
  // Evidence originates in the private provider read, never the return URL or
  // a browser. A complete-but-unpaid session is not definitive closure.
  return Boolean(evidence?.verified === true && evidence.account === hold.account &&
    evidence.livemode === hold.livemode && evidence.id === hold.checkoutId &&
    evidence.orderId === hold.orderId && evidence.amountCents === hold.finalCents &&
    evidence.currency === hold.currency && evidence.status === 'expired' &&
    evidence.paymentStatus === 'unpaid' && evidence.paymentIntentId === null);
}
const time=172000;
const bound={status:'checkout_open',expiresAtMs:time,registrationExists:false,fulfilled:false,
  paymentObserved:false,paymentMayRequireReview:false,createStarted:true,checkoutId:'cs_test_test',
  account:'sandbox-account',livemode:false,orderId:'fixture-order',finalCents:9500,currency:'usd'};
const closed={verified:true,account:bound.account,livemode:false,id:bound.checkoutId,orderId:bound.orderId,
  amountCents:9500,currency:'usd',status:'expired',paymentStatus:'unpaid',paymentIntentId:null};
test('before expiry keep reservation even with closed provider evidence',()=>{
  assert.equal(canReleaseReservedCode(bound,closed,time-1),false);
});
test('old held order may release only if checkout never started',()=>{
  assert.equal(canReleaseReservedCode({...bound,createStarted:false,checkoutId:null},null,time),true);
  assert.equal(canReleaseReservedCode({...bound,checkoutId:null},null,time),false);
});
test('only exact bound and confirmed expired unpaid Checkout can release',()=>{
  assert.equal(canReleaseReservedCode(bound,closed,time),true);
  for(const patch of [{verified:false},{account:'wrong'},{livemode:true},{id:'wrong'},{orderId:'wrong'},
    {amountCents:1},{currency:'cad'},{status:'open'},{status:'complete'},{paymentStatus:'paid'},
    {paymentIntentId:'pi_pending_review'}])
      assert.equal(canReleaseReservedCode(bound,{...closed,...patch},time),false);
  assert.equal(canReleaseReservedCode(bound,null,time),false);
});
test('observed or ambiguous paid orders never return code to stock',()=>{
  for(const patch of [{paymentObserved:true},{paymentMayRequireReview:true},{registrationExists:true},
    {fulfilled:true},{status:'paid'},{status:'refunded'}])
      assert.equal(canReleaseReservedCode({...bound,...patch},closed,time),false);
});
