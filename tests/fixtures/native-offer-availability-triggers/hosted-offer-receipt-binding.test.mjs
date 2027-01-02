// Isolated read model only. No public endpoint or production table.
import assert from 'node:assert/strict';
import {test} from 'node:test';
async function readBoundReceipt({digest, checkout, now}, lookup) {
  if(!/^[a-f0-9]{64}$/.test(digest??'')||
     !/^cs_test_[a-zA-Z0-9]+$/.test(checkout??'')||!Number.isSafeInteger(now))
    return null;
  const row=await lookup(digest);
  if(!row||row.mode!=='test'||row.checkout!==checkout||
     !Number.isSafeInteger(row.expiresAt)||row.expiresAt<=now)
    return null;
  return {status:row.status,rosterCommitted:row.rosterCommitted===true,
    paymentVerified:row.paymentVerified===true?true:row.paymentVerified===false?false:undefined};
}
const digest='a'.repeat(64);
const checkout='cs_test_123';
const row={mode:'test',checkout,expiresAt:100,status:'confirmed',rosterCommitted:true,paymentVerified:true,email:'private@example.test'};
const trial={digest,checkout,now:50};
test('only a matching nonexpired test receipt reveals low-risk committed status',async()=>{
 let seen;
 assert.deepEqual(await readBoundReceipt(trial,async id=>{seen=id;return row;}),{status:'confirmed',rosterCommitted:true,paymentVerified:true});
 assert.equal(seen,digest);
 for(const change of [{mode:'live'},{checkout:'cs_test_mismatch'},{expiresAt:50},{expiresAt:49}])
  assert.equal(await readBoundReceipt(trial,async()=>({...row,...change})),null);
});
test('malformed input and live checkout IDs never call storage',async()=>{
 for(const change of [{checkout:'cs_live_123'},{digest:'cs_test_123'},{now:NaN}])
  assert.equal(await readBoundReceipt({...trial,...change},async()=>assert.fail('unexpected storage access')),null);
});
test('missing or unverified payment status is never fabricated',async()=>{
 assert.equal(await readBoundReceipt(trial,async()=>null),null);
 assert.equal((await readBoundReceipt(trial,async()=>({...row,paymentVerified:undefined}))).paymentVerified,undefined);
});
