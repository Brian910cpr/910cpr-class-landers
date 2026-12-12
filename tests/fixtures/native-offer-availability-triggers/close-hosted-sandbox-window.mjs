// Test-only teardown. The caller must bind these adapters to the same isolated
// Site and Stripe account recorded when the temporary receiver was enabled.
export async function closeHostedSandboxWindow({scope,restorePrivate,readSite,readEndpoint,disableEndpoint}={}) {
 if(scope?.livemode!==false||!/^appgprj_[a-z0-9]+$/.test(scope.projectId??'')||
    !/^acct_[A-Za-z0-9]+$/.test(scope.account??'')||!/^we_[A-Za-z0-9]+$/.test(scope.endpointId??'')||
    [restorePrivate,readSite,readEndpoint,disableEndpoint].some(fn=>typeof fn!=='function'))
   throw Error('sandbox_teardown_scope_required');
 let target;
 try{target=new URL(scope.endpointUrl);}catch{throw Error('sandbox_teardown_scope_required');}
 if(target.href!==scope.endpointUrl||target.protocol!=='https:'||!target.hostname.endsWith('.chatgpt.site')||
    target.pathname!=='/webhooks/stripe/sandbox-delivery'||target.username||target.password||
    target.port||target.search||target.hash)
   throw Error('sandbox_teardown_scope_required');
 const siteMatches=s=>s?.projectId===scope.projectId&&s.origin===target.origin;
 const endpointMatches=e=>e?.id===scope.endpointId&&e.url===target.href&&e.livemode===false&&
   Array.isArray(e.enabled_events)&&e.enabled_events.length===1&&e.enabled_events[0]==='checkout.session.completed';
 const siteArg={projectId:scope.projectId};
 const endpointArg={account:scope.account,id:scope.endpointId,livemode:false};
 let sitePrivate=false, endpointDisabled=false;
 // Close site access first, but still attempt to disable a verified endpoint
 // if Site readback is temporarily unavailable. Never touch a guessed endpoint.
 try{
  const before=await readSite(siteArg);
  if(siteMatches(before)){
   if(!before.ownerPrivate)await restorePrivate(siteArg);
   const after=await readSite(siteArg);
   sitePrivate=siteMatches(after)&&after.ownerPrivate===true;
  }
 }catch{}
 try{
  const before=await readEndpoint(endpointArg);
  if(endpointMatches(before)&&['enabled','disabled'].includes(before.status)){
   if(before.status==='enabled')await disableEndpoint(endpointArg);
   const after=await readEndpoint(endpointArg);
   endpointDisabled=endpointMatches(after)&&after.status==='disabled';
  }
 }catch{}
 return {status:sitePrivate&&endpointDisabled?'closed':'needs_review',sitePrivate,endpointDisabled};
}
