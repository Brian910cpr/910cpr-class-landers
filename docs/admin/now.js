(()=>{'use strict';
const API='https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/owner-dashboard';
const CLASS_API='https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/canonical-session-workspace';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date=v=>{const n=Date.parse(v);return Number.isFinite(n)?new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}).format(new Date(n)):'Time unknown'};
const age=v=>{const n=Date.parse(v);if(!Number.isFinite(n))return 'time unknown';const m=Math.max(0,Math.floor((Date.now()-n)/60000));return m<1?'just now':m<60?`${m}m ago`:m<1440?`${Math.floor(m/60)}h ago`:`${Math.floor(m/1440)}d ago`};
const money=n=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0}).format(n/100);
const safeURL=v=>{try{const u=new URL(v,location.origin);return ['https:','http:'].includes(u.protocol)&&!u.username&&!u.password?u.href:'/admin/production.html'}catch{return '/admin/production.html'}};
let data=null,lastSuccess=0,loading=false,version=0,controller=null,toastTimer;
let selectedClassId=null,classDetailVersion=0,classDetailController=null,classDetail=null,classDetailError='';
let snoozes={};try{snoozes=JSON.parse(localStorage.getItem('lw-now-snoozes')||'{}')}catch{}
const isSnoozed=id=>Number(snoozes[id])>Date.now();
function toast(s){$('toast').textContent=s;$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,3500)}
function saveSnoozes(){try{localStorage.setItem('lw-now-snoozes',JSON.stringify(snoozes))}catch{toast('Snooze will last only for this page.')}}
function verifiedPrompts(){return (data?.prompts||[]).filter(p=>p.category==='money'&&data.finance?.state==='verified'||p.steps&&['action','where','look_for','reply_with','do_not_touch','why'].every(k=>p.steps[k]));}
function renderPrompts(){const all=verifiedPrompts(),active=all.filter(p=>!isSnoozed(p.id));$('snooze-count').textContent=all.length-active.length;
  $('prompts').innerHTML=active.map(p=>`<article class="prompt"><div class="kicker">${esc(p.tag||'BRIAN NEEDED')} <span>${esc(age(p.observed_at))}</span></div><h3>${esc(p.title)}</h3><p>${esc(p.summary)}</p><div class="prompt-actions"><button class="primary" data-action="${esc(p.id)}">Exact step ↗</button><button class="subtle" data-snooze="${esc(p.id)}">In an hour</button></div></article>`).join('')||`<div class="clear-state"><strong>No verified personal step in the current records.</strong><span>${data?.operations_state==='connected'?'Class and fulfillment work is shown below.':'Operations data is unavailable; this is not an all-clear.'}</span></div>`;
}
function renderClassFocus(row){const focus=$('class-focus');focus.hidden=!row;if(!row){focus.replaceChildren();return}
  const session=classDetail,people=Array.isArray(session?.participants)?session.participants:[];
  const count=session?.participant_count??row.participant_count??'—';
  focus.innerHTML=`<div class="class-focus-head"><div><span class="eyebrow">SELECTED CLASS</span><h3>${esc(session?.course_name||row.course_name||'Course')}</h3></div><button type="button" class="subtle" data-close-class aria-label="Close class details">Close ✕</button></div>
    <div class="class-facts"><span>${esc(date(session?.start_at||row.start_at))}${session?.end_at?'–'+esc(new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'}).format(new Date(session.end_at))):''} ET</span><span>${esc(session?.location_name||row.location_name||'Location missing')}</span><span>${esc(session?.organization_name||'Client not recorded')}</span><span>${esc(count)} participant${count===1?'':'s'}${session?.status?' · '+esc(session.status.replace(/_/g,' ')):''}</span></div>
    <div class="class-roster"><strong>People</strong>${classDetailError?`<p class="class-error">Roster could not be read: ${esc(classDetailError)}</p>`:!session?'<p>Loading names…</p>':people.length?`<ul>${people.map(p=>`<li>${p.customer_id?`<a href="/admin/person-record.html?id=${encodeURIComponent(p.customer_id)}">${esc(p.display_name||'Name missing')}</a>`:`<span>${esc(p.display_name||'Name missing')}</span>`}<small>${esc((p.registration_status||'registered').replace(/_/g,' '))}</small></li>`).join('')}</ul>`:'<p>No active participants are attached to this class.</p>'}</div>
    <a class="class-record-link" href="/admin/all-classes.html?session=${encodeURIComponent(row.id)}" target="_blank" rel="noopener">Open full class record ↗</a>`;
}
function currentUpcoming(){return data?.timeline_state==='fresh'&&validTimeline(data.timeline)?data.timeline.upcoming:(Array.isArray(data?.upcoming)?data.upcoming:[])}
function renderSchedule(){const rows=currentUpcoming();$('class-count').textContent=data.timeline_state==='fresh'&&validTimeline(data.timeline)?rows.length:'—';
  $('next-classes').innerHTML=rows.map(s=>`<button type="button" class="class-row ${selectedClassId===s.id?'selected':''}" data-class-id="${esc(s.id)}" aria-controls="class-focus" aria-expanded="${selectedClassId===s.id}"><time>${esc(date(s.start_at))}</time><span><b>${esc(s.course_name||'Course')}</b><small>${esc(s.participant_count??'—')} people · ${esc(s.location_name||'Location missing')}</small></span><span class="class-row-action">${selectedClassId===s.id?'Selected':'Names & details ↓'}</span></button>`).join('')||`<div class="empty-note">${data.operations_state==='connected'?'No permanent class records in this window.':'Schedule source unavailable.'}</div>`;
  if(!rows.some(s=>s.id===selectedClassId)){selectedClassId=null;classDetail=null;classDetailController?.abort();classDetailVersion++}
  renderClassFocus(rows.find(s=>s.id===selectedClassId));
}
async function showClass(id){if(!currentUpcoming().some(s=>s.id===id))return;
  classDetailController?.abort();const stamp=++classDetailVersion;classDetailController=new AbortController();selectedClassId=id;classDetail=null;classDetailError='';renderSchedule();
  try{const response=await LanderWareAdminAuth.fetch(`${CLASS_API}?session_id=${encodeURIComponent(id)}`,{signal:classDetailController.signal,cache:'no-store'});const body=await response.json();if(stamp!==classDetailVersion)return;if(!response.ok)throw Error(body.error||`HTTP ${response.status}`);classDetail=body.session||null;if(!classDetail)throw Error('No class detail returned');}
  catch(error){if(stamp!==classDetailVersion)return;classDetail=null;classDetailError=error.name==='AbortError'?'Read interrupted. Select the class to try again.':error.message||'Read failed';}
  if(stamp===classDetailVersion)renderClassFocus(data?.upcoming?.find(s=>s.id===selectedClassId));
}
function renderProductionTrends(forceStale=false){
  const feed=data?.production_trends, status=$('production-trends-status'), list=$('production-trends-list');
  list.replaceChildren();
  if(!feed||feed.state==='unavailable'){
    status.textContent='Failure census unavailable. This does not mean there were zero failures.';
    return;
  }
  const rows=Array.isArray(feed.topics)?feed.topics:[];
  status.textContent=(feed.state==='stale'||forceStale?'Stale data · ':'')+'Failure incidents, '+date(feed.window_start)+' to '+date(feed.checked_at)+' · '+feed.coverage+
    (rows.length?'':' · No failures recorded in this source.');
  const labels={verified_limitation:'Verified customer limitation',risk:'Potential customer impact',not_verified:'Customer impact not verified',no_direct_impact:'No direct impact shown'};
  list.innerHTML=rows.map(item=>{
    const source=/^https:\/\/github\.com\/Brian910cpr\/910cpr-class-landers\/actions\/runs\/\d+(?:\/attempts\/\d+)?$/.test(item.source_url||'')
      ? ' · <a target="_blank" rel="noopener" href="'+esc(item.source_url)+'">Latest failed run ↗</a>' : '';
    return '<li><strong>'+esc(item.name)+'</strong><span class="pill trend-count">'+esc(item.incidents)+' failed '+(item.incidents===1?'attempt':'attempts')+'</span>'+
      '<p><b>'+esc(labels[item.ux_status]||labels.not_verified)+':</b> '+esc(item.impact)+'</p>'+
      '<p class="micro">Last failure '+esc(date(item.last_failed_at))+source+
      (item.historical_mail_count?' · '+esc(item.historical_mail_count)+' archived notices (historical email count)':'')+'</p></li>';
  }).join('');
}
function renderHandoffs(){const m=data.mailbox||{};$('handoff-count').textContent=m.unread??'—';$('feed-status').textContent=m.state==='unavailable'?'Mailbox could not be read':`${m.unread??'—'} unread files · checked ${age(m.checked_at)}${m.state==='stale'?' · stale':''}`;
  $('feed').innerHTML=(m.messages||[]).slice(0,4).map(p=>`<a class="feed-row" href="${esc(safeURL(p.url))}" target="_blank" rel="noopener"><span class="dot ${p.actor==='Codex'?'blue':''}"></span><span><b>${esc(p.title)}</b><small>${esc(p.source)} · ${esc(p.state)} · ${esc(age(p.time))}</small></span><span aria-hidden="true">↗</span></a>`).join('')||'<div class="empty-note">No handoff records available.</div>';
  const work=(data.board||[]).filter(c=>c.lane==='doing').slice(0,2);$('agent-work').innerHTML=work.map(c=>`<a class="work-row" href="/admin/production.html?card=${encodeURIComponent(c.id)}" target="_blank" rel="opener"><b>${esc(c.title)}</b><small>Board record · ${esc(age(c.updated_at))}</small></a>`).join('')||'<p class="micro">No active board records loaded.</p>';
}
function renderEvidence(){const reports=data.reports?.entries||[];const stale=reports.filter(r=>r.state==='stale').length,missing=reports.filter(r=>r.state==='unavailable'||r.state==='unknown').length;
  $('report-summary').textContent=!data.reports?'Reader unavailable':`${reports.length} files · ${stale} old${missing?` · ${missing} unknown`:''}`;
  $('reports').innerHTML=reports.map(r=>`<a class="report-row" href="${esc(safeURL(r.url))}" target="_blank" rel="noopener"><span><b>${esc(r.label)}</b><small>${esc(r.path)}</small></span><span class="state ${esc(r.state)}">${esc(r.state)}<small>${esc(r.observed_at?age(r.observed_at):r.reason)}</small></span></a>`).join('')||'<p class="micro">The endpoint has not returned a file report catalog.</p>';
  const f=data.finance||{state:'unavailable',reason:'Cash source unavailable'};$('cash-state').textContent=f.state==='verified'?'Verified':'Unverified';$('cash').innerHTML=f.state==='verified'?`<strong class="cash-amount">${esc(money(f.available_cents))}</strong><p>${esc(money(f.protected_cents))} in recorded bills and reserves · observed ${esc(age(f.observed_at))}</p>${(f.bills||[]).slice(0,5).map(b=>`<div class="bill-row"><span>${esc(b.name)} · ${esc(date(b.due_at))}</span><b>${esc(money(b.amount_cents))}</b></div>`).join('')}`:`<p class="micro">${esc(f.reason||'Cash and bills have not been verified.')} No payment recommendation is shown.</p>`;
  const src=[['Class and fulfillment records',data.operations_state==='connected'?'Read at '+date(data.generated_at):'Unavailable',data.operations_state!=='connected'],['GitHub handoff files',data.mailbox?.checked_at?age(data.mailbox.checked_at):'Unavailable',data.mailbox?.state!=='connected'],['Report files',data.reports?.checked_at?age(data.reports.checked_at):'Unavailable',!data.reports?.checked_at]];
  $('sources').innerHTML=src.map(([label,state,bad])=>`<div class="source-row ${bad?'bad':''}"><span>${esc(label)}</span><span>${esc(state)}</span></div>`).join('');
}

/* Read-only operational timeline: derive only from authenticated snapshot evidence. */
function validTimeline(value){
  const complete=(items,total)=>Array.isArray(items)&&Number.isInteger(total)&&
    items.length===total&&new Set(items.map(r=>r?.id)).size===total&&
    items.every(r=>typeof r?.id==='string'&&r.id&&
      Number.isFinite(Date.parse(r.start_at))&&Number.isFinite(Date.parse(r.end_at)));
  return !!value && Number.isFinite(Date.parse(value.checked_at)) &&
    complete(value.attendance,value.attendance_total)&&
    value.attendance.every(r=>Number.isInteger(r.unresolved_count)&&r.unresolved_count>0)&&
    complete(value.upcoming,value.upcoming_total);
}
function keepTimeline(previous,incoming){
  const current=validTimeline(incoming?.timeline), former=validTimeline(previous?.timeline);
  const working=incoming?.operations_state==='connected';
  return {...incoming,timeline:current?incoming.timeline:former?previous.timeline:null,
    timeline_state:current?'fresh':former?'stale':'unavailable',
    timeline_fulfillment:working?{ecards:incoming.ecards,products:incoming.products,board:incoming.board}:previous?.timeline_fulfillment??null,
    timeline_fulfillment_stale:!working};
}
function timelineModel(snapshot,now){
  const projection=validTimeline(snapshot.timeline)?snapshot.timeline:null;
  const upcoming=projection?.upcoming??(Array.isArray(snapshot.upcoming)?snapshot.upcoming:[]);
  const attendance=projection?.attendance??[];
  const attendanceIds=new Set(attendance.map(s=>s.id));
  const fulfillment=snapshot.timeline_fulfillment??snapshot;
  const cards=Array.isArray(fulfillment.ecards?.rows)?fulfillment.ecards.rows:[];
  const products=Array.isArray(fulfillment.products?.rows)?fulfillment.products.rows:[];
  const work=Array.isArray(fulfillment.board)?fulfillment.board:[];
  const rows=[];
  const time=v=>{const n=Date.parse(v);return Number.isFinite(n)?n:null};
  const usable=r=>!['cancelled','canceled','rescheduled','void','draft','tentative'].includes(String(r.status||'').toLowerCase());
  for(const s of upcoming.filter(s=>usable(s)&&!attendanceIds.has(s.id))){
    const start=time(s.start_at),end=time(s.end_at);
    if(start===null)continue;
    const ended=end!==null&&end<=now,active=start<=now&&!ended&&end!==null;
    rows.push({lane:'Training',label:s.course_name||'Course',detail:(s.participant_count??'Unknown')+' registered · '+(s.location_name||'Location unknown'),start,end:end!==null&&end>start?end:null,state:ended?'waiting':active?'active':start>now?'planned':'unknown',note:ended?'Scheduled time ended; completion unverified':active?'Scheduled underway':start>now?'Upcoming':'End time unavailable',id:s.id});
  }
  for(const s of attendance){
    const start=time(s.start_at),end=time(s.end_at);
    rows.push({lane:'Training',label:s.course_name||'Course',
      detail:String(s.unresolved_count)+' outcome'+(s.unresolved_count===1?'':'s')+' unrecorded',
      start,end,state:'due',note:'Verify the roster outcome; attendance is unknown',id:s.id});
  }
  for(const s of cards){
    rows.push({lane:'eCard issuance',label:s.course_name||'Course',detail:(s.participants||[]).map(p=>p.name||'Name missing').join(', ')||String(s.people??'Unknown')+' recorded completions',start:null,end:null,state:'due',note:'Verify existing credential before issuance · class '+date(s.start_at),id:s.session_id});
  }
  for(const p of products){
    rows.push({lane:'eProducts',label:p.product_name||p.description||'Product',detail:[p.person_name,p.quantity!=null?'Qty '+p.quantity:'',p.order_status?'Order '+p.order_status:''].filter(Boolean).join(' · '),start:null,end:null,state:'waiting',note:'Recorded fulfillment queue; verify payment before delivery',id:p.session_id});
  }
  for(const c of work.filter(c=>c.lane==='doing')){
    rows.push({lane:'Development',label:c.title||'Work record',detail:'Board record · updated '+date(c.updated_at),start:null,end:null,state:'active',note:'Recorded in Doing; execution not independently verified',boardId:c.id});
  }
  return rows;
}

function timelineBuckets(rows,begin,end){
  const out={carry:[],timed:[],future:[]};
  for(const r of rows){
    if(r.start===null||(r.end??r.start)<=begin)out.carry.push(r);
    else if(r.start>=end)out.future.push(r);
    else out.timed.push(r);
  }
  return out;
}
function renderTimeline(){
  const host=$('operational-timeline');if(!host||!data)return;
  const now=Date.now(),hour=3600000,begin=Math.floor(now/hour)*hour-2*hour,end=begin+12*hour;
  const rows=timelineModel(data,now),lanes=['Training','Pre-class preparation','eCard issuance','Finalized paperwork','Billing','Claim monitoring','Requester email','eProducts','Purchasing','Marketing','Development'];
  const pct=t=>Math.max(0,Math.min(100,(t-begin)/(end-begin)*100));
  const colors={waiting:'#d6a23e',active:'#3979c6',planned:'#3979c6',due:'#c84e4e',unknown:'#75807b'};
  const clock=t=>new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'}).format(t);
  const ticks=Array.from({length:6},(_,i)=>'<span style="position:absolute;left:'+pct(begin+i*2*hour)+'%;white-space:nowrap">'+esc(clock(begin+i*2*hour))+'</span>').join('');
  const marker='<span aria-hidden="true" style="position:absolute;left:'+pct(now)+'%;top:0;bottom:0;border-left:2px solid #e05252;pointer-events:none;z-index:2"></span>';
  const link=r=>r.id?'/admin/all-classes.html?session='+encodeURIComponent(r.id):r.boardId?'/admin/production.html?card='+encodeURIComponent(r.boardId):'';
  const label=r=>r.label+(r.detail?' · '+r.detail:'');
  const description=r=>label(r)+' · '+r.note+(r.start!==null?' · '+date(new Date(r.start).toISOString()):'');
  const item=r=>{const href=link(r),body=esc(label(r))+'<small style="display:block;opacity:.82">'+esc(r.note)+'</small>';return href?'<a href="'+esc(href)+'">'+body+'</a>':body};
  const track='position:relative;min-height:24px;background:repeating-linear-gradient(90deg,transparent 0,transparent calc(16.666% - 1px),var(--line) calc(16.666% - 1px),var(--line) 16.666%)';
  const scroll=host.querySelector('.now-grid-scroll')?.scrollLeft||0;
  const open=new Set([...host.querySelectorAll('details[open][data-lane]')].map(d=>d.dataset.lane));
  const projection=validTimeline(data.timeline)?data.timeline:null;
  const fresh=!!projection&&data.timeline_state==='fresh'&&now-Date.parse(projection.checked_at)<=120000;
  const evidence=data.timeline_fulfillment??data;
  const cardTotal=Number.isInteger(evidence.ecards?.class_count)?evidence.ecards.class_count:null;
  const productsTotal=Number.isInteger(evidence.products?.item_count)?evidence.products.item_count:null;
  const overflow=(cardTotal!==null&&cardTotal>(evidence.ecards?.rows?.length??0))||
    (productsTotal!==null&&productsTotal>(evidence.products?.rows?.length??0));
  const coverage=(fresh?'Training and roster outcomes are current.':
    projection?'Training source stale; showing its last successful read.':'Training carryover unavailable; do not assume it is clear.')+
    (overflow?' Some fulfillment queues exceed the displayed rows; see their counts below.':'')+
    (data.timeline_fulfillment_stale?' Fulfillment or work-board data is not current.':'');
  host.innerHTML='<div class="now-timeline-head"><strong>OPERATIONS / NOW</strong><span>'+esc(clock(now))+' ET · '+(fresh?'Read '+esc(date(projection.checked_at)):'Source stale or unavailable')+'</span></div><p class="now-coverage">'+esc(coverage)+'</p><div class="now-grid-scroll"><div class="now-grid"><div class="now-grid-row now-axis"><b class="now-lane">Work lane</b><b class="now-carry">Carryover</b><div style="position:relative;font-size:11px">'+ticks+marker+'</div></div>'+lanes.map(lane=>{
    const laneRows=rows.filter(r=>r.lane===lane),{carry,timed,future}=timelineBuckets(laneRows,begin,end);
    const oldest=carry.filter(r=>r.end!==null).sort((a,b)=>a.end-b.end)[0];
    const count=carry.filter(r=>r.state==='due').length,summary=count?count+' due · '+carry.length+' total':carry.length+' waiting';
    const stack=carry.length?'<details data-lane="'+esc(lane)+'" '+(open.has(lane)?'open':'')+'><summary class="'+(count?'now-due':'now-wait')+'">'+esc(summary)+'<small>'+esc(carry[0].label)+(oldest?' · oldest '+esc(date(new Date(oldest.end).toISOString())):'')+'</small></summary>'+carry.map(r=>'<div class="now-queued" style="border-left-color:'+colors[r.state]+'">'+item(r)+'</div>').join('')+'</details>':'<span class="now-unknown">'+(lane==='Training'&&fresh?'None before window':'Not supplied')+'</span>';
    return '<div class="now-grid-row"><b class="now-lane">'+esc(lane)+'</b><div class="now-carry">'+stack+'</div><div class="now-tracks">'+(timed.length?timed.map(r=>{const left=pct(r.start),width=Math.min(100-left,Math.max(1,pct(r.end??r.start)-left));const href=link(r),tag=href?'a':'span';return '<div style="'+track+'">'+marker+'<'+tag+(href?' href="'+esc(href)+'"':'')+' title="'+esc(description(r))+'" aria-label="'+esc(description(r))+'" class="now-bar" style="left:'+left+'%;width:'+width+'%;background:'+colors[r.state]+';color:'+(r.state==='waiting'?'#161616':'#fff')+'">'+esc(r.label)+'</'+tag+'></div>'}).join(''):'<div style="'+track+'">'+marker+'<span class="now-unknown">'+(laneRows.length?'No timed record in window':'No verified records supplied')+'</span></div>')+(future.length?'<details data-lane="'+esc(lane+'-future')+'" '+(open.has(lane+'-future')?'open':'')+'><summary>'+future.length+' later</summary>'+future.map(r=>'<div class="now-queued">'+esc(date(new Date(r.start).toISOString()))+' · '+item(r)+'</div>').join('')+'</details>':'')+'</div></div>';
  }).join('')+'</div></div>';
  host.querySelector('.now-grid-scroll').scrollLeft=scroll;
}
function render(){document.querySelector('.statusbar').classList.toggle('warn',data.operations_state!=='connected');$('connection').textContent=data.operations_state==='connected'?'Operations read completed':'Operations source unavailable; showing what could be read';$('updated').textContent='Read '+date(data.generated_at)+' · checks every minute';
  $('ecard-count').textContent=data.ecards?.class_count??'—';$('product-count').textContent=data.products?.person_count??'—';renderPrompts();renderSchedule();renderHandoffs();renderProductionTrends();renderEvidence();if(!$('operational-timeline').contains(document.activeElement))renderTimeline();$('dashboard').inert=false;
}
function openDetail(title,html){$('detail-title').textContent=title;$('detail-body').innerHTML=html;if(!$('detail').open)$('detail').showModal()}
function queueDetail(queue){if(!data)return;const list=data[queue];if(!list){openDetail('Source unavailable','<p>No count is being assumed.</p>');return}if(queue==='ecards'){openDetail('Classes needing a card check',`<p class="micro">${esc(list.scope||'Recorded completions without linked eCard evidence; verify before issuing.')}</p>${(list.rows||[]).map(s=>`<div class="detail-row"><h3>${esc(s.course_name)} · ${esc(date(s.start_at))}</h3><p>${esc(s.people)} recorded completions · ${(s.participants||[]).map(p=>esc(p.name||'Name missing')).join(', ')}</p><a href="/admin/all-classes.html?session=${encodeURIComponent(s.session_id)}" target="_blank" rel="opener">Open roster ↗</a></div>`).join('')||'<p>No records in this queue.</p>'}${list.class_count>(list.rows||[]).length?'<p>Showing the 100 most recent classes.</p>':''}`)}else{openDetail('People awaiting eProducts',`<p class="micro">Recorded order and fulfillment queue. Check payment state before delivery.</p>${(list.rows||[]).map(p=>`<div class="detail-row"><h3>${esc(p.person_name||'Name missing')}</h3><p>${esc(p.product_name||p.description)} · ${esc(p.quantity)}<br>${esc((p.fulfillment_status||'').replace(/_/g,' '))} · Order ${esc(p.order_status)}</p><a href="/admin/all-classes.html?session=${encodeURIComponent(p.session_id)}" target="_blank" rel="opener">Open class ↗</a></div>`).join('')||'<p>No records in this queue.</p>'}`)}}
function actionDetail(id){const p=verifiedPrompts().find(x=>x.id===id);if(!p)return;const a=p.steps;openDetail(p.title,a?`<dl class="instructions"><dt>Where</dt><dd>${esc(a.where)}</dd><dt>Look for</dt><dd>${esc(a.look_for)}</dd><dt>Reply with</dt><dd>${esc(a.reply_with)}</dd><dt>Do not touch</dt><dd>${esc(a.do_not_touch)}</dd><dt>Why it matters</dt><dd>${esc(a.why)}</dd></dl><a class="primary" href="${esc(safeURL(p.href))}" target="_blank" rel="noopener">Open source record ↗</a>`:`<p>${esc(p.summary)}</p><a class="primary" href="${esc(safeURL(p.href))}" target="_blank" rel="noopener">Open bill ↗</a>`)}
async function load(){if(!LanderWareAdminAuth.get())return;if(loading)return;loading=true;const stamp=++version;controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),25000);$('refresh').disabled=true;try{const r=await LanderWareAdminAuth.fetch(API,{signal:controller.signal});const body=await r.json();if(stamp!==version)return;if(!r.ok)throw Error(body.error||'Read failed');data=keepTimeline(data,body);lastSuccess=Date.now();render();if(selectedClassId)showClass(selectedClassId)}catch(e){if(stamp!==version)return;$('connection').textContent=`Read failed. ${data?'Showing earlier data.':'No data loaded.'}`;document.querySelector('.statusbar').classList.add('warn');if(data){renderProductionTrends(true);data.timeline_state='stale';data.timeline_fulfillment_stale=true;if(!$('operational-timeline').contains(document.activeElement))renderTimeline();}else $('dashboard').inert=false;}finally{clearTimeout(timeout);if(stamp===version){loading=false;$('refresh').disabled=false}}}
function clearPrivateView(){version++;controller?.abort();classDetailVersion++;classDetailController?.abort();selectedClassId=null;classDetail=null;classDetailError='';loading=false;data=null;lastSuccess=0;$('dashboard').inert=true;['prompts','next-classes','class-focus','feed','reports','sources','cash','detail-body','agent-work','operational-timeline','production-trends-list'].forEach(id=>$(id).replaceChildren());$('class-focus').hidden=true;['class-count','ecard-count','product-count','handoff-count'].forEach(id=>$(id).textContent='—');if($('detail').open)$('detail').close();$('production-trends-status').textContent='Waiting for authenticated production data.';$('connection').textContent='Signed out';}
$('refresh').onclick=load;$('lock').onclick=()=>LanderWareAdminAuth.clear();$('fullscreen').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}catch{toast('Use your browser full screen control.')}};$('close-detail').onclick=()=>$('detail').close();
$('show-snoozed').onclick=()=>{const all=verifiedPrompts().filter(p=>isSnoozed(p.id));openDetail('Snoozed on this browser',all.map(p=>`<div class="detail-row"><h3>${esc(p.title)}</h3><p>Returns ${esc(date(new Date(snoozes[p.id]).toISOString()))}</p><button data-restore="${esc(p.id)}">Bring back now</button></div>`).join('')||'<p>No snoozed steps.</p>')};
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.classId)showClass(b.dataset.classId);if(b.hasAttribute('data-close-class')){classDetailVersion++;classDetailController?.abort();selectedClassId=null;classDetail=null;classDetailError='';renderSchedule()}if(b.dataset.queue)queueDetail(b.dataset.queue);if(b.dataset.action)actionDetail(b.dataset.action);if(b.dataset.view)$(b.dataset.view==='schedule'?'schedule-panel':'handoffs-panel').scrollIntoView({behavior:'smooth'});if(b.dataset.snooze){snoozes[b.dataset.snooze]=Date.now()+3600000;saveSnoozes();renderPrompts();toast('Back in an hour on this browser.')}if(b.dataset.restore){delete snoozes[b.dataset.restore];saveSnoozes();renderPrompts();$('detail').close()}});
function tick(){const now=new Date();if(data&&!$('operational-timeline').contains(document.activeElement))renderTimeline();$('date').textContent=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',weekday:'short',month:'short',day:'numeric'}).format(now);$('clock').textContent=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'}).format(now);$('heartbeat').textContent=lastSuccess?'Last successful read '+age(new Date(lastSuccess).toISOString()):'No successful read';if(lastSuccess&&Date.now()-lastSuccess>120000){$('connection').textContent='Stale · last successful read '+age(new Date(lastSuccess).toISOString());document.querySelector('.statusbar').classList.add('warn')}if(data?.finance?.state==='verified'&&(Date.now()-Date.parse(data.finance.observed_at)>12*3600000||Date.now()>=Date.parse(data.finance.expires_at))){data.finance={state:'unavailable',reason:'Cash snapshot expired.'};renderPrompts();renderEvidence()}}
const timeline=document.createElement('section');timeline.id='operational-timeline';timeline.className='panel';timeline.style.gridColumn='1 / -1';timeline.innerHTML='<p class="micro">Reading authenticated operations timeline…</p>'; $('dashboard').prepend(timeline); document.querySelectorAll('.evidence details').forEach(d=>d.open=true); tick();setInterval(tick,10000);setInterval(()=>{if(document.visibilityState==='visible')load()},60000);document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')load()});LanderWareAdminAuth.onLock(clearPrivateView);window.addEventListener('admin-auth-refresh',load);load();
})();
