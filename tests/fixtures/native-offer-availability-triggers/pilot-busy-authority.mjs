// Isolated candidate check. Inputs come from the server's authorized busy-only
// adapter, never public calendars, a browser, or private event titles/notes.
const key=/^[a-z][a-z0-9_-]{1,79}$/;
const timestamp=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const ms=x=>typeof x==='string'&&timestamp.test(x)?Date.parse(x):NaN;
const unknown={status:'unverified'};
const blocked={status:'blocked'};
const clear={status:'clear_for_this_check'};
export function checkPilotBusyAuthority({offer,requiredSources,snapshots,revision,now}={}){
 const start=ms(offer?.occupiedFrom),end=ms(offer?.occupiedUntil);
 if(!Number.isSafeInteger(now)||!Number.isSafeInteger(revision)||revision<0||
    !Number.isFinite(start)||!Number.isFinite(end)||end<=start||start<=now||
    !Array.isArray(requiredSources)||!requiredSources.length||requiredSources.length>12||
    requiredSources.some(x=>typeof x!=='string'||!key.test(x))||
    new Set(requiredSources).size!==requiredSources.length||
    !Array.isArray(snapshots)||snapshots.length!==requiredSources.length)return unknown;
 const remaining=new Set(requiredSources);
 let overlaps=false;
 for(const s of snapshots){
  const observed=ms(s?.observedAt),validUntil=ms(s?.validUntil),from=ms(s?.timeMin),until=ms(s?.timeMax);
  if(!remaining.delete(s?.sourceKey)||s?.revision!==revision||s?.coverage!=='complete'||
     ![observed,validUntil,from,until].every(Number.isFinite)||observed>now||
     validUntil<=now||validUntil-observed>15*60*1000||from>start||until<end||
     !Array.isArray(s?.busy)||s.busy.length>1000)return unknown;
  for(const i of s.busy){
   const a=ms(i?.start), b=ms(i?.end);
   if(!Number.isFinite(a)||!Number.isFinite(b)||b<=a)return unknown;
   if(a<end&&b>start)overlaps=true;
  }
 }
 // Returning clear does not authorize publication, holds, seating or purchases.
 return overlaps?blocked:clear;
}

// Isolated worker boundary only. commit must recheck the exact revision under
// its publication lock; a successful private busy read alone never publishes.
export async function tryPublishBusyCheckedPilot({offer,requiredSources,expectedRevision,readBusy,commit,clock=Date.now}={}){
 if(typeof readBusy!=='function'||typeof commit!=='function'||typeof clock!=='function'||
    !Number.isSafeInteger(expectedRevision)||expectedRevision<0||!offer||
    typeof offer.occupiedFrom!=='string'||typeof offer.occupiedUntil!=='string')return unknown;
 const candidate=structuredClone(offer);
 const scope=Array.isArray(requiredSources)?[...requiredSources]:requiredSources;
 let snapshots;
 try {
  snapshots=await readBusy({occupiedFrom:candidate.occupiedFrom,occupiedUntil:candidate.occupiedUntil,
   expectedRevision,requiredSources:Array.isArray(scope)?[...scope]:scope});
 }catch{return unknown;}
 const result=checkPilotBusyAuthority({offer:candidate,requiredSources:scope,snapshots,
   revision:expectedRevision,now:clock()});
 if(result.status!=='clear_for_this_check')return result;
 // Carry the oldest observation and the first expiry into the locked write.
 // Normalize downward to millisecond precision rather than extending evidence.
 const observedAt=new Date(Math.min(...snapshots.map(s=>ms(s.observedAt)))).toISOString();
 const validUntil=new Date(Math.min(...snapshots.map(s=>ms(s.validUntil)))).toISOString();
 return {status:await commit({offer:candidate,expectedRevision,observedAt,validUntil})===true
  ?'published':'publication_not_committed'};
}
