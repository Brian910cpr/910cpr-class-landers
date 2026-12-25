import {stripeTestCliProvider} from './stripe-test-cli-provider.mjs';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {resolve} from 'node:path';
const exec=resolve('test-only-cli'),home=resolve('test-only-home'),key='calendar-offer:aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const params=new URLSearchParams({mode:'payment'});
function fixture(account='acct_sandbox1',mode=false,result={livemode:false,id:'cs_test_safe1'}){
 const calls=[];
 const runner=async (binary,args,options)=>{
   assert.equal(binary,exec); assert.equal(options.env.HOME,home);
   assert.equal(options.env.STRIPE_API_KEY,undefined); assert.ok(!args.includes('--live'));
   calls.push(args);
   return {stdout:JSON.stringify(args[1]==='/v1/account'?{object:'account',id:account}:args[1]==='/v1/balance'?{object:'balance',livemode:mode}:result)};
 };
 return {calls,provider:stripeTestCliProvider(exec,home,runner,'acct_sandbox1')};
}
test('wrong sandbox blocks checkout before any write',async()=>{const {calls,provider}=fixture('acct_wrong');await assert.rejects(provider.create(params,key),/sandbox_account_mismatch/);assert.deepEqual(calls,[['get','/v1/account']]);});
test('live or unknown mode blocks checkout before any write',async()=>{for(const mode of [true,null]){const {calls,provider}=fixture('acct_sandbox1',mode);await assert.rejects(provider.create(params,key),/sandbox_mode_not_verified/);assert.equal(calls.length,2);}});
test('exact account in test mode permits only the CLI test checkout',async()=>{const {calls,provider}=fixture();assert.equal((await provider.create(params,key)).id,'cs_test_safe1');assert.deepEqual(calls[2].slice(0,3),['checkout','sessions','create']);});
test('bad and mismatched checkout ids cannot be accepted',async()=>{const {provider,calls}=fixture();assert.throws(()=>provider.retrieve('cs_live_unsafe'),/sandbox_id_required/);assert.equal(calls.length,0);await assert.rejects(provider.retrieve('cs_test_other'),/sandbox_id_mismatch/);});
test('no pin means no runner',()=>assert.throws(()=>stripeTestCliProvider(exec,home,undefined,''),/verified_sandbox_account_required/));
