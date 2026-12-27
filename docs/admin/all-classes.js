(() => {
  'use strict';
  const EASTERN_TIME_ZONE='America/New_York';
  const easternPartsFormatter=new Intl.DateTimeFormat('en-US',{timeZone:EASTERN_TIME_ZONE,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const easternOffsetFormatter=new Intl.DateTimeFormat('en-US',{timeZone:EASTERN_TIME_ZONE,timeZoneName:'longOffset'});

  function offsetMinutesAt(instant){
    const name=easternOffsetFormatter.formatToParts(instant).find(part=>part.type==='timeZoneName')?.value||'';
    const match=/^GMT([+-])(\d{2}):(\d{2})$/.exec(name);
    if(!match)throw Error(`Could not resolve ${EASTERN_TIME_ZONE} UTC offset.`);
    const minutes=Number(match[2])*60+Number(match[3]);
    return match[1]==='-'?-minutes:minutes;
  }
  function easternWallTimeIso(date,time){
    const dateMatch=/^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
    const timeMatch=/^(\d{2}):(\d{2})$/.exec(time);
    if(!dateMatch||!timeMatch)throw Error('Date and time must use YYYY-MM-DD and HH:MM.');
    const wanted={year:dateMatch[1],month:dateMatch[2],day:dateMatch[3],hour:timeMatch[1],minute:timeMatch[2]};
    const wallClockUtc=Date.UTC(Number(wanted.year),Number(wanted.month)-1,Number(wanted.day),Number(wanted.hour),Number(wanted.minute));
    const offsets=new Set([-2,-1,0,1,2].map(days=>offsetMinutesAt(new Date(wallClockUtc+days*86400000))));
    const matches=[];
    for(const offset of offsets){
      const instant=new Date(wallClockUtc-offset*60000);
      const actual=Object.fromEntries(easternPartsFormatter.formatToParts(instant).filter(part=>wanted[part.type]!==undefined).map(part=>[part.type,part.value]));
      if(Object.keys(wanted).every(key=>actual[key]===wanted[key]))matches.push(offset);
    }
    if(matches.length!==1)throw Error(matches.length?'That Eastern time occurs twice because daylight saving time ends. Choose another time.':'That Eastern time does not exist because daylight saving time begins. Choose another time.');
    const offset=matches[0],sign=offset<0?'-':'+';
    return `${date}T${time}:00${sign}${String(Math.floor(Math.abs(offset)/60)).padStart(2,'0')}:${String(Math.abs(offset)%60).padStart(2,'0')}`;
  }
  function buildManualClassRecord(values,identity={}){
    return {id:identity.id||`hs-${Date.now().toString(36)}-${crypto.getRandomValues(new Uint32Array(1))[0].toString(36)}`,source:'hot_sync_manual',status:'committed',visibility:values.visibility,course_key:values.courseKey.trim(),course_display_name:values.course.trim(),start:easternWallTimeIso(values.date,values.start),end:easternWallTimeIso(values.date,values.end),capacity:Number(values.capacity)||null,client_name:values.client.trim(),location_name:values.location.trim(),instructor:values.instructor.trim()||'Brian',notes:values.notes.trim(),created_at:identity.createdAt||new Date().toISOString(),needs_class_report_absorption:true};
  }
  // A successful detail response may explicitly say that the roster is unknown.
  function rosterState(row){
    if(row?.count_available!==true||row?.roster_available!==true)return 'unknown';
    if(!Array.isArray(row.participants)||!Number.isInteger(row.participant_count)||row.participant_count<0||row.participants.length!==row.participant_count)return 'inconsistent';
    if(row.source_observed_at) {
      const observed=Date.parse(row.source_observed_at);
      if(!Number.isFinite(observed)||observed>Date.now()+300000||Date.now()-observed>3600000)return 'unknown';
    }
    if(!Array.isArray(row.registration_ids)||row.registration_ids.length!==row.participant_count)return 'inconsistent';
    const ids=new Set(row.registration_ids);
    if(ids.size!==row.participant_count||row.participants.some(p=>!p?.registration_id||!ids.delete(p.registration_id)))return 'inconsistent';
    return 'current';
  }
  function canUseRoster(row,detailReady,kind){
    if(!detailReady||rosterState(row)!=='current')return false;
    return kind==='official'?row.status==='completed':row.participants.length>0;
  }
  function assignmentLabels(row){
    const assignment=row?.instructor_assignment;
    const state=assignment?.state;
    const name=assignment?.lead_name;
    const lead=state==='assigned'&&name ? name
      : state==='assignment_conflict'?'Assignment conflict — verify'
      : state==='inactive_lead_review'&&name?name+' (inactive — verify)'
      : state==='unassigned'?'Unassigned':'Not verified';
    const list=Array.isArray(assignment?.assistants)?assignment.assistants.map(p=>p.name+(p.active?'':' (inactive — verify)')):[];
    if(assignment?.assistants_state!=='verified')list.push('Assistant assignments not fully verified');
    return [lead,list.join(', ')||'None assigned'];
  }
  const MAX_ROSTER_AGE=5*60000;
  function rosterDetailCurrent(ready,id,request,now=Date.now()){
    return Boolean(ready&&ready.id===id&&ready.request===request&&Number.isFinite(ready.loadedAt)&&
      now>=ready.loadedAt&&now-ready.loadedAt<MAX_ROSTER_AGE);
  }
  if(typeof module==='object'&&module.exports){module.exports={EASTERN_TIME_ZONE,easternWallTimeIso,buildManualClassRecord,rosterState,canUseRoster,rosterDetailCurrent,assignmentLabels};return}
  // The Dockmaster finally gave the owner the whole harbor ledger, not merely one customer's berth.
  const API='https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/canonical-session-workspace';
  const HOT_SYNC_API='https://schedule.910cpr.com/admin/hot-sync';
  const $=id=>document.getElementById(id);
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const key=()=>LanderWareAdminAuth.get()||'';
  const etDate=value=>new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(value));
  const niceDate=value=>new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',weekday:'short',month:'short',day:'numeric',year:'numeric'}).format(new Date(value));
  const niceTime=value=>new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'}).format(new Date(value));
  let sessions=[],selectedId=new URLSearchParams(location.search).get('session')||'',monthCursor=new Date(),filter='upcoming',queuedFile=null,selectionRequest=0,readyRoster=null,rosterTimer=null; monthCursor.setDate(1);

  function isoDate(date){return `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`}
  function addDays(date,n){const d=new Date(date);d.setDate(d.getDate()+n);return d}
  function selected(){return sessions.find(row=>row.session_id===selectedId)}
  function setStatus(text,cls=''){ $('loadStatus').textContent=text;$('loadStatus').className=`status ${cls}` }
  function safeCsv(value){const s=String(value??'');return /[",\n]/.test(s)?`"${s.replaceAll('"','""')}"`:s}
  function download(name,text,type='text/csv'){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;document.body.appendChild(a);a.click();URL.revokeObjectURL(a.href);a.remove()}
  function clearRosterReadiness(){
    readyRoster=null;
    clearTimeout(rosterTimer);
    for(const id of ['officialRoster','ecardImport','preRoster']) $(id).disabled=true;
  }
  function readyFor(row,kind){
    const ok=canUseRoster(row,rosterDetailCurrent(readyRoster,selectedId,selectionRequest),kind);
    if(!ok&&readyRoster&&(!rosterDetailCurrent(readyRoster,selectedId,selectionRequest)||rosterState(row)!=='current')){
      clearRosterReadiness();
      $('rosterNotice').textContent='Roster verification expired or changed. Reopen the class to verify its details.';
      $('rosterNotice').className='notice warning';
    }
    return ok;
  }
  function renderFacts(row){
    const [lead,assistants]=assignmentLabels(row);
    $('classFacts').innerHTML=[["Date",niceDate(row.start_at)],["Time",niceTime(row.start_at)+'–'+niceTime(row.end_at)],
      ["Location",row.location_name],["Client",row.organization_name||'910CPR'],
      ["Participants",CanonicalSessionModel.countLabel(row)],["Lead instructor",lead],["Assistants",assistants],
      ["Source",row.source||'Unknown'],["External class",row.external_class_id||'—'],["Session ID",row.session_id]]
      .map(([a,b])=>'<div class="fact"><span>'+esc(a)+'</span><b>'+esc(b)+'</b></div>').join('');
  }
  function printRoster(official=false){const row=selected();if(!readyFor(row,official?'official':'pre'))return;const people=CanonicalSessionModel.participantRows(row);const title=official?'OFFICIAL COURSE ROSTER':'PRE-CLASS ATTENDANCE ROSTER';const body=people.map((p,i)=>`<tr><td>${i+1}</td><td>${esc(p.display_name)}</td><td>${esc(p.email||'')}</td><td></td><td></td></tr>`).join('');const w=window.open('','_blank');if(!w)return;const [lead,assistants]=assignmentLabels(row);w.document.write(`<!doctype html><title>${title}</title><style>body{font:12px Arial;margin:24px}h1{font-size:20px}table{width:100%;border-collapse:collapse}th,td{border:1px solid #333;padding:8px;text-align:left}.meta{margin-bottom:18px}</style><h1>${title}</h1><div class="meta"><b>${esc(row.course_name)}</b><br>${esc(niceDate(row.start_at))} · ${esc(niceTime(row.start_at))}<br>${esc(row.location_name)} · ${esc(row.organization_name||'910CPR')}<br>Lead: ${esc(lead)} · Assistants: ${esc(assistants)}<br>Session: ${esc(row.session_id)}</div><table><thead><tr><th>#</th><th>Name</th><th>Email</th><th>${official?'Result / Score':'Present'}</th><th>${official?'eCard / Credential':'Notes'}</th></tr></thead><tbody>${body||'<tr><td colspan="5">No participants recorded.</td></tr>'}</tbody></table>`);w.document.close();w.focus();w.print()}
  function exportEcards(){const row=selected();if(!readyFor(row,'ecard'))return;const people=CanonicalSessionModel.participantRows(row);const csv=['First Name,Last Name,Email,Course Date,Course,Session ID',...people.map(p=>[p.first_name,p.last_name,p.email,etDate(row.start_at),row.course_name,row.session_id].map(safeCsv).join(','))].join('\r\n');download(`ecard-import-${etDate(row.start_at)}-${row.session_id}.csv`,csv)}

  function cardLabel(person){const cards=Array.isArray(person.credentials)?person.credentials:[];return cards.length?cards.map(card=>`<span class="ecard-chip" title="${esc(card.credential_type||'Credential')} · ${esc(card.status||'unknown')}">${esc(card.credential_number||'Number pending')}</span>`).join(' '):'<span class="muted">Not recorded</span>'}
  function renderDocuments(documents){$('documents').innerHTML=documents.length?documents.map(doc=>`<article class="document-row"><div><strong>${esc(doc.file_name)}</strong><span>${esc(doc.document_type||'class file')} · ${esc(doc.content_type||'file')} · ${doc.file_size?Math.ceil(doc.file_size/1024)+' KB':'size unknown'}${doc.archived_to_synology?' · Synology archived':''}</span></div><button class="btn" type="button" data-view-document="${esc(doc.id)}">View</button><button class="btn" type="button" data-download-document="${esc(doc.id)}">Download</button></article>`).join(''):'<div class="empty">No files are attached to this class.</div>';$('documents').querySelectorAll('[data-view-document]').forEach(button=>button.onclick=()=>openDocument(button.dataset.viewDocument,false));$('documents').querySelectorAll('[data-download-document]').forEach(button=>button.onclick=()=>openDocument(button.dataset.downloadDocument,true))}
  async function openDocument(documentId,downloadFile){const popup=window.open('','_blank');try{const response=await LanderWareAdminAuth.fetch(`${API}?action=document&session_id=${encodeURIComponent(selectedId)}&document_id=${encodeURIComponent(documentId)}`),body=await response.json();if(!response.ok)throw Error(body.error||`HTTP ${response.status}`);const url=new URL(body.document.url);if(downloadFile)url.searchParams.set('download',body.document.file_name||'class-document');if(popup)popup.location=url.href;else window.open(url.href,'_blank')}catch(error){if(popup)popup.close();$('intakeStatus').textContent=`Could not open file: ${error.message}`;$('intakeStatus').className='status bad'}}
  function renderIntake(intake){const rows=intake.proposals||[];if(!rows.length){$('intakeResults').innerHTML=`<div class="notice warning">Original attached. This ${esc(intake.parser_status)} file needs text extraction or manual review.</div>`;return}$('intakeResults').innerHTML=`<div class="notice">${rows.length} row${rows.length===1?'':'s'} parsed. Clear matches are shown; nothing was silently written over a person or eCard.</div><div class="proposal-list">${rows.map(row=>`<article class="proposal ${esc(row.match_status)}"><strong>${esc(row.name||[row.first_name,row.last_name].filter(Boolean).join(' ')||row.email||`Row ${row.row}`)}</strong><span>${esc(row.email||'No email')} · eCard ${esc(row.ecard||'not found')}</span><b>${esc(row.match_status)}${row.warning?' · '+esc(row.warning):''}</b></article>`).join('')}</div>`}
  async function parseIntake(){const row=selected(),paste=$('intakePaste').value.trim(),file=queuedFile||$('intakeFile').files?.[0];if(!row||(!file&&!paste)){$('intakeStatus').textContent='Choose a file or paste data first.';$('intakeStatus').className='status bad';return}const form=new FormData();if(file)form.append('file',file);if(paste)form.append('pasted_text',paste);$('parseIntake').disabled=true;$('intakeStatus').textContent='Attaching original and parsing…';try{const response=await LanderWareAdminAuth.fetch(`${API}?action=intake&session_id=${encodeURIComponent(row.session_id)}`,{method:'POST',body:form}),body=await response.json();if(!response.ok)throw Error(body.error||`HTTP ${response.status}`);$('intakeStatus').textContent='Attached and parsed for review.';$('intakeStatus').className='status good';renderIntake(body.intake);queuedFile=null;$('intakeFile').value='';$('intakePaste').value='';await selectClass(row.session_id)}catch(error){$('intakeStatus').textContent=`Could not attach: ${error.message}`;$('intakeStatus').className='status bad'}finally{$('parseIntake').disabled=false}}

  function renderCalendar(){const year=monthCursor.getFullYear(),month=monthCursor.getMonth(),first=new Date(year,month,1),start=addDays(first,-first.getDay()),today=isoDate(new Date());$('monthTitle').textContent=first.toLocaleDateString('en-US',{month:'long',year:'numeric'});let html='';for(let i=0;i<42;i++){const d=addDays(start,i),dayKey=isoDate(d),rows=sessions.filter(s=>etDate(s.start_at)===dayKey);html+=`<div class="day ${d.getMonth()===month?'':'other'} ${dayKey===today?'today':''}"><div class="daynum">${d.getDate()}</div>${rows.map(s=>`<button class="event ${s.status==='completed'?'completed':''} ${s.session_id===selectedId?'selected':''}" data-id="${esc(s.session_id)}" title="${esc(s.course_name)} · ${esc(niceTime(s.start_at))}">${esc(niceTime(s.start_at))} ${esc(s.course_name)}</button>`).join('')}</div>`}$('calendar').innerHTML=html;$('calendar').querySelectorAll('[data-id]').forEach(b=>b.onclick=()=>selectClass(b.dataset.id))}
  function filteredSessions(){const q=$('search').value.trim().toLowerCase(),now=Date.now();return sessions.filter(s=>{const past=new Date(s.start_at).getTime()<now;if(filter==='upcoming'&&past)return false;if(filter==='past'&&!past)return false;const hay=[s.course_name,s.location_name,s.organization_name,s.external_class_id,...CanonicalSessionModel.participantRows(s).flatMap(p=>[p.display_name,p.email])].join(' ').toLowerCase();return !q||hay.includes(q)}).sort((a,b)=>filter==='past'?b.start_at.localeCompare(a.start_at):a.start_at.localeCompare(b.start_at))}
  function renderList(){const rows=filteredSessions();$('classCount').textContent=String(rows.length);$('classList').innerHTML=rows.map(s=>`<button class="class-row ${s.session_id===selectedId?'selected':''}" data-list-id="${esc(s.session_id)}"><b>${esc(s.course_name)}</b><span>${esc(niceDate(s.start_at))} · ${esc(niceTime(s.start_at))} · ${esc(s.location_name)}</span><span>${CanonicalSessionModel.countLabel(s)} participants · ${esc(s.organization_name||s.source||'910CPR')}</span></button>`).join('')||'<div class="empty">No matching classes.</div>';$('classList').querySelectorAll('[data-list-id]').forEach(b=>b.onclick=()=>selectClass(b.dataset.listId))}
  async function selectClass(id){clearRosterReadiness();selectedId=id;const request=++selectionRequest;const row=selected();if(!row)return;$('emptyDetail').hidden=true;$('classDetail').hidden=false;$('detailTitle').textContent=row.course_name;$('detailState').textContent=row.status.toUpperCase();renderFacts(row);$('rosterNotice').className='notice';$('rosterNotice').textContent='Loading participant credentials…';$('roster').innerHTML='<div class="empty">Loading roster details…</div>';$('documents').innerHTML='<div class="empty">Loading attached files…</div>';$('intakeResults').replaceChildren();$('intakeStatus').textContent='';$('officialRoster').disabled=true;$('ecardImport').disabled=true;$('preRoster').disabled=true;$('finalizedNotice').hidden=row.status!=='completed';$('dayRecord').href=`/admin/admin-port.html?date=${encodeURIComponent(etDate(row.start_at))}`;history.replaceState(null,'',`${location.pathname}?session=${encodeURIComponent(id)}`);renderCalendar();renderList();try{const response=await LanderWareAdminAuth.fetch(`${API}?session_id=${encodeURIComponent(id)}`),body=await response.json();if(!response.ok)throw Error(body.error||`HTTP ${response.status}`);if(request!==selectionRequest||selectedId!==id||!key())return;if(body.session?.session_id!==id)throw Error('Roster response did not match the selected class');Object.assign(row,body.session);renderFacts(row);const state=rosterState(row);const people=state==='current'?CanonicalSessionModel.participantRows(row):[];if(state==='current'){
      readyRoster={request,id,loadedAt:Date.now()};
      const sourceExpires=row.source_observed_at?Date.parse(row.source_observed_at)+3600001:Infinity;
      rosterTimer=setTimeout(()=>{if(readyRoster?.request===request){clearRosterReadiness();$('rosterNotice').textContent='Roster verification expired. Reopen the class to verify its details.';$('rosterNotice').className='notice warning'}},Math.max(0,Math.min(MAX_ROSTER_AGE,sourceExpires-Date.now())));
    }$('rosterNotice').className=state==='current'?'notice':'notice warning';$('rosterNotice').textContent=state==='unknown'?'Roster unavailable: participant count has not been verified.':state==='inconsistent'?'Roster unavailable: participant count and rows disagree.':people.length?`${people.length} active participant${people.length===1?'':'s'} in the canonical roster.`:'No active participants are attached to this class.';$('roster').innerHTML=`<div class="roster-head"><div>#</div><div>Name</div><div>Email</div><div>eCard / Credential</div><div>Status</div></div>${people.map((p,i)=>`<div class="person"><div>${i+1}</div><div><a class="person-link" href="/admin/person-record.html?id=${encodeURIComponent(p.customer_id)}"><strong>${esc(p.display_name)}</strong></a></div><div>${esc(p.email||'—')}</div><div>${cardLabel(p)}</div><div>${esc(p.registration_status)}</div></div>`).join('')}`;renderDocuments(body.documents||[]);$('officialRoster').disabled=!canUseRoster(row,rosterDetailCurrent(readyRoster,id,request),'official');$('ecardImport').disabled=!canUseRoster(row,rosterDetailCurrent(readyRoster,id,request),'ecard');$('preRoster').disabled=!canUseRoster(row,rosterDetailCurrent(readyRoster,id,request),'pre')}catch(error){if(request!==selectionRequest||selectedId!==id||!key())return;$('rosterNotice').textContent=`Could not load roster details: ${error.message}`;$('rosterNotice').className='notice warning';$('documents').innerHTML='<div class="empty">Attached files could not be loaded.</div>'}}

  async function load(){clearRosterReadiness();const generation=++selectionRequest;if(!key()){ $('authGate').hidden=false;setStatus('Authentication required.','bad');return }setStatus('Loading canonical classes…');const from=addDays(new Date(),-183),to=addDays(from,366);try{const r=await LanderWareAdminAuth.fetch(`${API}?from=${isoDate(from)}&to=${isoDate(to)}`,{cache:'no-store',headers:{'X-Hot-Sync-Admin-Key':key()}});if(generation!==selectionRequest||!key())return;if(r.status===401){LanderWareAdminAuth.clear();throw Error('Authentication failed')}const j=await r.json();if(!r.ok)throw Error(j.error||`HTTP ${r.status}`);if(generation!==selectionRequest||!key())return;sessions=j.sessions||[];$('authGate').hidden=true;setStatus(`${sessions.length} canonical classes loaded · ${new Date(j.generated_at).toLocaleTimeString()}`,'good');renderCalendar();renderList();if(selectedId&&selected()){selectClass(selectedId);requestAnimationFrame(()=>$('classDetail').scrollIntoView({block:'start'}))}}catch(e){if(generation!==selectionRequest)return;setStatus(`Could not load classes: ${e.message}`,'bad');$('authGate').hidden=Boolean(key())}}
  async function saveClass(){const required=[['course','Course'],['date','Date'],['start','Start time'],['end','End time'],['client','Client / Agency'],['location','Location']],missing=required.filter(([id])=>!$(id).value.trim()).map(x=>x[1]);if(missing.length){$('saveStatus').textContent=`Missing: ${missing.join(', ')}`;$('saveStatus').className='status bad';return}const values={visibility:$('visibility').value,courseKey:$('courseKey').value,course:$('course').value,date:$('date').value,start:$('start').value,end:$('end').value,capacity:$('capacity').value,client:$('client').value,location:$('location').value,instructor:$('instructor').value,notes:$('notes').value};let record;try{record=buildManualClassRecord(values)}catch(e){$('saveStatus').textContent=`Not saved: ${e.message}`;$('saveStatus').className='status bad';return}$('saveStatus').textContent='Saving…';try{const r=await LanderWareAdminAuth.fetch(HOT_SYNC_API,{method:'POST',headers:{'Content-Type':'application/json','X-Hot-Sync-Admin-Key':key()},body:JSON.stringify(record)}),j=await r.json().catch(()=>({}));if(!r.ok)throw Error(j.error||j.message||`HTTP ${r.status}`);$('saveStatus').textContent='Saved. The class now blocks conflicting availability.';$('saveStatus').className='status good';await load()}catch(e){$('saveStatus').textContent=`Not saved: ${e.message}`;$('saveStatus').className='status bad'}}

  $('unlock').onclick=()=>{const value=$('adminKey').value.trim();if(value){LanderWareAdminAuth.set(value);$('adminKey').value='';load()}};$('adminKey').onkeydown=e=>{if(e.key==='Enter')$('unlock').click()};$('lock').onclick=()=>{selectionRequest++;clearRosterReadiness();LanderWareAdminAuth.clear();sessions=[];selectedId='';$('authGate').hidden=false;$('classDetail').hidden=true;$('emptyDetail').hidden=false;renderCalendar();renderList();setStatus('Owner workspace locked.')};$('prev').onclick=()=>{monthCursor.setMonth(monthCursor.getMonth()-1);renderCalendar()};$('next').onclick=()=>{monthCursor.setMonth(monthCursor.getMonth()+1);renderCalendar()};$('today').onclick=()=>{monthCursor=new Date();monthCursor.setDate(1);renderCalendar()};$('search').oninput=renderList;document.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{document.querySelectorAll('[data-filter]').forEach(x=>x.classList.remove('active'));b.classList.add('active');filter=b.dataset.filter;renderList()});$('newClass').onclick=()=>{$('newClassPanel').hidden=false;$('date').value=isoDate(new Date());$('newClassPanel').scrollIntoView({behavior:'smooth'})};$('closeNew').onclick=()=>{$('newClassPanel').hidden=true};$('saveClass').onclick=saveClass;$('preRoster').onclick=()=>printRoster(false);$('officialRoster').onclick=()=>printRoster(true);$('ecardImport').onclick=exportEcards;$('parseIntake').onclick=parseIntake;$('intakeFile').onchange=()=>{queuedFile=$('intakeFile').files?.[0]||null;$('intakeStatus').textContent=queuedFile?`${queuedFile.name} ready to attach.`:''};for(const type of ['dragenter','dragover'])$('dropZone').addEventListener(type,event=>{event.preventDefault();$('dropZone').classList.add('dragging')});for(const type of ['dragleave','drop'])$('dropZone').addEventListener(type,event=>{event.preventDefault();$('dropZone').classList.remove('dragging')});$('dropZone').addEventListener('drop',event=>{queuedFile=event.dataTransfer?.files?.[0]||null;$('intakeStatus').textContent=queuedFile?`${queuedFile.name} ready to attach.`:''});renderCalendar();renderList();load();
LanderWareAdminAuth.onLock(()=>{selectionRequest++;clearRosterReadiness();sessions=[];selectedId='';$('authGate').hidden=false;$('classDetail').hidden=true;$('emptyDetail').hidden=false;['classFacts','roster','rosterNotice'].forEach(id=>$(id).replaceChildren());$('detailTitle').textContent='Choose a class';$('detailState').textContent='No selection';renderCalendar();renderList();setStatus('Enter your LanderWare owner key.');});window.addEventListener('admin-auth-refresh',load);
})();
