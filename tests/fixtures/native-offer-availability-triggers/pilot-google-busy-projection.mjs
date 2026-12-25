// Sandbox-only projection. Input is the exact verified private busy-only
// connector response. Never return calendar IDs or event details.
export function projectGoogleBusyReply({reply,sources,request,revision,observedAt,validUntil}={}){
 if(!Array.isArray(sources)||!sources.length||sources.length>12||
    !Array.isArray(reply?.calendars)||reply.calendars.length!==sources.length)
  throw Error('busy_reply_mismatch');
 const matches=new Map();
 for(const s of sources){
  if(typeof s?.calendarId!=='string'||!s.calendarId||matches.has(s.calendarId)||
     typeof s.sourceKey!=='string'||!s.sourceKey)throw Error('busy_source_mismatch');
  matches.set(s.calendarId,s.sourceKey);
 }
 if(new Set(matches.values()).size!==matches.size)throw Error('busy_source_mismatch');
 return reply.calendars.map(c=>{
  const sourceKey=matches.get(c?.calendar_id);
  if(!sourceKey||!matches.delete(c.calendar_id)||
     (c.errors!==null&&(!Array.isArray(c.errors)||c.errors.length!==0))||
     !Array.isArray(c.busy)||c.busy.length>1000||
     c.busy.some(r=>typeof r?.start!=='string'||typeof r?.end!=='string'))throw Error('busy_reply_incomplete');
  return {sourceKey,revision,observedAt,validUntil,timeMin:request?.timeMin,timeMax:request?.timeMax,
    coverage:'complete',busy:c.busy.map(({start,end})=>({start,end}))};
 });
}
