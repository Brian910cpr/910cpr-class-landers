import {conditionApplies,checkoutSelection,escapeCheckoutText as esc} from './checkout-profile.js';
import {legacySkillsReceipt} from './checkout-receipt.js';

const API='https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/public-registration/generic';
const app=document.getElementById('app'),params=new URLSearchParams(location.search);
const money=n=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(n/100);
const originalSelection=Object.fromEntries([...params].filter(([k])=>['session','course','date','startTime','instructor','location','skillsContext'].includes(k)));
const selectionKey='native-checkout:'+JSON.stringify(Object.entries(originalSelection).sort());
let key='',model,receipt,busy=false,studentCount=0;
const billingField=/^(?:promo|billing)(?:_?(?:code|Code))?$/;
// Official AHA student materials for these verified instructor-led profiles.
const blsBooks={
 title:'2025 AHA BLS Provider Manual',sku:'25-3102',
 print:'bls-provider-manual',ebook:'bls-provider-manual-ebook50210132'
};
const heartsaverBooks={
 title:'AHA Heartsaver First Aid CPR AED Student Workbook',
 print:'heartsaver-first-aid-cpr-aed-student-workbook',ebook:'heartsaver%C2%AE-first-aid-cpr-aed-student-ebook50210194'
};
const classBooks=new Map([
 ['native_bls_209806_v1',blsBooks],['native_bls_359474_v1',blsBooks],
 ['native_heartsaver_209809_draft',heartsaverBooks]
]);
function isOrderableManual(choice,book){
 return book?.sku==='25-3102'&&choice?.available===true&&choice.amountCents>0&&
  choice.bindings?.manualChoice==='ebook'&&choice.manufacturer_sku===book.sku&&
  choice.catalog_keys?.length===1&&choice.catalog_keys[0]==='aha_bls_provider_manual_ebook';
}
function manualLinks(profile,index){
 const b=classBooks.get(profile.profileKey);
 if(!b)return '';
 const links=[['eBook','ebooks.heart.org/product/'+b.ebook],['Print book','shopcpr.heart.org/'+b.print]].map(([label,path])=>`<li><a href="https://${path}" target="_blank" rel="noopener noreferrer">${label} from AHA</a></li>`).join('');
 const choices=profile.optionGroups.flatMap(g=>g.choices);
 const hasOwn=choices.some(c=>c.available&&c.bindings?.manualChoice==='own-copy');
 const canBuy=choices.some(c=>isOrderableManual(c,b));
 const preferences=hasOwn?'':`<fieldset class="option-group material-preference"><legend>Course materials</legend><label class="choice"><input type="radio" name="manual-preference-${index}" data-manual-preference><span>I have my own copy</span></label><label class="choice"><input type="radio" name="manual-preference-${index}" data-manual-preference><span>I’ll get a copy directly from AHA</span></label></fieldset>`;
 const note=canBuy?'Books purchased directly from AHA are billed separately.':'The eBook isn’t available through 910CPR checkout right now. Books aren’t added to your registration total. Use an official AHA link if you need a copy.';
 return `${preferences}<aside class="material-link">${stepIcon('M4 4h7v15H4z M13 4h7v15h-7z')}<div><strong>${b.title}</strong><ul class="manual-links">${links}</ul><small>${note}</small></div></aside>`;
}
function copyOptions(source,selector){
 if(receipt||busy)return;
 const from=[...source.querySelectorAll(selector)].filter(el=>!el.disabled);
 for(const target of cards())if(target!==source)for(const to of target.querySelectorAll(selector)){
  if(to.disabled)continue;
  const match=from.find(el=>selector==='[data-choice]'?el.value===to.value:el.dataset.field===to.dataset.field);
  if(!match)continue;
  if(to.type==='radio'||to.type==='checkbox'){if(to.type==='checkbox'||match.checked)to.checked=match.checked;}
  else to.value=match.value;
 }
 update();
}
function updateCopyButtons(){
 for(const card of cards())for(const button of card.querySelectorAll('[data-copy]')){
  const el=card.querySelector(button.dataset.copy==='billing'?'[data-billing-field]':'[data-choice]:not(:disabled)');
  button.hidden=!!receipt||cards().length<2||!el||(button.dataset.copy==='billing'&&!el.value.trim());
 }
}
function stepIcon(path){return `<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg>`;}
function stored(name){try{return sessionStorage.getItem(name)||'';}catch{return '';}}
function save(name,value){try{sessionStorage.setItem(name,value);}catch{/* The active page still retains its receipt. */}}
function message(text){const el=document.getElementById('status');if(el)el.textContent=text;}
function announceSize(){if(params.get('embed')==='1')parent.postMessage({type:'landerware:checkout-size',sessionId:params.get('session'),height:document.documentElement.scrollHeight},location.origin);}
async function request(action,body,query={}){
 const url=new URL(API+'/'+action);for(const [k,v] of Object.entries(query))url.searchParams.set(k,v);
 const r=await fetch(url,{method:body?'POST':'GET',headers:{...(body?{'content-type':'application/json'}:{}),...(key?{'idempotency-key':key}:{})},...(body?{body:JSON.stringify(body)}:{}),redirect:'error',signal:AbortSignal.timeout(30000)});
 const p=await r.json();if(!r.ok||p.ok===false)throw Error(p.error||'service_unavailable');return p;
}
const errors={sms_phone:'Enter a valid US mobile number or leave both text options unchecked.',ambiguous_saved_reservation:'More than one saved registration matches this time. Contact 910CPR before reserving or paying again.',session_not_available:'This time is no longer available. Please choose another time.',calendar_refresh_required:'Please return to the calendar and select a current time.',profile_changed:'Course options changed. Reload this page before continuing.',hold_expired:'Your reservation hold expired. Please select a time again.',required_document_missing:'Upload the required document before proceeding.',document_storage_pending:'The file was not received. Retry the upload. For optional files, you may remove the file and bring it to class.',invalid_document:'Choose a supported file within the displayed size limit.',option_unavailable:'That option is currently unavailable. Please choose another.',insufficient_seats:'There are not enough seats for this selection.',idempotency_conflict:'This saved reservation has different details. Return to the calendar to make another selection.',payment_processing:'Payment is processing. Check payment status before trying again.',payment_reconciliation_required:'Payment needs review. Please contact 910CPR before trying again.',payment_unavailable:'Secure payment is temporarily unavailable. Your saved hold has not been charged.',native_registration_unavailable:'Online checkout is not available for this class yet.'};
function errorText(e){return errors[e.message]||'We could not complete that step. Your payment is not confirmed. Please retry or contact 910CPR.';}

const rosterKeys=['first_name','last_name','email','phone'];
function parseRoster(raw,definitions,existingEmails,available){
 if(!raw.trim()||raw.length>32000)throw Error('Paste between 1 and 32,000 characters of roster text.');
 const source=raw.replace(/^\uFEFF/,'').replace(/\r\n?/g,'\n');
 const delimiter=source.split('\n',1)[0].includes('\t')?'\t':',';
 const records=[];let fields=[],field='',quoted=false,afterQuote=false;
 const pushField=()=>{fields.push(field.trim());field='';afterQuote=false;};
 function pushRow(){pushField();if(fields.some(Boolean))records.push(fields);fields=[];}
 for(let i=0;i<source.length;i++){
  const ch=source[i];
  if(quoted){if(ch==='"'){if(source[i+1]==='"'){field+='"';i++;}else{quoted=false;afterQuote=true;}}else field+=ch;continue;}
  if(ch===delimiter){pushField();continue;}if(ch==='\n'){pushRow();continue;}
  if(afterQuote){if(ch===' ')continue;throw Error('Check the quoted values in your roster.');}
  if(ch==='"'){if(field.trim())throw Error('Check the quoted values in your roster.');field='';quoted=true;}
  else field+=ch;
 }
 if(quoted)throw Error('A quoted value in your roster was not closed.');pushRow();
 const header=records[0]?.map(x=>x.toLowerCase().replace(/[^a-z]/g,''));
 if(header?.[0]==='firstname'&&header[1]==='lastname'&&header[2]==='email'&&
    (header.length===3||header.length===4&&['phone','mobile','mobilephone'].includes(header[3])))records.shift();
 if(!records.length)throw Error('No student rows were found.');
 if(records.length>available)throw Error('You can add '+available+' more student'+(available===1?'':'s')+' to this checkout.');
 const seen=new Set(existingEmails.map(x=>x.trim().toLowerCase()).filter(Boolean));
 return records.map((cols,i)=>{
  const [first_name,last_name,email,phone='']=cols, row=i+1;
  if(cols.length<3||cols.length>4||!first_name||!last_name||!email||!(/^[^\s@]+@[^\s@]+\.[^\s@]+$/).test(email))
   throw Error('Student row '+row+': enter first name, last name, a valid email and, if needed, phone.');
  if(seen.has(email.toLowerCase()))throw Error('Student row '+row+': that email is already on this roster.');
  seen.add(email.toLowerCase());
  const result={first_name,last_name,email,phone};
  for(const k of rosterKeys){
   const def=definitions.find(f=>f.key===k);
   const value=result[k];
   if(typeof value==='string'&&/[\u0000-\u001F\u007F]/.test(value))throw Error('Student row '+row+': keep each value on a single line.');
   if(def&&value.length>def.max_length)throw Error('Student row '+row+': '+def.label+' is too long.');
   if(def?.required&&!value)throw Error('Student row '+row+': '+def.label+' is required.');
  }
  return result;
 });
}
async function readRosterFile(file){
 if(!/\.(?:csv|tsv)$/i.test(file.name))throw Error('Choose a CSV or TSV file. PDFs and scans are not supported.');
 if(!file.size||file.size>128000)throw Error('Choose a roster file between 1 byte and 128 KB.');
 let value;
 try{value=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());}
 catch{throw Error('This file could not be read. Save the roster as UTF-8 CSV or TSV and try again.');}
 if(!value.trim()||value.length>32000)throw Error('Use a roster with between 1 and 32,000 characters.');
 return value;
}
function wireRosterImport(){
 const box=document.getElementById('roster-import');
 if(!box||!rosterKeys.slice(0,3).every(k=>model.profile.fields.some(f=>f.key===k)))return;
 const paste=document.getElementById('roster-paste'),list=document.getElementById('roster-preview'),notice=document.getElementById('roster-notice');
 const preview=document.getElementById('roster-review'),commit=document.getElementById('roster-apply');
 const chooser=document.getElementById('roster-file');
 let reviewedText=null,fileVersion=0;
 box.hidden=false;
 function reset(){reviewedText=null;list.replaceChildren();commit.disabled=true;notice.textContent='';}
 function prepare(){
  const current=cards();
  const first=current.length===1?current[0]:null;
  const reuse=first&&!Object.values(inputs(first)).some(v=>typeof v==='boolean'?v:String(v).trim())&&
   !Array.from(first.querySelectorAll('[data-upload]')).some(el=>el.files.length)&&
   JSON.stringify([...selected(first)].sort())===JSON.stringify([...model.profile.defaultChoices].sort())?first:null;
  const capacity=model.session?.remainingSeats;
  const limit=Number.isInteger(capacity)?Math.min(capacity,model.profile.maxStudents):model.profile.maxStudents;
  return {reuse,rows:parseRoster(paste.value,model.profile.fields,current.map(c=>inputs(c).email||''),Math.max(0,limit-current.length+(reuse?1:0)))};
 }
 paste.addEventListener('input',()=>{fileVersion++;reset();});
 chooser?.addEventListener('change',async()=>{
  const version=++fileVersion,file=chooser.files[0];
  chooser.value='';
  if(!file||receipt||busy)return;
  reset();
  try{
   const value=await readRosterFile(file);
   if(version!==fileVersion||receipt||busy)return;
   reset();paste.value=value;
   notice.textContent='File read locally. Select Preview roster to check the rows.';
  }catch(e){if(version===fileVersion&&!receipt&&!busy)notice.textContent=e.message;}
 });
 preview.addEventListener('click',()=>{
  if(receipt||busy)return;
  reset();
  try{
   const {rows}=prepare();
   for(const row of rows){
    const li=document.createElement('li');li.textContent=row.first_name+' '+row.last_name+' · '+row.email+(row.phone?' · '+row.phone:'');list.append(li);
   }
   reviewedText=paste.value;commit.disabled=false;notice.textContent='Review these rows, then add them to checkout.';
  }catch(e){notice.textContent=e.message;}
 });
 commit.addEventListener('click',()=>{
  if(receipt||busy||reviewedText!==paste.value)return;
  try{
   const {reuse,rows}=prepare();
   let last;
   for(const [i,row] of rows.entries()){
    last=i===0&&reuse?reuse:addStudent();
    for(const box of last.querySelectorAll('[data-sms]'))box.checked=false;
    for(const el of last.querySelectorAll('[data-field]'))if(rosterKeys.includes(el.dataset.field))el.value=row[el.dataset.field];
   }
   paste.value='';reset();activate(last);update();box.open=false;
   last.querySelector('.student-toggle').focus();
   message(rows.length+(rows.length===1?' student added.':' students added.')+' Review any course requirements before paying.');
  }catch(e){reset();notice.textContent=e.message;}
 });
}
function cards(){return [...document.querySelectorAll('.student')];}
function selected(card){return [...card.querySelectorAll('[data-choice]:checked')].map(el=>el.value);}
function inputs(card){return Object.fromEntries([...card.querySelectorAll('[data-field]')].filter(el=>!el.disabled).map(el=>[el.dataset.field,el.type==='checkbox'?el.checked:el.value]));}
function activate(card){
 for(const current of cards()){
  const open=current===card;
  current.querySelector('.student-editor').hidden=!open;
  current.querySelector('.student-toggle').setAttribute('aria-expanded',String(open));
 }
 announceSize();
}
function update(){
 let total=0;
 for(const card of cards()){
  const choices=selected(card);
  for(const wrapper of card.querySelectorAll('[data-config-field]')){
   const f=model.profile.fields.find(f=>f.key===wrapper.dataset.configField),el=wrapper.querySelector('[data-field]');
   wrapper.hidden=!conditionApplies(f,choices);el.disabled=wrapper.hidden||!!receipt;el.required=!wrapper.hidden&&(f.required||!!f.required_when_choice&&choices.includes(f.required_when_choice));
  }
  for(const wrapper of card.querySelectorAll('[data-upload-wrapper]')){
   const policy=model.profile.uploads.find(p=>p.key===wrapper.dataset.uploadWrapper),el=wrapper.querySelector('input');
   wrapper.hidden=!conditionApplies(policy,choices);el.disabled=wrapper.hidden;el.required=!wrapper.hidden&&policy.required&&!receipt?.students?.[cards().indexOf(card)]?.uploads?.[policy.key];
  }
  for(const box of card.querySelectorAll('.sms-options'))box.hidden=!!receipt;
  for(const el of card.querySelectorAll('[data-choice],.remove'))if(receipt)el.disabled=true;
  for(const el of card.querySelectorAll('[data-manual-preference]'))if(receipt)el.disabled=true;
  const amount=model.profile.baseCents+model.profile.optionGroups.flatMap(g=>g.choices).filter(c=>choices.includes(c.key)).reduce((n,c)=>n+c.amountCents,0);
  total+=amount;
  const position=cards().indexOf(card)+1;
  const fields=inputs(card);
  const name=[fields.firstName??fields.first_name,fields.lastName??fields.last_name].filter(Boolean).join(' ').trim();
  card.querySelector('.student-label').textContent='Student '+position+(name?' · '+name:'');
  card.querySelector('.student-estimate').textContent='Student estimate: '+money(amount);
  card.querySelector('.row-estimate').textContent=receipt?'':money(amount);
  card.querySelector('.remove').hidden=!!receipt||cards().length<2;
 }
 document.getElementById('total').textContent=receipt?'Saved total: '+money(receipt.amountCents)+(receipt.holdExpiresAt?' - Seat hold ends '+new Date(receipt.holdExpiresAt).toLocaleTimeString('en-US',{timeZone:'America/New_York'})+' Eastern':''):'Estimated total: '+money(total);
 const importer=document.getElementById('roster-import');if(importer&&receipt)importer.hidden=true;
 document.getElementById('add-student').disabled=!!receipt||cards().length>=model.profile.maxStudents;
 document.getElementById('pay').hidden=['processing','refunded'].includes(receipt?.status);
 updateCopyButtons();
 announceSize();
}
function smsOptions(index){
 const row=(key,label,short,full)=>`<div class="sms-row"><label><input type="checkbox" autocomplete="off" data-sms="${key}" aria-describedby="sms-${index}-${key} sms-note-${index}"><span>${label} <small id="sms-${index}-${key}">${short}</small></span></label><button type="button" class="sms-info" aria-label="Details: ${label}" aria-controls="info-${index}-${key}" aria-expanded="false">ⓘ</button><div id="info-${index}-${key}" class="sms-copy" hidden>${full}</div></div>`;
 return `<div class="sms-options" role="group" aria-label="Optional texts from 910CPR">
 ${row('class','Text me about this class.','Up to 3 texts: confirmation, 3 days before, and class morning.','I agree to receive up to 3 automated texts from 910CPR at the number above: my registration confirmation, a reminder 3 days before class, and another the morning of class.')}
 ${row('renewal','Remind me when it’s time to renew.','1 marketing text about 2 months before expiry.','I agree to receive 1 automated marketing text from 910CPR about renewing my certification, about 2 months before my card expires.')}
 <div id="sms-note-${index}">Optional automated texts from 910CPR. Only opt in for your own number. No consent required to purchase. Msg &amp; data rates may apply. STOP to opt out, HELP for help. Providing a phone number does not opt you in to texts. <a href="/privacy-terms/">SMS Privacy &amp; Terms</a></div></div>`;
}
function bindSms(card){
 const phone=card.querySelector('[data-field="phone"]');
 if(!phone)return;
 for(const b of card.querySelectorAll('.sms-info')){
  const show=on=>{b.nextElementSibling.hidden=!on;b.setAttribute('aria-expanded',String(on));announceSize();};
  let pinned=false;
  b.onclick=()=>{pinned=!pinned;show(pinned)};
  b.onfocus=()=>{if(b.matches(':focus-visible'))show(true)};
  b.onblur=()=>{pinned=false;show(false)};
  b.onkeydown=e=>{if(e.key==='Escape'){pinned=false;show(false)}};
  b.onpointerenter=e=>{if(e.pointerType==='mouse')show(true)};
  b.parentElement.onpointerleave=()=>{if(!pinned&&!b.matches(':focus-visible'))show(false)};
 }
 phone.addEventListener('input',()=>{for(const box of card.querySelectorAll('[data-sms]'))box.checked=false;});
}
function smsInput(card,fields){
 const checked=k=>card.querySelector('[data-sms="'+k+'"]')?.checked===true;
 const classTexts=checked('class'),renewal=checked('renewal');
 if(!classTexts&&!renewal)return {};
 if(!/^[+]?(?:1)?[2-9]\d{9}$/.test(String(fields.phone||'').replace(/[().\s-]/g,'')))throw Error('sms_phone');
 return {smsConsent:{version:'910cpr-sms-v1',classTexts,renewal}};
}
function addStudent(event,savedChoices=[]){
 if(receipt||busy||cards().length>=model.profile.maxStudents)return;
 const index=studentCount++,card=document.createElement('fieldset');card.className='student';
 const book=classBooks.get(model.profile.profileKey);
 const visibleGroups=model.profile.optionGroups.map(g=>({...g,choices:g.choices.filter(c=>book?.sku!=='25-3102'||c.bindings?.manualChoice!=='ebook'||
  isOrderableManual(c,book)||savedChoices.includes(c.key))})).filter(g=>g.choices.length);
 const groups=visibleGroups.map(g=>`<fieldset class="option-group"><legend>${esc(g.label)}</legend>${g.choices.map(c=>`<label class="choice"><input data-choice type="${g.type}" name="${index}-${esc(g.key)}" value="${esc(c.key)}" ${model.profile.defaultChoices.includes(c.key)?'checked':''} ${!c.available?'disabled':''}><span>${esc(book&&c.bindings?.manualChoice==='own-copy'?'I have my own copy':c.label)}${c.amountCents?' (+'+money(c.amountCents)+')':''}${!c.available?' - unavailable':''}</span></label>`).join('')}</fieldset>`).join('');
 const field=f=>`<label class="input-label${f.type==='checkbox'?' check-label':''}" data-config-field="${esc(f.key)}"><span>${esc(f.label)}</span>${f.type==='textarea'?`<textarea data-field="${esc(f.key)}" maxlength="${f.max_length}"></textarea>`:`<input data-field="${esc(f.key)}" type="${esc(f.type)}" maxlength="${f.max_length}" autocomplete="${f.autocomplete&&f.autocomplete!=='off'?`section-student${index} ${esc(f.autocomplete)}`:'off'}">`}</label>`;
 const billing=model.profile.fields.filter(f=>billingField.test(f.key));
 const billingHtml=billing.map(f=>field(f).replace('<input data-field=','<input data-billing-field placeholder="Enter a promo or billing code" data-field=')).join('');
 const bookLinks=manualLinks(model.profile,index);
 const copyAddons=model.profile.optionGroups.some(g=>g.choices.filter(c=>c.available).length>1)
  ? '<button class="copy-action" data-copy="addons" type="button" hidden>Copy add-ons to other students</button>':'';
 const fields=model.profile.fields.filter(f=>!billing.includes(f)).map(f=>field(f)+(f.key==='phone'&&f.type==='tel'?smsOptions(index):'')).join('');
 const uploads=model.profile.uploads.map(p=>`<label class="wide" data-upload-wrapper="${esc(p.key)}">${esc(p.label)} (${p.required?'required':'optional'})<input data-upload="${esc(p.key)}" type="file" accept="${esc(p.mimeTypes.join(','))}"><small>Maximum ${Math.round(p.maxBytes/1048576*10)/10} MB. ${p.required?'':'You may bring the document to class instead.'} Files are private; receiving a file does not mean it has been approved.</small></label>`).join('');
 card.innerHTML=`<legend class="sr-only">Student details</legend><button class="student-toggle secondary" type="button" aria-controls="student-editor-${index}"><span class="student-label"></span><span class="row-estimate"></span><span class="student-chevron" aria-hidden="true">⌄</span></button><div class="student-editor" id="student-editor-${index}"><section><h3>Student details</h3><div class="fields">${fields}</div></section><section><h3>Per-student add-ons</h3>${groups||(!bookLinks?'<p class="hint">No add-ons for this class.</p>':'')}${bookLinks}${uploads}${copyAddons}</section><section><h3>Billing &amp; total</h3>${billingHtml}${billing.length?'<button class="copy-action" data-copy="billing" type="button" hidden>Copy code to other students</button>':''}<p class="student-estimate"></p><button class="remove secondary" type="button">Remove student</button></section></div>`;
 card.querySelector('.student-toggle').addEventListener('click',()=>activate(card));
 card.querySelector('.remove').addEventListener('click',()=>{if(cards().length>1&&!receipt&&!busy){const previous=card.previousElementSibling||card.nextElementSibling;card.remove();activate(previous);update();previous.querySelector('.student-toggle').focus();}});
 bindSms(card);
 for(const button of card.querySelectorAll('[data-copy]'))button.addEventListener('click',()=>copyOptions(card,button.dataset.copy==='billing'?'[data-billing-field]':'[data-choice]'));
 card.addEventListener('input',e=>{if(e.target?.matches?.('[data-billing-field]'))updateCopyButtons();});
 card.addEventListener('change',update);
 document.getElementById('students').append(card);activate(card);update();
 if(event)card.querySelector('[data-field]:not(:disabled)')?.focus();
 return card;
}
async function filePacket(file,policy){
 if(file.size>policy.maxBytes||!policy.mimeTypes.includes(file.type))throw Error('invalid_document');
 const bytes=new Uint8Array(await file.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
 return {type:file.type,base64:btoa(binary)};
}
function confirmed(){
 document.getElementById('checkout-form').hidden=true;
 document.getElementById('result').textContent='Payment received. Your registration is confirmed.';
 announceSize();
}
function rememberReceipt(){save(selectionKey,key);if(receipt.orderId)save('native-checkout-order:'+receipt.orderId,key);}
async function status(){const p=await request('status');receipt=p.receipt;if(receipt.status==='paid')confirmed();else if(receipt.status==='refunded')message('This order was refunded; it is not a confirmed registration. Contact 910CPR for help.');else if(receipt.status==='processing')message('Payment received; registration confirmation is pending. Check payment status again or contact 910CPR. Do not pay again.');else if(['expired','payment_review','cancelled','canceled'].includes(receipt.status))throw Error(receipt.status==='expired'?'hold_expired':'payment_reconciliation_required');update();return receipt;}
async function submit(event){
 event.preventDefault();if(busy)return;busy=true;const button=document.getElementById('pay');button.disabled=true;message('Saving your selection.');
 try{
  if(!receipt){
   const students=cards().map(card=>{const fields=inputs(card),selectedChoices=selected(card);checkoutSelection(model.profile,fields,selectedChoices);return {fields,selectedChoices,...smsInput(card,fields)};});
   key=key||crypto.randomUUID();save(selectionKey,key);
   const p=await request('reserve',{selection:model.selection,profileKey:model.profile.profileKey,profileVersion:model.profile.profileVersion,students});receipt=p.receipt;rememberReceipt();update();
  }
  if(['paid','processing','refunded'].includes((await status()).status))return;
  for(const [index,card] of cards().entries())for(const el of card.querySelectorAll('[data-upload]')){
   if(el.disabled||!el.files[0])continue;
   const policy=model.profile.uploads.find(p=>p.key===el.dataset.upload);message('Receiving your document.');
   await request('upload',{studentIndex:index,requirementKey:policy.key,file:await filePacket(el.files[0],policy)});
  }
  message('Opening secure payment.');const p=await request('checkout',{});
  if(p.receipt?.status==='paid'){receipt=p.receipt;confirmed();return;}
  if(['processing','refunded'].includes(p.receipt?.status)){receipt=p.receipt;await status();return;}
  const destination=new URL(p.checkoutUrl);if(destination.origin!=='https://checkout.stripe.com')throw Error('payment_unavailable');
  if(params.get('embed')==='1')window.top.location.href=destination.href;else location.assign(destination.href);
 }catch(e){message(errorText(e));}finally{busy=false;button.disabled=false;announceSize();}
}
async function init(){
 try{
  const order=params.get('order'),recover=params.get('recover');key=order?stored('native-checkout-order:'+order):stored(selectionKey);
  if(!key&&!order&&!recover)key=stored('skillsCheckout:'+JSON.stringify(['course','date','startTime','location','instructor','skillsContext'].map(k=>params.get(k)||'')));
  if(!key&&!order&&!recover)key=legacySkillsReceipt(sessionStorage,originalSelection);
  if(recover){key='';model=await request('form',null,{recover});key=model.key;}
  else if(key){try{model=await request('form');}catch(e){if(e.message!=='reservation_not_found')throw e;/* Keep the same nonce if an earlier save is still in flight. */}}
  if(!model)model=await request('form',null,originalSelection);
  if(model.nativeReady===false){
   const url=new URL(model.fallbackRegistrationUrl);
   if(url.origin!=='https://coastalcprtraining.enrollware.com'||url.pathname!=='/enroll'||url.searchParams.get('id')!==originalSelection.session||model.sessionId!==originalSelection.session)throw Error('native_registration_unavailable');
   app.innerHTML='<section class="formwrap"><h1>Registration for your selected class</h1><p>This class is still registered through our existing enrollment system. Continue there to register.</p></section>';
   const link=document.createElement('a');link.href=url.href;link.target='_top';link.textContent='Continue to existing registration';app.append(link);announceSize();return;
  }
  if(model.legacyRecovery){
   const recovery=model.legacyRecovery;
   app.innerHTML='<section class="formwrap"><h1>Your saved registration</h1><p id="recovery-status" role="status" aria-live="polite"></p></section>';
   const messages={paid:'Your registration is confirmed.',processing:'Payment received. Registration is being finalized. Please check again shortly.',payment_review:'Payment received. Your registration needs staff review. Please contact 910CPR.',expired:'Your original seat hold has expired. Please choose an available class.',cancelled:'This registration was canceled.',refunded:'This order was refunded.'};
   document.getElementById('recovery-status').textContent=messages[recovery.status]||'Your saved registration is ready for payment.';
   if(recovery.checkoutUrl){const destination=new URL(recovery.checkoutUrl);if(destination.origin!=='https://checkout.stripe.com')throw Error('payment_unavailable');const link=document.createElement('a');link.href=destination.href;link.target='_top';link.textContent='Continue to secure payment';app.querySelector('section').append(link);}
   announceSize();return;
  }
  receipt=model.receipt;
  const p=model.profile,date=new Date(model.session.startsAt).toLocaleString('en-US',{timeZone:'America/New_York',dateStyle:'full',timeStyle:'short'});
  const length=model.session.durationMinutes||(Date.parse(model.session.endsAt)-Date.parse(model.session.startsAt))/60000;
  const details=(Number.isFinite(length)&&length>0?'Class length: '+length+' minutes. ':'')+(model.session.capacity?'Class capacity: '+model.session.capacity+'. ':'')+(Number.isInteger(model.session.remainingSeats)?'Seats currently available: '+model.session.remainingSeats+'.':'');
  const venue=String(model.session.location||'').trim().replace(/^::\s*/,'').replace(/;\s*/g,', ');
  app.innerHTML=`<header><p class="checkout-step">1. Your selected class</p><h1>${esc(p.title)}</h1><div class="class-facts"><p>${stepIcon('M4 6h16v14H4z M4 10h16 M8 4v4 M16 4v4')}<span>${esc(date)} Eastern</span></p><p>${stepIcon('M12 22s6-7 6-12a6 6 0 1 0-12 0c0 5 6 12 6 12z M12 10h.01')}<span>${esc(venue)}</span></p><p class="class-capacity">${esc(details)}</p></div></header><section class="formwrap"><p>${esc(p.description)}</p><a href="${esc(p.backUrl)}">Choose another class or time</a><form id="checkout-form"><h2>2. Students, add-ons &amp; options</h2><div id="students"></div><div class="roster-tools"><button id="add-student" type="button" class="secondary">Add another student</button><details id="roster-import" hidden><summary>Paste a student roster</summary><label for="roster-file" class="roster-file-label">Choose a CSV or TSV file (optional)</label><input id="roster-file" type="file" accept=".csv,.tsv,text/csv,text/tab-separated-values" aria-describedby="roster-help"><label for="roster-paste">Or paste roster text</label><p id="roster-help">Use UTF-8 CSV or TSV, or paste spreadsheet cells in this order: first name, last name, email, phone (if required). A header row is optional. Files are read in your browser, not uploaded. PDF files and scans are not supported.</p><textarea id="roster-paste" aria-describedby="roster-help" maxlength="32000" rows="4" autocomplete="off" spellcheck="false"></textarea><div class="roster-actions"><button id="roster-review" type="button" class="secondary">Preview roster</button><button id="roster-apply" type="button" class="secondary" disabled>Add reviewed students</button></div><p id="roster-notice" role="status"></p><ol id="roster-preview"></ol></details></div><section class="review"><h2>3. Review &amp; pay</h2><p id="total"></p><p id="status" role="status" aria-live="polite"></p><button id="pay" type="submit">Continue to secure payment</button><button id="check-status" type="button" class="status-link">Check payment status</button></section></form><p id="result" role="status" aria-live="polite"></p></section>`;
  // Render participants from configuration only; never put saved contact fields in HTML.
  const saved=receipt;receipt=null;for(let i=0;i<(saved?.students?.length||1);i++)addStudent(null,saved?.students?.[i]?.selectedChoices??[]);receipt=saved;
  if(receipt)cards().forEach((card,i)=>{if(receipt.students[i].selectedChoices.length)for(const el of card.querySelectorAll('[data-choice]'))el.checked=receipt.students[i].selectedChoices.includes(el.value);});
  if(receipt){rememberReceipt();for(const card of cards())for(const el of card.querySelectorAll('[data-field]'))el.required=false;}
  document.getElementById('add-student').addEventListener('click',addStudent);document.getElementById('checkout-form').addEventListener('submit',submit);
 let revealingInvalid=false;
 document.getElementById('checkout-form').addEventListener('invalid',event=>{
  const card=event.target.closest('.student');
  if(!card||revealingInvalid)return;
  revealingInvalid=true;activate(card);queueMicrotask(()=>{revealingInvalid=false;});
 },true);
  document.getElementById('check-status').addEventListener('click',async()=>{if(busy||!key)return;try{const r=await status();if(!['paid','processing','refunded'].includes(r.status))message('Payment has not been confirmed. You may continue to secure payment.');}catch(e){message(errorText(e));}});
  wireRosterImport();update();if(receipt)await status();
 }catch(e){app.textContent=errorText(e);const link=document.createElement('a');link.href='/classes/';link.textContent=' Return to classes';app.append(link);}
}
if(params.get('embed')==='1')document.documentElement.classList.add('embedded-checkout');
new ResizeObserver(announceSize).observe(app);
init();


