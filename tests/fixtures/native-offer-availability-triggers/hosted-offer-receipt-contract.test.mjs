import assert from 'node:assert/strict';
import {test} from 'node:test';

// Test-only offer receipt reader; never settles payment or modifies a seat.
const TOKEN=/^[0-9a-f]{64}$/;
const state=(status)=>Object.freeze({status});
async function viewOfferReceipt(entries, lookup) {
 const requested=entries.filter(([key])=>key==='receipt');
 if(requested.length!==1||!TOKEN.test(requested[0][1]??'')||
    entries.some(([key])=>!['receipt','return'].includes(key))||
    entries.filter(([key])=>key==='return').length>1) return state('unavailable');
 let receipt;
 try {receipt=await lookup(requested[0][1]);} catch {return state('unavailable');}
 if(!receipt)return state('unavailable');
 if(receipt.status==='confirmed'&&receipt.rosterCommitted===true&&receipt.paymentVerified===true)return state('confirmed');
 if(receipt.status==='payment_review'&&receipt.paymentVerified===true)return state('paid_needs_review');
 if(receipt.status==='expired'&&receipt.paymentVerified===false)return state('expired_unpaid');
 // A cancel link or pending webhook is not authoritative and must never unlock a hold.
 return state('verifying');
}
const token='f'.repeat(64);
const cases=[
 ['fresh browser redirect is not payment',[['receipt',token],['return','success']],{status:'hold'},'verifying',1],
 ['confirmed wording follows committed roster',[['receipt',token]],{status:'confirmed',rosterCommitted:true,paymentVerified:true,email:'private@example.test'},'confirmed',1],
 ['roster alone cannot mean confirmed',[['receipt',token]],{status:'confirmed',rosterCommitted:true,paymentVerified:false},'verifying',1],
 ['paid alone cannot mean confirmed',[['receipt',token]],{status:'confirmed',rosterCommitted:false},'verifying',1],
 ['paid review explicitly remains unconfirmed',[['receipt',token]],{status:'payment_review',paymentVerified:true},'paid_needs_review',1],
 ['unproven payment review stays pending',[['receipt',token]],{status:'payment_review'},'verifying',1],
 ['expired verified unpaid receipt',[['receipt',token]],{status:'expired',paymentVerified:false},'expired_unpaid',1],
 ['unverified expired payment remains pending',[['receipt',token]],{status:'expired'},'verifying',1],
 ['cancel path cannot end a hold',[['receipt',token],['return','cancel']],{status:'hold'},'verifying',1],
 ['missing receipt is nonrevealing',[['receipt',token]],null,'unavailable',1],
 ['duplicate receipt never hits lookup',[['receipt',token],['receipt',token]],null,'unavailable',0],
 ['provider ID is not an access credential',[['receipt','cs_test_x']],null,'unavailable',0]
];
for(const [name,query,value,status,expectedReads] of cases) test(name,async()=>{
 let reads=0;
 assert.deepEqual(await viewOfferReceipt(query,async()=>{reads++;return value;}),{status});
 assert.equal(reads,expectedReads);
});
test('readback errors reveal no receipt metadata',async()=>{
 assert.deepEqual(await viewOfferReceipt([['receipt',token]],async()=>{throw Error('internal');}),{status:'unavailable'});
});
