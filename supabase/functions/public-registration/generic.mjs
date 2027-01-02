import {fullCourseOffers} from './full-course.mjs';
import {normalizeCheckoutProfile,checkoutSelection,uploadPolicies,conditionApplies} from '../_shared/checkout-profile.mjs';
import {profileUploadInput} from '../_shared/checkout-upload.mjs';
import {skillsOffers,CONTEXTS} from '../skills-session-reservation/policy.mjs';
import {easternInstant} from '../registration-reschedule/policy.mjs';
import {blsSkillsProof,blsSkillsSelection} from './bls-skills-room-b-proof.mjs';

// Review only. This module does not enable any course or reserve seats.
const courses = new Map([
  ['aha-acls-provider-initial','241108'],
  ['aha-acls-provider-renewal','209818'],
  ['aha-pals-provider','209805'],
  ['aha-pals-provider-renewal','251496']
]);
const numbers = new Set(courses.values());
const external = /^lw-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
function advancedMarker(row) {
  return /^aha-(acls|pals)-/.test(row?.course_key || '') ||
    [row?.course_id,row?.course_number,row?.external_course_id,row?.enrollware_course_id]
      .some(value => numbers.has(String(value)));
}
async function physicalCourse(row, session, enabled, rpc) {
  const c = row?.courses, number = courses.get(c?.course_key);
  if (!number) {
    if (!c?.course_key || advancedMarker(c)) throw Error('session_not_open');
    return c.enrollware_course_id;
  }
  if (enabled !== true || !external.test(session) || session !== 'lw-'+row.id ||
      row.external_class_id !== session || row.registration_backend !== 'landerware' ||
      row.visibility !== 'public' || row.registration_status !== 'open' ||
      !['scheduled','active'].includes(row.status) ||
      await rpc('native_advanced_checkout_identity',{p_session_id:row.id,p_require_ready:true}) !== number)
    throw Error('session_not_open');
  return number;
}
function routeScheduled(m, enabled=false, now=Date.now()) {
  const id = m.packet.physicalCourseId;
  const key = m.view.profileKey;
  if (!numbers.has(String(id)) && !numbers.has(String(m.selection.course)) &&
      !String(key).startsWith('native_advanced_')) return 'reserve_native_checkout_order';
  const {capacity,remainingSeats,startsAt,endsAt} = m.session;
  if (enabled !== true || !numbers.has(id) || m.selection.course !== id ||
      key !== 'native_advanced_'+id+'_draft' || m.context !== '' || m.offer != null ||
      !external.test(m.selection.session) || !(Date.parse(startsAt)>now) ||
      !(Date.parse(endsAt)>Date.parse(startsAt)) || !Number.isInteger(capacity) ||
      capacity<1 || capacity>4 || !Number.isInteger(remainingSeats) ||
      remainingSeats<1 || remainingSeats>capacity) throw Error('native_registration_unavailable');
  return 'reserve_native_advanced_checkout_order';
}

const KEY=/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i;
const WIRES=new Set(['firstName','lastName','email','phone','billingCode','onlineCompleted','onlineCompletionAcknowledged']);
export function receiptView(r,now=Date.now()){
 const status=r.reconciliationError?'payment_review':r.status==='paid'?'paid':r.paymentObserved&&['held','checkout_open'].includes(r.status)?'processing':r.holdExpiresAt&&Date.parse(r.holdExpiresAt)<=now?'expired':r.kind==='skills_reservation'&&['registered','active','confirmed'].includes(r.status)?'held':r.status;
 return {status,orderId:r.orderId,amountCents:r.amountCents,currency:r.currency,startsAt:r.startsAt,endsAt:r.endsAt,location:r.location,
  holdExpiresAt:r.holdExpiresAt,students:(r.students||[]).map((st,index)=>({selectedChoices:r.profileSnapshot?.inputs?.[index]?.selectedChoices||[],uploads:Object.fromEntries(Object.entries(st.options?.checkoutUploads||{}).map(([k,v])=>[k,{evidenceStatus:v.evidenceStatus,approved:false}]))}))};
}
// A full-course URL selects an existing canonical session; it cannot create one.
export function fullAppointmentSession(rows,selection,now=Date.now()){
 if(!/^\d{1,12}$/.test(String(selection.course||''))||selection.skillsContext||
    !/^\d{4}-\d{2}-\d{2}$/.test(selection.date||'')||!/^\d{2}:\d{2}$/.test(selection.startTime||'')||!Array.isArray(rows)||rows.length>200)throw Error('invalid_session');
 const format=new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
 const matches=rows.filter(s=>{
  if(String(s.courses?.enrollware_course_id)!==String(selection.course)||s.registration_backend!=='landerware'||s.record_scope!=='operational'||s.visibility!=='public'||s.registration_status!=='open'||!['scheduled','active'].includes(s.status)||!(Date.parse(s.start_at)>now)||!s.external_class_id)return false;
  const parts=Object.fromEntries(format.formatToParts(new Date(s.start_at)).map(x=>[x.type,x.value]));
  return `${parts.year}-${parts.month}-${parts.day}`===selection.date&&`${parts.hour}:${parts.minute}`===selection.startTime&&
   (!selection.location||[s.locations?.name,s.source_location_label].includes(selection.location))&&
   (!selection.instructor||[s.people?.display_name,s.source_instructor_label].includes(selection.instructor));
 });
 if(matches.length!==1)throw Error('session_not_available');return matches[0].external_class_id;
}
// PostgreSQL JSONB does not preserve object insertion order. Arrays remain ordered.
function sameJSON(a,b){
 const canonical=value=>Array.isArray(value)?value.map(canonical):value&&typeof value==='object'?
  Object.fromEntries(Object.keys(value).sort().map(key=>[key,canonical(value[key])])):value;
 return JSON.stringify(canonical(a))===JSON.stringify(canonical(b));
}
// No selection is not consent. Store evidence in the private per-student
// registration snapshot, never the Stripe request, shared choices or public receipt.
function smsChoice(student, fields){
 const c=student.smsConsent;
 if(c==null)return null;
 if(c.version!=='910cpr-sms-v1'||typeof c.classTexts!=='boolean'||typeof c.renewal!=='boolean')throw Error('invalid_registration_field');
 if(!c.classTexts&&!c.renewal)return null;
 const digits=String(fields.phone||'').replace(/[().\s-]/g,'');
 if(!/^\+?1?[2-9]\d{9}$/.test(digits))throw Error('invalid_registration_field');
 return {version:c.version,classTexts:c.classTexts,renewal:c.renewal,mobile:'+1'+digits.slice(-10)};
}
function smsRecord(student,fields){
 const choices=smsChoice(student,fields);
 return choices?{smsConsent:{...choices,source:'native-checkout',recordedAt:new Date().toISOString()}}:{};
}
function sameSms(input,student,fields){
 const c=input.smsConsent;
 return sameJSON(c?{version:c.version,classTexts:c.classTexts,renewal:c.renewal,mobile:c.mobile}:null,smsChoice(student,fields));
}
export function genericCheckout(deps){
 const rpc=deps.rpc,now=deps.now||(()=>Date.now());
 const receipt=key=>{if(!KEY.test(key||''))throw Error('invalid_request');return rpc('native_checkout_receipt',{p_key:key});};
 async function resolve(selection={}){
  const context=String(selection.skillsContext||'');let publicCourse=String(selection.course||''),session;
  let fullOffer=null;
  if(!selection.session&&!context&&/^\d{1,12}$/.test(publicCourse)){
   let id;
   // A generated offer is returned by model() as a selectionId, not an appointment date/time.
   // Resolve that exact, current offer; only raw date/time selections need appointment lookup.
   if(!selection.selectionId){try{id=await deps.appointmentSession?.(selection);}catch(error){if(error.message!=='session_not_available')throw error;}}
   if(id)selection={...selection,session:id};
   else {
    // Other course families can select configured existing sessions only.
    // Dynamic materialization remains limited to the evidenced BLS contract.
    if(!['209806','359474'].includes(publicCourse))throw Error('session_not_available');
    const runtime = deps.fullPolicy ? await deps.fullPolicy() : null;
    const useNative = runtime?.materializationEnabled === true && runtime?.nativePublicationEnabled === true;
    const useLegacy = deps.fullEnabled?.() === true;
    if (!useNative && !useLegacy) throw Error('native_registration_unavailable');
    if(selection.skillsContext)throw Error('invalid_context');
    const all=fullCourseOffers(await deps.publication('bls'),publicCourse,now(),{nativePublicationEnabled:useNative})
      .filter(o=>o.authority === 'native-full-course.v2' ? useNative : useLegacy);
    const matches=all.filter(o=>selection.selectionId?o.selectionId===selection.selectionId:
     o.localStart===`${selection.date}T${selection.startTime}`&&(!selection.instructor||o.instructor===selection.instructor)&&(!selection.location||o.publicLocation===selection.location||o.location===selection.location));
    if(matches.length!==1)throw Error('session_not_available');fullOffer=matches[0];
   }
  }
  if(selection.session){
   session=await deps.scheduleSession(String(selection.session));
   if(!session.nativeReady){if(selection.date)throw Error('session_not_available');const error=Error('native_registration_unavailable');error.fallbackRegistrationUrl=deps.fallbackUrl?.(session,String(selection.session));throw error;}
   const actualCourse=String(session.course_id||session.course_number);
   if(publicCourse&&publicCourse!==actualCourse)throw Error('invalid_session');
   publicCourse=actualCourse;
  }
  const blsSkills=publicCourse==='210549'&&context==='bls-skills';
  if (context==='bls-skills'&&!blsSkills) throw Error('invalid_context');
  if (blsSkills&&(!deps.blsSkillsEnabled?.()||selection.session)) throw Error('native_registration_unavailable');
  const packet=await rpc('native_checkout_profile',{p_public_course_id:publicCourse,p_context:context});
  packet.catalog=await deps.catalog(packet.physicalCourseId);
  const view=normalizeCheckoutProfile(packet.profile,packet.catalog,{context,publicCourse});
  let offer=fullOffer,capacity=session?.seats?.capacity,remaining=session?.seats?.remaining;
  if(packet.profile.form_schema.inventory_kind==='leased_skills_v1'){
   if(deps.enabled&&!deps.enabled())throw Error('native_registration_unavailable');
   if(blsSkills){
    const s=blsSkillsSelection(selection);
    if(!s || view.baseCents!==5500 || view.profileKey!=='native_bls_skills_only' ||
       packet.physicalCourseId!=='509474' || view.maxStudents!==2 ||
       !view.fields.some(f=>f.wire==='onlineCompleted'&&f.required===true) ||
       view.defaultChoices.length!==1 || view.defaultChoices[0]!=='skills_only')
      throw Error('invalid_checkout_profile');
    const instant=easternInstant(s.date+'T'+s.startTime);
    if(!instant || Date.parse(instant)<=now()) throw Error('session_not_available');
    offer=await rpc('bls_skills_seated_offer',{p_start:instant});
    if(!offer){
     offer=blsSkillsProof(await deps.publication('bls'),s,now(),{enabled:true,scope:'brian-shipyard-b.v1'});
     if(offer)offer.checkoutProof='bls-skills-room-b.v1';
    }
    if(!offer || (selection.selectionId&&offer.selectionId!==selection.selectionId))
       throw Error('session_not_available');
   }else{
    const page=CONTEXTS[context];if(!page||session)throw Error('invalid_context');
    const all=skillsOffers(await deps.publication(page),context,now(),publicCourse);
    const matches=all.filter(o=>selection.selectionId?o.selectionId===selection.selectionId:
     o.localStart===`${selection.date}T${selection.startTime}`&&(!selection.instructor||o.instructor===selection.instructor)&&(!selection.location||o.location===selection.location));
    if(matches.length!==1)throw Error('session_not_available');offer=matches[0];
    await rpc('native_checkout_release_abandoned',{p_starts_at:offer.startsAt,p_ends_at:offer.consumptionEndsAt});
   }
    const canonical=await rpc('skills_session_native_option',{p_context:context,p_offer:offer});
   if(!canonical)throw Error('session_not_available');capacity=canonical.capacity;
   remaining=canonical.targetSessionId?(await rpc('landerware_public_seat_state',{p_session_id:canonical.targetSessionId})).remaining:capacity;
  }else if(packet.profile.form_schema.inventory_kind!=='scheduled_session_v1'||(!session&&!fullOffer))throw Error('invalid_session');
  if(fullOffer){
    if(fullOffer.authority!=='native-full-course.v2')
      await rpc('native_checkout_release_abandoned',{p_starts_at:fullOffer.startsAt,p_ends_at:fullOffer.consumptionEndsAt});
    const canonical=await rpc('native_full_course_option',{p_course_number:publicCourse,p_offer:fullOffer});
   if(!canonical)throw Error('session_not_available');capacity=canonical.capacity;
   remaining=canonical.targetSessionId?(await rpc('landerware_public_seat_state',{p_session_id:canonical.targetSessionId})).remaining:capacity;
  }
  if(Number.isInteger(remaining)){if(remaining<1)throw Error('insufficient_seats');view.maxStudents=Math.min(view.maxStudents,remaining);}
  const startsAt=session?.start_at||offer?.startsAt,endsAt=session?.end_at||offer?.endsAt;
  const durationMinutes=(Date.parse(endsAt)-Date.parse(startsAt))/60000;
  const resolved={packet,view,context,offer,selection:{course:publicCourse,skillsContext:context,...(session?{session:String(selection.session)}:{selectionId:offer.selectionId})},
   session:{startsAt,endsAt,location:session?.location_name||session?.location_display||offer?.location,
    ...(Number.isFinite(durationMinutes)&&durationMinutes>0?{durationMinutes}:{}),...(Number.isInteger(capacity)&&capacity>0?{capacity}:{}),...(Number.isInteger(remaining)?{remainingSeats:remaining}:{})}};
  routeScheduled(resolved,deps.advancedScheduledEnabled?.(),now());
  return resolved;
 }
 async function model(selection){
  try{const m=await resolve(selection);return {ok:true,profile:m.view,selection:m.selection,session:m.session};}
  catch(error){if(error.message==='native_registration_unavailable'&&error.fallbackRegistrationUrl)return {ok:true,nativeReady:false,sessionId:String(selection.session),fallbackRegistrationUrl:error.fallbackRegistrationUrl};throw error;}
 }
 async function resume(key){
  let r=await receipt(key),snap=r.profileSnapshot;
  if(!snap?.profile){
   const packet=await rpc('native_checkout_profile',{p_public_course_id:r.physicalCourseId,p_context:r.context});
   await rpc('native_checkout_bind_profile',{p_key:key,p_profile_key:packet.profile.profile_key,p_version:packet.profile.version,
    p_driver:r.kind==='skills_reservation'?'skills_reservation':'native_order',p_context:r.context,p_selection:{},p_inputs:[]});
   r=await receipt(key);snap=r.profileSnapshot;
  }
  return {ok:true,context:snap.context,profile:normalizeCheckoutProfile(snap.profile,snap.catalog,{context:snap.context,publicCourse:snap.physicalCourseId}),
   receipt:receiptView(r,now()),selection:snap.selection,session:{startsAt:r.startsAt,endsAt:r.endsAt,location:r.location}};
 }
 async function reserve(key,body){
  if(!KEY.test(key||''))throw Error('invalid_request');
  // A retry after a network loss must not need a still-leased public offer.
  let existing;try{existing=await receipt(key);}catch(e){if(e.message!=='reservation_not_found')throw e;}
  if(existing){
   const snap=existing.profileSnapshot,old=snap?.inputs||[];
   const course=snap?.physicalCourseId, sel=body.selection;
   if(numbers.has(String(existing.physicalCourseId))||numbers.has(String(snap?.catalog?.course_id))||
      numbers.has(String(course))||numbers.has(String(sel?.course))||
      [snap?.profile?.profile_key,body.profileKey].some(k=>String(k).startsWith('native_advanced_'))){
    if(!numbers.has(course)||existing.physicalCourseId!==course||sel?.course!==course||existing.kind!=='public_order'||
       snap.driver!=='native_order'||snap.context!==''||snap.catalog?.course_id!==course||
       courses.get(snap.profile?.course_id)!==course||snap.profile.profile_key!=='native_advanced_'+course+'_draft'||
       body.profileKey!==snap.profile.profile_key||body.profileVersion!==snap.profile.version||
       !external.test(sel.session)||sel.session!=='lw-'+existing.sessionId||
       snap.selection?.externalId!==sel.session||snap.selection.offerId!=null||
       sel.selectionId!=null||(sel.skillsContext??'')!==''||!Array.isArray(body.students)||!old.length||
       old.length!==existing.students?.length)throw Error('idempotency_conflict');
   }
   if(old.length!==body.students?.length)throw Error('idempotency_conflict');
   const prior=normalizeCheckoutProfile(snap.profile,snap.catalog,{context:snap.context,publicCourse:snap.physicalCourseId});
   if(snap.selection&&(body.selection?.session&&body.selection.session!==snap.selection.externalId||body.selection?.selectionId&&body.selection.selectionId!==snap.selection.offerId)||body.selection?.skillsContext&&body.selection.skillsContext!==snap.context)throw Error('idempotency_conflict');
   if(old.some((x,i)=>{const s=checkoutSelection(prior,body.students[i].fields||{},body.students[i].selectedChoices);return !sameSms(x,body.students[i],s.fields)||!sameJSON(x.submitted,{fields:s.fields,selectedChoices:s.selectedChoices});}))throw Error('idempotency_conflict');
   return {ok:true,receipt:receiptView(existing,now())};
  }
  const m=await resolve(body.selection),students=body.students;
  if(body.profileKey!==m.view.profileKey||body.profileVersion!==m.view.profileVersion)throw Error('profile_changed');
  if(!Array.isArray(students)||!students.length||students.length>m.view.maxStudents)throw Error('invalid_request');
  let expected=0;const inputs=[],wire=[];
  for(const student of students){
   const selected=checkoutSelection(m.view,student.fields||{},student.selectedChoices);
   if(selected.driver!=='native_order')throw Error('native_registration_unavailable');
   const w={};for(const f of m.view.fields)if(f.wire&&WIRES.has(f.wire)&&Object.hasOwn(selected.fields,f.key))w[f.wire]=selected.fields[f.key];
   Object.assign(w,selected.bindings,{addons:selected.addons,skillsContext:m.context,selectorSelectionId:m.offer?.selectionId||null});
   if(m.context==='bls-skills'&&(w.onlineCompleted!==true || selected.amountCents!==5500 ||
      selected.addons.length!==0 || selected.selectedChoices.length!==1 || selected.selectedChoices[0]!=='skills_only'))
     throw Error('invalid_course_option');
   expected+=selected.amountCents;wire.push(w);inputs.push({...selected,...smsRecord(student,selected.fields),wire:w,submitted:{fields:selected.fields,selectedChoices:selected.selectedChoices}});
  }
  const r=await rpc(routeScheduled(m,deps.advancedScheduledEnabled?.(),now()),{p_key:key,p_profile_key:m.view.profileKey,p_version:m.view.profileVersion,p_context:m.context,
   p_external_id:m.selection.session||null,p_offer:m.offer||{},p_students:wire,p_inputs:inputs,p_expected_total:expected});
  if(r.status==='offer_required')throw Error('calendar_refresh_required');
  return {ok:true,receipt:receiptView(r,now())};
 }
 async function status(key){
  let r=await receipt(key);
  try{if(r.kind==='skills_reservation')await deps.legacyPayment(key,r.context,true);else if(['held','checkout_open'].includes(r.status)&&!r.reconciliationError)await deps.verify(r.orderId);}
  catch(error){r=await receipt(key);if(!r.paymentObserved)throw error;}
  r=await receipt(key);return {ok:true,receipt:receiptView(r,now())};
 }
 async function checkout(key){
  const r=await receipt(key),v=receiptView(r,now());
  if(v.status==='paid')return {ok:true,receipt:v};
  if(v.status==='processing')return {ok:true,receipt:v};
  if(!['held','checkout_open'].includes(v.status))throw Error(v.status==='expired'?'hold_expired':'payment_reconciliation_required');
  if(!await rpc('native_checkout_payment_allowed',{p_key:key}))throw Error('required_document_missing');
  const snap=r.profileSnapshot,course=snap?.physicalCourseId;
  if(numbers.has(String(course))||numbers.has(String(r.physicalCourseId))||
     numbers.has(String(snap?.catalog?.course_id))||advancedMarker(snap?.profile)||
     String(snap?.profile?.profile_key).startsWith('native_advanced_')){
   const fail=()=>{throw Error('payment_reconciliation_required');};
   if(deps.advancedScheduledEnabled?.()!==true||!numbers.has(course)||r.kind!=='public_order'||
      !r.orderId||r.physicalCourseId!==course||snap.driver!=='native_order'||snap.context!==''||r.currency!=='usd'||
      !external.test(snap.selection?.externalId)||snap.selection.externalId!=='lw-'+r.sessionId||
      snap.selection.offerId!=null||courses.get(snap.profile?.course_id)!==course||
      snap.profile.profile_key!=='native_advanced_'+course+'_draft'||snap.catalog?.course_id!==course||
      !(Date.parse(r.holdExpiresAt)>now())||!(Date.parse(r.startsAt)>now())||
      !Array.isArray(snap.inputs)||!snap.inputs.length||!Array.isArray(r.students)||
      r.students.length!==snap.inputs.length||r.students.length>4)fail();
   if(await rpc('native_advanced_checkout_identity',{p_session_id:r.sessionId,p_require_ready:true})!==course)fail();
   const live=await rpc('native_checkout_profile',{p_public_course_id:course,p_context:''});
   const cat=await deps.catalog(course);
   if(live?.physicalCourseId!==course||!sameJSON(live.profile,snap.profile)||!sameJSON(live.catalog,snap.catalog)||
      cat?.course_id!==course||cat.currency!==snap.catalog.currency||cat.unit_amount!==snap.catalog.unit_amount)fail();
   const view=normalizeCheckoutProfile(live.profile,cat,{context:'',publicCourse:course});
   if(r.students.length>view.maxStudents)fail();
   let total=0;
   for(const [i,x] of snap.inputs.entries()){
    const choice=checkoutSelection(view,x.submitted.fields,x.submitted.selectedChoices);
    if(choice.driver!=='native_order'||choice.amountCents!==x.amountCents||!sameJSON(choice.addons,x.addons)||
       r.students[i]?.options?.clientIndex!==i||!Number.isSafeInteger(choice.amountCents))fail();
    total+=choice.amountCents;
   }
   if(total!==r.amountCents||total<=0||!(Date.parse(r.holdExpiresAt)>now()))fail();
  }
  const result=r.kind==='skills_reservation'?await deps.legacyPayment(key,r.context,false):await deps.checkout(r.orderId,r.profileSnapshot);
  if(result.paymentStatus==='paid')return {ok:true,receipt:receiptView(await receipt(key),now())};
  if(result.checkoutUrl)result.url=result.checkoutUrl;
  if(typeof result.url!=='string'||!result.url.startsWith('https://checkout.stripe.com/'))throw Error('payment_unavailable');
  return {ok:true,checkoutUrl:result.url};
 }
 async function upload(key,body){
  const r=await receipt(key),index=body.studentIndex;
  if(!Number.isInteger(index)||index<0||index>=(r.students||[]).length)throw Error('invalid_request');
  const snap=r.profileSnapshot;if(!snap?.physicalCourseId)throw Error('uploads_disabled');
  const current=await rpc('native_checkout_profile',{p_public_course_id:snap.physicalCourseId,p_context:snap.context});
  const selected=snap.inputs?.[index]?.selectedChoices||[];
  const policy=uploadPolicies(current.profile).find(p=>p.key===body.requirementKey&&conditionApplies(p,selected));
  const file=profileUploadInput(body.file,policy),sha=await deps.hash(file.bytes);
  const intent=await rpc('native_checkout_begin_upload',{p_key:key,p_student_index:index,p_requirement_key:policy.key,p_sha:sha,p_type:file.type,p_size:file.bytes.length});
  if(intent.state!=='received')await deps.store(intent,file);
  const result=await rpc('native_checkout_finish_upload',{p_intent_id:intent.id});
  return {ok:true,evidenceStatus:result.evidenceStatus,approved:false};
 }
 return {model,resume,reserve,status,checkout,upload};
}

// Limit before parsing, including chunked requests with no content-length.
export async function boundedCheckoutJSON(req,limit=32768){
 if(Number(req.headers.get('content-length')||0)>limit)throw Error('request_too_large');
 const reader=req.body?.getReader();if(!reader)throw Error('invalid_request');let size=0;const chunks=[];
 try{for(;;){const {value,done}=await reader.read();if(done)break;size+=value.length;if(size>limit){await reader.cancel();throw Error('request_too_large');}chunks.push(value);}}
 finally{reader.releaseLock();}
 const bytes=new Uint8Array(size);let offset=0;for(const c of chunks){bytes.set(c,offset);offset+=c.length;}
 try{return JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));}catch{throw Error('invalid_request');}
}
