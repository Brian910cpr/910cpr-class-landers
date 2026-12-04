import test from 'node:test';
import a from 'node:assert/strict';
import {makeSandboxPromoResolver} from './sandbox-promo-resolver.mjs';
const profile='hs-total',currency='usd';
const grant={kind:'retail-promo',active:true,id:'fixture-promo',revision:'v1',profile,currency,startsMs:100,endsMs:200,method:'fixed',value:500,studentIndexes:[0],privateNote:'not returned'};
const secret=Buffer.alloc(32,4);
test('case and surrounding whitespace yield the same scoped keyed lookup; no raw code retained',async()=>{
 const seen=[];const resolve=makeSandboxPromoResolver({secret,lookup:async x=>{seen.push(x);return grant},now:()=>150});
 const r=await resolve('  alpha-10 ',{profile,currency});await resolve('ALPHA-10',{profile,currency});
 a.equal(seen[0],seen[1]);a.match(seen[0],/^[0-9a-f]{64}$/);a.equal(r.id,grant.id);a.equal(r.privateNote,undefined);a.equal(r.fingerprint,undefined);
});
test('wrong offer, expired, inactive, company, and missing grant all have the same rejection',async()=>{
 for(const record of [{...grant,profile:'bls'},{...grant,endsMs:150},{...grant,active:false},{...grant,kind:'company'},null]){
 const resolve=makeSandboxPromoResolver({secret,lookup:async()=>record,now:()=>150});await a.rejects(resolve('ALPHA-10',{profile,currency}),{message:'promo_not_eligible'});}
});
test('rejects non-ASCII and oversize inputs before lookup; masks store errors',async()=>{
 let hits=0;const resolve=makeSandboxPromoResolver({secret,lookup:async()=>{hits++;throw Error('private info')},now:()=>150});
 for(const code of ['ＡLPHA-10','x'.repeat(97)]) await a.rejects(resolve(code,{profile,currency}),{message:'promo_not_eligible'});
 a.equal(hits,0);await a.rejects(resolve('ALPHA-10',{profile,currency}),{message:'promo_resolver_unavailable'});a.equal(hits,1);
});
