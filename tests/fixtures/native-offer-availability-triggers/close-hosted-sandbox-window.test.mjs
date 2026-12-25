import test from 'node:test';
import assert from 'node:assert/strict';
import {closeHostedSandboxWindow as close} from './close-hosted-sandbox-window.mjs';
const projectId='appgprj_fixture',account='acct_Fixture',endpointId='we_Fixture',origin='https://sandbox.example.chatgpt.site';
const endpointUrl=origin+'/webhooks/stripe/sandbox-delivery';
const scope={projectId,account,endpointId,endpointUrl,livemode:false};
const exact={id:endpointId,url:endpointUrl,enabled_events:['checkout.session.completed'],livemode:false};
test('restore access before disabling only the exact test destination, then verify both',async()=>{
 let privateNow=false,disabled=false;
 const actions=[];
 const out=await close({scope,readSite:async()=>({projectId,origin,ownerPrivate:privateNow}),
  restorePrivate:async arg=>{assert.deepEqual(arg,{projectId});actions.push('private');privateNow=true;},
  readEndpoint:async()=>({...exact,status:disabled?'disabled':'enabled'}),
  disableEndpoint:async arg=>{assert.deepEqual(arg,{account,id:endpointId,livemode:false});actions.push('disable');disabled=true;}
 });
 assert.deepEqual(actions,['private','disable']);
 assert.deepEqual(out,{status:'closed',sitePrivate:true,endpointDisabled:true});
});
test('leave unrelated endpoints untouched and report incomplete verification',async()=>{
 const out=await close({scope,readSite:async()=>({projectId,origin,ownerPrivate:true}),
  restorePrivate:async()=>assert.fail(),readEndpoint:async()=>({...exact,status:'enabled',url:'https://old.example.test'}),
  disableEndpoint:async()=>assert.fail()
 });
 assert.deepEqual(out,{status:'needs_review',sitePrivate:true,endpointDisabled:false});
});
test('a Site error does not prevent cleanup of the otherwise verified endpoint',async()=>{
 let disabled=false;
 const outcome=await close({scope,readSite:async()=>{throw Error('temporary');},restorePrivate:async()=>assert.fail(),
  readEndpoint:async()=>({...exact,status:disabled?'disabled':'enabled'}),disableEndpoint:async()=>{disabled=true;}
 });
 assert.deepEqual(outcome,{status:'needs_review',sitePrivate:false,endpointDisabled:true});
});
