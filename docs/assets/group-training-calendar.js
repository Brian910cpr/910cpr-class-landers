(function(root,factory){
  'use strict';
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  else api.init(root.document,root.location,root.GroupCalendarPicker);
})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  const attributionKeys=['utm_source','utm_medium','utm_campaign','utm_content','utm_term','prospect_ref'];
  const coursePages={
    '#group-bls':['BLS course & individual schedule','/bls.html'],
    '#group-heartsaver':['First Aid, CPR & AED course','/courses/heartsaver-first-aid-cpr-aed.html'],
    '#group-family-cpr':['Family & Friends CPR course','/family-cpr.html'],
    '#group-arc':['Red Cross courses','/arc.html'],
    '#group-hsi':['HSI courses','/hsi.html'],
    '#group-acls':['ACLS course & individual schedule','/acls.html'],
    '#group-pals':['PALS course & individual schedule','/pals.html'],
  };
  function easternDay(now=new Date()){
    const parts=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(now);
    const get=type=>parts.find(p=>p.type===type).value;
    return `${get('year')}-${get('month')}-${get('day')}`;
  }
  function dayRange(start){
    const days=new Map(),d=new Date(start+'T00:00:00Z');
    for(let n=0;n<=365;n++){days.set(d.toISOString().slice(0,10),true);d.setUTCDate(d.getUTCDate()+1);}
    return days;
  }
  function attributedLink(path,source){
    const url=new URL(path,source.origin);
    for(const key of attributionKeys)if(source.searchParams.has(key))url.searchParams.set(key,source.searchParams.get(key).slice(0,100));
    return url.pathname+url.search+url.hash;
  }
  const easternTime=new Intl.DateTimeFormat('en-GB',{timeZone:'America/New_York',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const publicTime=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'});
  const key=v=>String(v||'').trim().toLowerCase().replace(/\s+/g,' ');
  const exact=(value,keys)=>value!==null&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).length===keys.length&&keys.every(k=>Object.hasOwn(value,k));
  const instant=s=>typeof s==='string'&&/^\d{4}-\d\d-\d\dT\d\d:\d\d:00Z$/.test(s)&&Number.isFinite(Date.parse(s))&&new Date(s).toISOString()===s.replace('Z','.000Z')?Date.parse(s):NaN;
  function parseGroupWindows(payload,now){
    if(!exact(payload,['schemaVersion','publishedAt','validUntil','windows'])||payload.schemaVersion!=='group-instructor-windows.v1'||!Array.isArray(payload.windows)||payload.windows.length>1500)return null;
    const published=instant(payload.publishedAt),until=instant(payload.validUntil);
    if(!(published<=now&&now<until&&until-published<=600000))return null;
    const rows=[];
    for(const row of payload.windows){
      if(!exact(row,['program','start','windowStart','windowEnd','durationMinutes','maxPeople','setting']))return null;
      const start=instant(row.start),left=instant(row.windowStart),right=instant(row.windowEnd);
      if(typeof row.program!=='string'||!key(row.program)||row.program.length>200||!Number.isSafeInteger(row.maxPeople)||row.maxPeople<1||row.maxPeople>15||!['facility','bus'].includes(row.setting)||(row.setting==='bus'&&row.maxPeople>8)||
         !Number.isSafeInteger(row.durationMinutes)||row.durationMinutes<1||row.durationMinutes>600||
         !(left>published&&start-left===3600000&&right-start===(Math.max(120,row.durationMinutes)+60)*60000))return null;
      if(left>now)rows.push({program:key(row.program),start,left,duration:row.durationMinutes,setting:row.setting,time:easternTime.format(start),day:easternDay(new Date(start)),maxPeople:row.maxPeople});
    }
    return {until,rows};
  }
  function eligibleWindows(feed,program,count,now,setting='facility'){
    return feed&&now<feed.until&&Number.isSafeInteger(count)&&count>0?feed.rows.filter(x=>x.program===key(program)&&x.setting===setting&&x.maxPeople>=count&&x.left>now):[];
  }
  function groupAvailabilityMessage(feed,now){
    return feed&&now<feed.until
      ?'No verified times to show for this selection. Tell us what works for you below.'
      :'We couldn’t verify live times right now. Tell us what works for you below.';
  }
  function init(doc,location,picker){
    const form=doc?.querySelector('[data-group-request]');
    if(!form)return;
    const source=new URL(location.href),field=name=>form.elements.namedItem(name);
    for(const link of doc.querySelectorAll('a[href]')){
      const target=new URL(link.getAttribute('href'),source);
      if(target.origin===source.origin && ['/group-training.html','/bls-group/'].includes(target.pathname))link.href=attributedLink(target.pathname+target.search+target.hash,source);
    }
    const date=field('preferred_date'),time=field('preferred_time');
    if(!date||!time)return;
    const today=easternDay(),last=[...dayRange(today).keys()].at(-1);
    const initialDate=source.searchParams.get('preferred_date')||'',initialTime=source.searchParams.get('preferred_time')||'';
    const host=form.querySelector('[data-group-preference-calendar]');
    const summary=doc.getElementById('group-preference-summary');
    const clear=form.querySelector('[data-group-clear-date]');
    const card=form.querySelector('[data-group-selected-card]');
    const selectedProgram=form.querySelector('[data-group-selected-program]');
    const selectedStart=form.querySelector('[data-group-selected-start]');
    const program=field('program'),count=field('headcount');
    if(!host||!summary||!program||!count)return;
    let calendar,feed=null,state='loading',expiryTimer,request=null,initialPending=true;
    const current=()=>eligibleWindows(feed,program.value,Number(count.value),Date.now(),source.searchParams.get('setting')==='bus'?'bus':'facility');
    function update(){
      const eligible=current();
      const days=new Map(eligible.map(x=>[x.day,true]));
      if(initialPending&&state==='ready'){
        if(eligible.some(x=>x.day===initialDate&&x.time===initialTime)){date.value=initialDate;time.value=initialTime;}
        initialPending=false;
      }
      if(!days.has(date.value))date.value='';
      if(!eligible.some(x=>x.day===date.value&&x.time===time.value))time.value='';
      const matches=eligible.filter(x=>x.day===date.value).sort((a,b)=>a.start-b.start);
      const starts=[...new Map(matches.map(x=>[x.time,{time:x.time,label:publicTime.format(x.start)+' ET'}])).values()];
      const selected=matches.find(x=>x.time===time.value);
      if(clear)clear.hidden=!selected;
      if(card)card.hidden=!selected;
      if(selected&&selectedProgram&&selectedStart){
        selectedProgram.textContent=program.value.trim();
        const dateLabel=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',dateStyle:'full'}).format(selected.start);
        selectedStart.textContent=dateLabel+', '+publicTime.format(selected.start)+' Eastern · '+selected.duration+' min';
      }
      summary.textContent=time.value?'Opening selected. Send the request below so we can confirm it.'
        :eligible.length?'Choose a highlighted date, then a start time.'
        :!program.value.trim()||!Number(count.value)?'Choose a program and enter your group size to see instructor openings.'
        :state==='loading'?'Checking instructor availability…'
        :groupAvailabilityMessage(feed,Date.now());
      calendar?.render({minDay:today,maxDay:last,selectedDay:date.value,selectedTime:time.value,days,starts});
    }
    if(picker)calendar=picker.mount(host,{monthCount:3,onDate:day=>{date.value=day;time.value='';update();},onStart:value=>{time.value=value;update();}});
    async function refresh(){
      if(request)return request;
      request=(async()=>{
        try{
          const response=await doc.defaultView.fetch('/data/group-instructor-windows.json',{cache:'no-store',mode:'same-origin',credentials:'omit',redirect:'error',signal:AbortSignal.timeout(4000)});
          if(!response.ok||!/^application\/json(?:;|$)/i.test(response.headers.get('content-type')||''))throw Error('Missing instructor feed');
          const next=parseGroupWindows(await response.json(),Date.now());
          if(!next)throw Error('Invalid instructor feed');
          feed=next;state='ready';
        }catch{feed=null;state='unavailable';}
        clearTimeout(expiryTimer);
        if(feed)expiryTimer=setTimeout(update,Math.max(0,feed.until-Date.now()));
        update();
      })();
      try{await request;}finally{request=null;}
    }
    program.addEventListener('input',update);count.addEventListener('input',update);
    const afterFieldUpdate=()=>setTimeout(update,0);
    form.querySelector('[data-group-quote-variant]')?.addEventListener('change',afterFieldUpdate);
    doc.defaultView?.addEventListener('hashchange',afterFieldUpdate);
    doc.addEventListener('visibilitychange',()=>{if(!doc.hidden)void refresh();});
    clear?.addEventListener('click',()=>{date.value='';time.value='';update();});
    function links(){
      const container=form.querySelector('[data-group-course-links]');
      if(!container)return;
      const family=form.querySelector('[data-group-family]')?.value||location.hash;
      const match=coursePages[family];
      container.replaceChildren();
      if(!match)return;
      const link=doc.createElement('a');link.textContent=match[0];link.href=attributedLink(match[1],source);
      container.append(link);
      if(family==='#group-bls'){
        const quote=doc.createElement('a');quote.textContent='BLS group quote & date options';quote.href=attributedLink('/bls-group/',source);
        container.append(' · ',quote);
      }
    }
    links();doc.defaultView?.addEventListener('hashchange',links);
    form.addEventListener('formdata',event=>{
      const chosen=current().find(x=>x.day===date.value&&x.time===time.value);
      const timing=String(event.formData.get('preferred_times')||'').trim();
      event.formData.delete('preferred_date');event.formData.delete('preferred_time');
      const preference=chosen?`Requested opening: ${chosen.day} at ${chosen.time} Eastern (not reserved)`:'';
      const legacy=!chosen&&dayRange(today).has(initialDate)&&/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(initialTime)
        ?'Previously requested preference: '+initialDate+' at '+initialTime+' Eastern (not checked).':'';
      event.formData.set('preferred_times',[preference,legacy,timing].filter(Boolean).join('\n').slice(0,500));
      const tags=attributionKeys.filter(key=>source.searchParams.has(key)).map(key=>`${key}=${source.searchParams.get(key).replace(/[\r\n]/g,' ').slice(0,100)}`);
      if(tags.length){
        const comments=String(event.formData.get('comments')||'').trim();
        event.formData.set('comments',`Request source (URL tags, not verified booking attribution): ${tags.join('; ')}${comments?'\n\n'+comments:''}`.slice(0,2500));
      }
    });
    update();
    void refresh();
    doc.defaultView?.setInterval(()=>{if(!doc.hidden)void refresh();},60000);
  }
  return {easternDay,dayRange,attributedLink,parseGroupWindows,eligibleWindows,groupAvailabilityMessage,init};
});
