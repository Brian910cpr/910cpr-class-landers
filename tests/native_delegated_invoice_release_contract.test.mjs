import test from 'node:test';
import assert from 'node:assert/strict';

// Executable design contract. Synthetic state only; does not start checkout,
// create an invoice, send email, or substitute for signed Stripe Sandbox tests.
const DAY=86400000, t=Date.parse('2027-01-05T12:00:00Z');
const admit=(x)=>x.enabled===true && x.organizerVerified===true && x.payerAuthorized===true &&
  x.payerIsDifferent===true && x.company!==true && x.promo!==true && x.startsAt>x.now+DAY;
const binding={invoiceId:'in_synthetic',providerAccount:'acct_controlled',live:false,currency:'usd',
  total:15000,customerId:'cus_synthetic',orderId:'order_synthetic'};
const exact=(a,b)=>Object.keys(binding).every(k=>a[k]===b[k]);
const seal=(current,update)=>current&&!exact(current,update)?null:current??update;
const applySend=(state,event)=>{
  if(!event.verified || !exact(state.binding,event) || !Number.isFinite(event.sentAt)) return state;
  if(Number.isFinite(state.sentAt)) return state;
  if(!state.holdStillOwned || event.sentAt>=state.pendingExpiry || state.startsAt<=event.sentAt+DAY)
    return {...state,review:true}; // No reopening from asynchronous evidence alone.
  return {...state,sentAt:event.sentAt,expiresAt:event.sentAt+DAY};
};
const settle=(state,e,now)=>{
  if(!e.signatureVerified || !e.providerPaymentSettled || !e.providerEventBound || e.invoiceStatus!=='paid'
      || !exact(state.binding,e) || e.paidCents!==state.binding.total || e.credited || e.outOfBand)
    return {state:state.state,writes:0,confirmations:0};
  if(state.state==='paid'||state.state==='refunded') return {state:state.state,writes:0,confirmations:0};
  const ownHold=state.holdStillOwned && now<state.expiresAt ? state.wanted : 0;
  if(!Number.isSafeInteger(state.remaining) || !state.open || now>=state.startsAt ||
    state.remaining+ownHold<state.wanted || !state.inventory || state.duplicate)
    return {state:'payment_review',writes:0,confirmations:0};
  return {state:'paid',writes:state.wanted,confirmations:state.wanted};
};
const request={enabled:true,organizerVerified:true,payerAuthorized:true,payerIsDifferent:true,company:false,promo:false,now:t,startsAt:t+2*DAY};
test('invoice mode default-off; self-pay otherwise remains untouched',()=>assert.equal(admit({...request,enabled:false}),false));
test('verified, authorized organizer may enter delegated billing',()=>assert.equal(admit(request),true));
for(const [key,value] of Object.entries({organizerVerified:false,payerAuthorized:false,payerIsDifferent:false,company:true,promo:true,startsAt:t+DAY}))
  test('reject incompatible '+key,()=>assert.equal(admit({...request,[key]:value}),false));
test('invoice ID/payer/amount/account cannot be rebound',()=>{
  assert.equal(seal(null,binding),binding);
  for(const [k,v] of Object.entries({invoiceId:'in_other',customerId:'cus_other',total:1,providerAccount:'acct_other',live:true}))
    assert.equal(seal(binding,{...binding,[k]:v}),null);
});
const pending={binding,pendingExpiry:t+1800000,startsAt:t+2*DAY,holdStillOwned:true};
const sent={...binding,verified:true,sentAt:t+5000};
test('hold begins at first verified send, not draft creation or retry',()=>{
  const first=applySend(pending,sent);
  assert.equal(first.expiresAt,sent.sentAt+DAY);
  assert.equal(applySend(first,{...sent,sentAt:t+6000}),first);
});
test('unverified/ambiguous send does not grant a 24-hour hold',()=>{
  assert.equal(applySend(pending,{...sent,verified:false}),pending);
  assert.equal(applySend(pending,{...sent,invoiceId:'in_other'}),pending);
});
test('expired pending hold needs review, not resurrection from send evidence',()=>{
  assert.equal(applySend({...pending,holdStillOwned:false},sent).review,true);
  assert.equal(applySend(pending,{...sent,sentAt:pending.pendingExpiry}).review,true);
});
const state={...applySend(pending,sent),state:'held',wanted:2,remaining:0,open:true,inventory:true};
const paid={...binding,signatureVerified:true,providerEventBound:true,providerPaymentSettled:true,invoiceStatus:'paid',paidCents:binding.total};
test('on-time payment uses only own still-valid hold, and replay writes nothing',()=>{
  assert.deepEqual(settle(state,paid,t+1),{state:'paid',writes:2,confirmations:2});
  assert.deepEqual(settle({...state,state:'paid'},paid,t+1),{state:'paid',writes:0,confirmations:0});
});
test('after expiry requires fresh seats, closure, identities and inventory',()=>{
  const now=state.expiresAt;
  assert.deepEqual(settle(state,paid,now),{state:'payment_review',writes:0,confirmations:0});
  const fresh={...state,remaining:2};
  assert.equal(settle(fresh,paid,now).writes,2);
  for(const patch of [{open:false},{inventory:false},{duplicate:true},{startsAt:now}])
    assert.deepEqual(settle({...fresh,...patch},paid,now),{state:'payment_review',writes:0,confirmations:0});
});
for(const [key,value] of Object.entries({signatureVerified:false,providerEventBound:false,providerPaymentSettled:false,invoiceId:'in_other',
  live:true,providerAccount:'acct_other',currency:'eur',paidCents:1000,invoiceStatus:'open',credited:true,outOfBand:true}))
  test('tender rejects '+key,()=>assert.deepEqual(settle(state,{...paid,[key]:value},t),{state:'held',writes:0,confirmations:0}));
