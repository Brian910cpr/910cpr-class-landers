// Private fixture. No public endpoint or storage adapter. The lookup receives
// only a keyed fingerprint; the resolved record must still be consumed in the
// same transaction as the hold, and the public adapter must rate limit attempts.
import {createHmac} from 'node:crypto';

export function makeSandboxPromoResolver({secret,lookup,now}) {
 if(!Buffer.isBuffer(secret)||secret.byteLength<32||
    typeof lookup!=='function'||typeof now!=='function') throw Error('promo_resolver_unavailable');
 const key=Buffer.from(secret);
 const denied=()=>{throw Error('promo_not_eligible');};
 return async function resolve(code,{profile,currency}={}) {
   if(typeof code!=='string'||code.length>96||
      typeof profile!=='string'||!/^[A-Za-z0-9_-]{1,100}$/.test(profile)||currency!=='usd') denied();
   const trimmed=code.trim();
   if(!/^[A-Za-z0-9][A-Za-z0-9-]{3,39}$/.test(trimmed)) denied();
   const fingerprint=createHmac('sha256',key).update('landerware:retail-promo:v1\0').update(trimmed.toUpperCase()).digest('hex');
   let grant;
   try{grant=await lookup(fingerprint);}catch{throw Error('promo_resolver_unavailable');}
   const ms=now();
   if(!Number.isSafeInteger(ms)||grant?.kind!=='retail-promo'||grant.active!==true||
      grant.profile!==profile||grant.currency!==currency||
      !Number.isSafeInteger(grant.startsMs)||!Number.isSafeInteger(grant.endsMs)||
      ms<grant.startsMs||ms>=grant.endsMs) denied();
   const {id,revision,kind,active,startsMs,endsMs,method,value,studentIndexes}=grant;
   return {id,revision,kind,active,profile,currency,startsMs,endsMs,method,value,studentIndexes};
 };
}
