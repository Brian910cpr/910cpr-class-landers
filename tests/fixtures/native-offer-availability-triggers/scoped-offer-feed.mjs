// Private staging only. All formats are generated from one authoritative read.
// Existing production schedule, email-request buttons, and public routes stay untouched.
const routes = Object.freeze({
 '/offers.json':'application/json; charset=utf-8',
 '/landerware-sessions.ics':'text/calendar; charset=utf-8',
 '/go/live-offers':'text/csv; charset=utf-8'
});
const idPattern=/^lw-offer-v2-[0-9a-f]{64}$/;
const headers={'cache-control':'no-store','x-content-type-options':'nosniff','x-robots-tag':'noindex, nofollow'};
const dateFmt=new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'});
const timeFmt=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const csv=s=> {
 const value=String(s);
 return '"'+(/^[\s]*[=+@-]/.test(value)?"'":'')+value.replaceAll('"','""')+'"';
};
const escaped=s=>s.replaceAll('\\','\\\\').replace(/\r\n|[\r\n]/g,'\\n').replace(/[;,]/g,'\\$&');
const instant=t=>new Date(t).toISOString().replace(/[-:]/g,'').replace(/\.\d{3}Z$/,'Z');
const encoder=new TextEncoder();
function fold(line) {
 const parts=[];let next='',size=0;
 for(const ch of line){
   const bytes=encoder.encode(ch).length;
   if(size+bytes>75){parts.push(next);next=' ';size=1;}
   next+=ch;size+=bytes;
 }
 return [...parts,next].join('\r\n');
}
// PostgreSQL timestamptz JSON includes an offset; never let the runtime infer one.
const wireInstant=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const parseInstant=value=>typeof value==='string'&&wireInstant.test(value)?Date.parse(value):NaN;
const MAX_OFFER_LEASE_MS=15*60*1000;
function clean(snapshot,origin,now){
 const observed=parseInstant(snapshot?.observedAt), until=parseInstant(snapshot?.validUntil);
 if(!Number.isSafeInteger(snapshot?.revision)||snapshot.revision<0||
   !Number.isFinite(observed)||observed>now||
   !Number.isFinite(until)||until<=now||until-observed>MAX_OFFER_LEASE_MS||
   !Array.isArray(snapshot.offers)||snapshot.offers.length>2000)throw Error('feed_unavailable');
 const seen=new Set();
 const offers=snapshot.offers.flatMap(x=>{
   if(!idPattern.test(x?.offerId??'')||seen.has(x.offerId)||
      typeof x.course!=='string'||!x.course.trim()||x.course.length>200||
      typeof x.location!=='string'||!x.location.trim()||x.location.length>200||
      !Number.isSafeInteger(x.amountCents)||x.amountCents<1||
      !Number.isSafeInteger(x.seatCount)||x.seatCount<1||x.seatCount>100||
      !Number.isFinite(parseInstant(x.startsAt))||
      !Number.isFinite(parseInstant(x.endsAt))||parseInstant(x.endsAt)<=parseInstant(x.startsAt))throw Error('invalid_offer');
   seen.add(x.offerId);
   // A still-fresh snapshot may cross one start time before the next refresh.
   // Withdraw that offer without taking the other verified options offline.
   if(parseInstant(x.startsAt)<=now)return [];
   const date=Object.fromEntries(dateFmt.formatToParts(new Date(x.startsAt)).map(p=>[p.type,p.value]));
   return [{offerId:x.offerId,course:x.course,location:x.location,startsAt:x.startsAt,endsAt:x.endsAt,
     ...(x.courseId==='209809'?{courseId:x.courseId}:{}),
     date:[date.year,date.month,date.day].join('-'),time:timeFmt.format(new Date(x.startsAt)),
     seatCount:x.seatCount,amountCents:x.amountCents,registrationUrl:new URL('/register/?session='+x.offerId,origin).href}];
 });
 return {revision:snapshot.revision,observedAt:snapshot.observedAt,validUntil:snapshot.validUntil,offers};
}
function calendar(snapshot,origin){
 const rows=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//910CPR//LanderWare Offers//EN','CALSCALE:GREGORIAN'];
 for(const a of snapshot.offers)rows.push('BEGIN:VEVENT','UID:'+a.offerId+'@'+origin.hostname,
   'DTSTAMP:'+instant(snapshot.observedAt),'DTSTART:'+instant(a.startsAt),'DTEND:'+instant(a.endsAt),
   'SUMMARY:'+escaped(a.course),'LOCATION:'+escaped(a.location),
   'DESCRIPTION:'+escaped(a.registrationUrl),'URL:'+a.registrationUrl,'END:VEVENT');
 return [...rows,'END:VCALENDAR',''].map(fold).join('\r\n');
}
export function createScopedOfferFeed({origin,readSnapshot,readCurrentRevision=null,clock=Date.now}){
 const o=new URL(origin);
 if(o.protocol!=='https:'||o.href!==o.origin+'/'||!['test','invalid'].some(t=>o.hostname.endsWith('.'+t))||typeof readSnapshot!=='function'||(readCurrentRevision!==null&&typeof readCurrentRevision!=='function'))
   throw Error('isolated_feed_site_required');
 return async req=>{
   const u=new URL(req.url);
   if(u.origin!==o.origin||u.search||!Object.hasOwn(routes,u.pathname))return new Response(null,{status:404,headers});
   if(req.method!=='GET')return new Response(null,{status:405,headers});
   try {
     const candidate=await readSnapshot();
     // Optional private revision read after the body read prevents a fresh-looking
     // snapshot from surviving an intervening hold, payment or blocker.
     if (readCurrentRevision) {
       const current=await readCurrentRevision();
       // A scoped database adapter may return one already validated visible
       // revision, even if unrelated start times remain visible during a hold.
       const revision=Number.isSafeInteger(current)?current
         :current?.sourceRevision===current?.publishedRevision?current?.sourceRevision:null;
       if(!Number.isSafeInteger(revision)||revision!==candidate?.revision)throw Error('stale_feed_revision');
     }
     const snap=clean(candidate,o,clock());
     const body=u.pathname==='/offers.json'?JSON.stringify(snap)
        :u.pathname==='/landerware-sessions.ics'?calendar(snap,o)
        :['course,location,date,time,seats_left,registration_url',
           ...snap.offers.map(a=>[a.course,a.location,a.date,a.time,a.seatCount,a.registrationUrl].map(csv).join(',')), ''].join('\r\n');
     return new Response(body,{headers:{...headers,'content-type':routes[u.pathname],'x-landerware-revision':String(snap.revision)}});
   } catch {
     return new Response(JSON.stringify({error:'availability_temporarily_unverified'}),{status:503,headers:{...headers,'content-type':'application/json'}});
   }
 };
}
