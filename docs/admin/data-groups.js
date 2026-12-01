(() => {
  'use strict';
  const days = new Intl.DateTimeFormat('en-CA', {timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'});
  const dt = new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',dateStyle:'full'});
  const clock = new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'});
  const uuid = s => typeof s === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(s);
  const day = t => { if(!t||!Number.isFinite(new Date(t).getTime()))return ''; const p=Object.fromEntries(days.formatToParts(new Date(t)).map(x=>[x.type,x.value]));return [p.year,p.month,p.day].join('-'); };
  const add = (value,n) => new Date(Date.parse(value+'T12:00:00Z')+n*864e5).toISOString().slice(0,10);
  const label = x => typeof x === 'string' ? x.trim() : '';
  const byId = rows => {
    const m=new Map();
    for(const r of rows) if(uuid(r?.id) || uuid(r?.internal_id)) {
      const id=r.id||r.internal_id;
      m.set(id,m.has(id)?null:r); // ambiguous metadata is not authoritative
    }
    return m;
  };
  function indexSessions(rows, history, registry) {
    const past=byId(history), upcoming=byId(registry), seen=new Set();
    return rows.filter(r=>uuid(r?.session_id) && day(r.start_at) && !seen.has(r.session_id) && seen.add(r.session_id)).map(r=>{
      const h=past.get(r.session_id), f=upcoming.get(r.session_id);
      const instructorId=uuid(h?.lead_instructor_id)?h.lead_instructor_id:null;
      const instructor=label(h?.instructor_name)||label(f?.instructor_name);
      const client=label(r.organization_name)||label(h?.organization_name);
      return {...r,day:day(r.start_at),instructorId,instructor,client,clientId:uuid(h?.organization_id)?h.organization_id:null};
    });
  }
  function group(rows,mode) {
    const index=new Map();
    function push(id,title,info,row) {
      if(!index.has(id))index.set(id,{id,title,info,rows:[]});
      index.get(id).rows.push(row);
    }
    for(const r of rows) {
      if(mode==='session') push(r.session_id,r.course_name,r.day,r);
      if(mode==='date') push(r.day,dt.format(new Date(r.day+'T12:00:00Z')),'Eastern time',r);
      if(mode==='instructor') push(r.instructorId||('label:'+r.instructor),r.instructor||'Instructor not shown',r.instructorId?'Assigned instructor':r.instructor?'Name as listed · identity not linked':'No name in this view',r);
      if(mode==='client') push(r.clientId||('label:'+r.client),r.client||'No client listed',r.clientId?'Client record':r.client?'Name as listed · identity not linked':'No client in this view',r);
      if(mode==='participant'&&r.roster_available===true) {
        const seen=new Set();
        for(const p of r.participants||[]) if(uuid(p.customer_id)&&!seen.has(p.customer_id)) {
          seen.add(p.customer_id);
          push(p.customer_id,label(p.display_name)||'Name not provided',label(p.email),r);
        }
      }
    }
    return [...index.values()].sort((a,b)=>mode==='date'?a.id.localeCompare(b.id):mode==='session'?a.rows[0].start_at.localeCompare(b.rows[0].start_at):a.title.localeCompare(b.title));
  }
  if(typeof module!=='undefined')module.exports={indexSessions,group,day,add};
  if(typeof document==='undefined')return;
  const $=id=>document.getElementById(id), auth=window.LanderWareAdminAuth;
  const $workspace=$('dg-workspace'), $result=$('dg-results'), $detail=$('dg-detail'), $status=$('dg-status');
  const API='https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/';
  const today=day(Date.now());
  $('dg-from').value=add(today,-30);$('dg-until').value=add(today,60);
  let entries=[], mode='date', selected='', loaded=false, generation=0;
  function node(tag,content='',className='') {
    const el=document.createElement(tag);el.textContent=content;if(className)el.className=className;return el;
  }
  function link(href, title) {const a=node('a',title);a.href=href;return a}
  function clear() {
    entries=[]; selected=''; loaded=false; generation++;
    $workspace.hidden=true; $('dg-filter').value='';$('dg-count').textContent='';$result.replaceChildren();$detail.replaceChildren();$status.textContent='Sign in to see LanderWare records.';
  }
  const openSession=r=>link('/admin/all-classes.html?session='+encodeURIComponent(r.session_id),'Open session & roster');
  const openPerson=p=>link('/admin/person-record.html?id='+encodeURIComponent(p),'Open participant record');
  function detail(g,focus=false) {
    $detail.replaceChildren();
    if(!g){$detail.append(node('p','Choose a result to see its connected records.','dg-muted'));return}
    $detail.append(node('h2',g.title),node('p',g.info,'dg-muted'));
    if(mode==='participant'){
      $detail.append(openPerson(g.id));
      const facts=node('div','Loading participant details…','dg-row dg-muted');
      $detail.append(facts);
      void auth.fetch(API+'canonical-session-workspace?action=person&customer_id='+encodeURIComponent(g.id),{method:'GET'}).then(async r=>{
        if(!r.ok)throw Error();
        const d=await r.json();
        if(!facts.isConnected||mode!=='participant'||selected!==g.id||!auth.get())return;
        if(d.person?.id!==g.id)throw Error();
        facts.replaceChildren();
        for(const [k,v] of [['Email',d.person.email],['Phone',d.person.phone],['Organization',d.person.organizations?.name]])facts.append(node('p',k+': '+(label(v)||'Not recorded')));
        const credentials=(d.registrations||[]).flatMap(r=>r.participant_credentials||[]);
        facts.append(node('h3','Credentials'));
        for(const c of credentials)facts.append(node('p',[c.credential_type,c.credential_number,c.status,c.expires_on?'Expires '+c.expires_on:''].filter(Boolean).join(' · ')));
        if(!credentials.length)facts.append(node('p','No credentials recorded in this record.'));
      }).catch(()=>{if(facts.isConnected&&auth.get())facts.textContent='Participant details could not be loaded. Open the full record to try again.';});
    }
    for(const s of g.rows) {
      const block=node('article','','dg-row');
      block.append(node('strong',s.course_name||'Course not listed'),node('span',label(s.status)||'Status not shown','dg-tag'));
      block.append(node('p',dt.format(new Date(s.start_at))+' · '+clock.format(new Date(s.start_at))+' ET'));
      block.append(node('small',[s.location_name||'Location not shown',s.instructor||'Instructor not shown',s.client||'No client listed'].join(' · ')));
      const count=s.count_available===true&&Number.isInteger(s.participant_count)?s.participant_count+' participant'+(s.participant_count===1?'':'s'):'Roster count not verified';
      block.append(node('small',count),openSession(s));
      if(mode==='session'&&s.roster_available===true&&s.participants?.length) {
        block.append(node('h3','Participants'));
        for(const p of s.participants)if(uuid(p.customer_id)){
          const line=node('p',label(p.display_name)||'Name not provided','dg-links');
          line.append(openPerson(p.customer_id));block.append(line);
        }
      }
      $detail.append(block);
    }
    if(focus)$detail.focus();
  }
  function draw(focus=false) {
    for(const b of document.querySelectorAll('[data-mode]'))b.setAttribute('aria-pressed',String(b.dataset.mode===mode));
    const q=$('dg-filter').value.trim().toLowerCase();
    const rows=group(entries,mode).filter(g=>[g.title,g.info,...g.rows.flatMap(r=>[r.day,r.course_name,r.client,r.instructor,r.location_name])].join(' ').toLowerCase().includes(q));
    $('dg-count').textContent=loaded?`${rows.length} ${rows.length===1?'result':'results'}`+(mode==='participant'?' · From verified rosters in this date range':''):'';
    $result.replaceChildren();
    for(const g of rows) {
      const b=node('button',g.title,g.id===selected?'dg-selected':'');b.type='button';b.setAttribute('aria-pressed',String(g.id===selected));
      if(g.info||mode!=='session')b.append(node('small',[g.info,mode==='session'?'':g.rows.length+' '+(g.rows.length===1?'class':'classes')].filter(Boolean).join(' · ')));
      b.addEventListener('click',()=>{selected=g.id;draw(true)});$result.append(b);
    }
    if(!rows.length)$result.append(node('p',loaded?'No records matched this view.':'Loading records…','dg-muted'));
    detail(rows.find(g=>g.id===selected),focus);
  }
  async function get(path) {
    const r=await auth.fetch(API+path,{method:'GET'});
    if(!r.ok)throw Error('Could not read records');
    const d=await r.json();
    if(!Array.isArray(d.sessions))throw Error('No session list returned');
    return d.sessions;
  }
  async function load() {
    if(!auth?.get()){clear();return}
    $workspace.hidden=false;
    const from=$('dg-from').value, through=$('dg-until').value;
    const span=(Date.parse(through)-Date.parse(from))/864e5+1;
    if(!Number.isFinite(span)||span<1||span>366){$status.textContent='Choose a valid date range of up to 366 days.';return}
    const run=++generation;entries=[];selected='';loaded=false;draw();
    $status.textContent='Loading LanderWare records…';
    const query=new URLSearchParams({from,to:add(through,1)});
    try{
      const outcomes=await Promise.allSettled([get('canonical-session-workspace?'+query),get('instructor-workbench/sessions?limit=500'),get('class-registry')]);
      if(run!==generation||!auth.get())return;
      if(outcomes[0].status!=='fulfilled')throw Error('Workspace unavailable');
      entries=indexSessions(outcomes[0].value,outcomes[1].value||[],outcomes[2].value||[]);
      loaded=true;draw();
      $status.textContent=entries.length+' LanderWare sessions loaded.'+
        (outcomes.slice(1).every(r=>r.status==='fulfilled')?'':' Some instructor or client details could not be loaded.')+
        ' This view includes operational sessions and verified active rosters, not the full historical archive.';
    }catch{
      if(run!==generation||!auth.get())return;
      $status.textContent='Couldn’t load LanderWare records. Try Load records again.';$result.replaceChildren();$detail.replaceChildren();
    }
  }
  $('dg-range').addEventListener('submit',e=>{e.preventDefault();void load()});
  $('dg-filter').addEventListener('input',()=>{selected='';draw()});
  for(const b of document.querySelectorAll('[data-mode]'))b.addEventListener('click',()=>{mode=b.dataset.mode;selected='';$('dg-filter').value='';draw()});
  auth?.onLock(clear);
  window.addEventListener('admin-auth-refresh',()=>{void load()});
  if(auth?.get())void load();
})();
