'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {probeWithRecovery}=require('../scripts/publish_public_scheduled_checkout.cjs');
const {canonicalManifest}=require('../docs/assets/live-class-index.js');
const now=Date.parse('2027-01-01T12:00Z');
const sessions=Array.from({length:8},(_,i)=>({
  start_at:new Date(now+(i+1)*86400000).toISOString(),end_at:new Date(now+(i+1)*86400000+7200000).toISOString(),
  canonical_session_id:String(i+1),external_class_id:String(i+1),registration_backend:'landerware',
  registration_status:'open',visibility:'public',session_status:'scheduled',course_name:'AHA BLS Provider Renewal',location_name:'Shipyard'
}));
for(const mode of ['timeout','network','permanent','closed','wrong','rejected','abort']){
 test(mode,async()=>{
  const calls=new Map();
  const request=probeWithRecovery(async(url,init)=>{
    const id=new URL(url).searchParams.get('session');
    const original=calls.get(id);
    if(original){assert.notEqual(init.signal,original);assert.equal(original.retry,undefined);original.retry=true;}
    else calls.set(id,init.signal);
    if(id!=='8'){
      if(mode==='abort')throw new DOMException('cancelled','AbortError');
      if(mode==='rejected')return {ok:false,status:500};
      if(mode==='permanent'||!original)throw mode==='network'?new TypeError('fetch failed'):new DOMException('timeout','TimeoutError');
    }
    return {ok:true,json:async()=>({ok:true,selection:{session:id!=='8'&&mode==='wrong'?'99':id},profile:{schemaVersion:'native-checkout.form.v1',baseCents:7500},session:{startsAt:sessions[+id-1].start_at,remainingSeats:id!=='8'&&mode==='closed'?0:4}})};
  });
  const result=await canonicalManifest({schema_version:'910cpr-canonical-scheduling-demand.v1',generated_at:new Date(now).toISOString(),sessions},request,now);
  assert.equal(result.classes.length,8);
  assert.equal(result.classes.filter(x=>x.bookingUrl).length,['network','timeout'].includes(mode)?8:1);
  assert.equal([...calls.values()].filter(x=>x.retry).length,['abort','rejected'].includes(mode)?0:7);
 });
}
