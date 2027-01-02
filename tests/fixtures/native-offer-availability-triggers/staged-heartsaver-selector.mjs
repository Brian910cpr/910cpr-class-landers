// Staging-only course calendar adapter. The existing family selector remains
// the source of seated, skills and request actions until a pilot is approved.
const idPattern=/^lw-offer-v2-[0-9a-f]{64}$/;
const stamp=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const ms=x=>typeof x==='string'&&stamp.test(x)?Date.parse(x):NaN;
const pilotCourse='209809';
const pilotPrice=9500;
const stale={mode:'schedule-view',href:'',notice:'This time is no longer verified for online registration.'};
function exact(a,b){
 const start=ms(a?.startsAt),end=ms(a?.endsAt);
 return a?.offerId===b?.offerId&&a?.courseId===pilotCourse&&b?.courseId===pilotCourse&&
   Number.isFinite(start)&&Number.isFinite(end)&&end>start&&start===ms(b?.startsAt)&&end===ms(b?.endsAt)&&
   typeof a.location==='string'&&a.location.trim()!==''&&a.location===b?.location;
}
function fresh(feed,at){
 const seen=ms(feed?.observedAt),until=ms(feed?.validUntil);
 return Number.isSafeInteger(at)&&Number.isSafeInteger(feed?.revision)&&feed.revision>=0&&
   Number.isFinite(seen)&&seen<=at&&Number.isFinite(until)&&until>at&&until-seen<=15*60000&&
   Array.isArray(feed?.offers)&&feed.offers.length<=2000;
}
export function createStagedHeartsaverSelectorAction({origin,request=fetch,clock=Date.now}={}){
 const site=new URL(origin);
 if(site.protocol!=='https:'||site.href!==site.origin+'/'||!['test','invalid'].some(t=>site.hostname.endsWith('.'+t))||
   typeof request!=='function'||typeof clock!=='function')throw Error('isolated_selector_required');
 const read=async path=>{
   const reply=await request(new URL(path,site),{method:'GET',cache:'no-store',redirect:'error'});
   return reply.ok?reply.json():null;
 };
 return async (selection,existingAction=stale)=>{
   if(existingAction?.mode==='native'||existingAction?.mode==='skills-reservation'||
      selection?.kind!=='dynamic_offer'||selection.courseId!==pilotCourse||
      typeof selection.offerId!=='string'||!idPattern.test(selection.offerId))return existingAction;
   const {offerId,courseId,location,startsAt,endsAt}=selection;
   const selected={offerId,courseId,location,startsAt,endsAt};
   if(!exact(selected,selected))return existingAction;
   try {
     const feed=await read('/offers.json');
     const at=clock();
     if(!fresh(feed,at)||ms(selected.startsAt)<=at)return existingAction;
     const matching=feed.offers.filter(x=>x?.offerId===offerId);
     const row=matching[0];
     const href=site.origin+'/register/?session='+offerId;
     if(matching.length!==1||!exact(row,selected)||row.amountCents!==pilotPrice||row.registrationUrl!==href||
       !Number.isSafeInteger(row.seatCount)||row.seatCount<1)return existingAction;
     const quote=await read('/api/offer-checkout/?offer='+offerId);
     const checkedAt=clock();
     if(!fresh(feed,checkedAt)||ms(row.startsAt)<=checkedAt||!exact(quote,row)||quote.amountCents!==pilotPrice||quote.currency!=='usd'||
       !Number.isSafeInteger(quote.seatCount)||quote.seatCount<1)return existingAction;
     return {mode:'native',href,label:'Register',notice:''};
   }catch{return existingAction;}
 };
}
