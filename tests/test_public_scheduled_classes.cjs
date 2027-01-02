'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {canonicalManifest,readManifest}=require('../docs/assets/live-class-index.js');
const now=Date.parse('2026-12-26T16:20:00Z');
const valid={canonical_session_id:'a',external_class_id:'1',course_name:'BLS',location_name:'Shipyard',
  visibility:'public',session_status:'scheduled',registration_status:'open',registration_backend:'landerware',
  start_at:'2027-01-03T17:00:00Z',end_at:'2027-01-03T19:00:00Z',student_name:'never project'};
const snap=sessions=>({generated_at:new Date(now-60000).toISOString(),schema_version:'910cpr-canonical-scheduling-demand.v1',sessions});
test('public classes with no verified checkout remain listed, without a registration link',async()=>{
 const m=await canonicalManifest(snap([valid,{...valid,canonical_session_id:'b',visibility:'private'},
  {...valid,canonical_session_id:'c',session_status:'canceled'}]),async()=>{throw Error('unavailable')},now);
 assert.equal(m.classes.length,1);
 assert.equal(m.classes[0].registrationMode,'scheduled_only');
 assert.equal(m.classes[0].bookingUrl,null);
 assert.ok(!JSON.stringify(m).includes('never project'));
 const result=await readManifest(async()=>({ok:true,json:async()=>m}),now);
 assert.equal(result.rows.length,1);assert.equal(result.rows[0].option,null);
});
test('only exact first-party checkout proof gets Register',async()=>{
 const packet={ok:true,selection:{session:'1'},profile:{schemaVersion:'native-checkout.form.v1',baseCents:7500},
  session:{startsAt:valid.start_at,remainingSeats:3}};
 const m=await canonicalManifest(snap([valid]),async()=>({ok:true,json:async()=>packet}),now);
 assert.equal(m.classes[0].registrationMode,'online_checkout');
 assert.equal(m.classes[0].remainingSeats,3);
 const wrong=await canonicalManifest(snap([valid]),async()=>({ok:true,json:async()=>({...packet,selection:{session:'2'}})}),now);
 assert.equal(wrong.classes[0].bookingUrl,null);
 await assert.rejects(readManifest(async()=>({ok:true,json:async()=>m}),now+46*60000));
});

test('pool links are exact, distinguish free and paid paths, and do not leak unlisted BLS',async()=>{
 const shape={...valid,start_at:'2027-02-15T16:00:00Z',end_at:'2027-02-15T19:00:00Z',
   location_name:'Earl Jackson Pool',canonical_session_id:'family',external_class_id:'nseaswim-pool-family-2027-02-15'};
 const bls={...shape,canonical_session_id:'pool-bls',external_class_id:'nseaswim-pool-bls-2027-02-15'};
 const source=snap([shape,{...bls,visibility:'unlisted'},{...bls,canonical_session_id:'wrong',start_at:'2027-02-16T16:00:00Z',end_at:'2027-02-16T19:00:00Z'}]);
 const first=await canonicalManifest(source,()=>{throw Error('unexpected checkout')},now);
 assert.deepEqual(first.classes.map(x=>x.bookingUrl),['https://www.910cpr.com/pool#register',null]);
 const both=await canonicalManifest(snap([shape,bls]),()=>{throw Error('unexpected checkout')},now);
 assert.deepEqual(both.classes.map(x=>x.bookingUrl),['https://www.910cpr.com/pool#register','https://www.910cpr.com/poolbls#register']);
 assert.ok(both.classes.every(x=>x.remainingSeats===null));
 const browser=await readManifest(async()=>({ok:true,json:async()=>both}),now);
 assert.deepEqual(browser.rows.map(x=>x.option.label),['Reserve free spot','Register for BLS · $25']);
 assert.deepEqual(browser.rows.map(x=>x.option.href),['/pool#register','/poolbls#register']);
 const stale={...both,classes:[{...both.classes[0],bookingUrl:'https://www.910cpr.com/pool'},{...both.classes[1],bookingUrl:'https://www.910cpr.com/poolbls'}]};
 const old=await readManifest(async()=>({ok:true,json:async()=>stale}),now);
 assert.deepEqual(old.rows.map(x=>x.option.href),['/pool#register','/poolbls#register']);
 const wrongHash={...both,classes:[both.classes[0],{...both.classes[1],bookingUrl:'https://www.910cpr.com/poolbls#wrong'}]};
 const guarded=await readManifest(async()=>({ok:true,json:async()=>wrongHash}),now);
 assert.deepEqual(guarded.rows.map(x=>x.option.href),['/pool#register']);
});

test('scheduled inventory expires while a tab stays open in all view modes', async()=>{
 const {scheduledRowsAt,modeRows}=require('../docs/assets/live-class-index.js');
 const near={...valid,start_at:new Date(now+120000).toISOString(),end_at:new Date(now+7200000).toISOString()};
 const m=await canonicalManifest(snap([near]),async()=>({ok:true,json:async()=>({ok:true,selection:{session:'1'},
  profile:{schemaVersion:'native-checkout.form.v1',baseCents:7500},
  session:{startsAt:near.start_at,remainingSeats:3}})}),now);
 const parsed=await readManifest(async()=>({ok:true,json:async()=>m}),now);
 assert.equal(parsed.validUntil,Date.parse(m.validUntil));
 assert.equal(parsed.generatedAt,Date.parse(m.generatedAt));
 assert.equal(scheduledRowsAt(parsed,now).length,1);
 for(const mode of ['anchors','barnacles','all']){
  assert.equal(modeRows(scheduledRowsAt(parsed,now+120000),[],mode).length,0);
  assert.equal(modeRows(scheduledRowsAt(parsed,parsed.validUntil),[],mode).length,0);
 }
 const future=await canonicalManifest(snap([valid]),async()=>{throw Error('unavailable')},now);
 const fp=await readManifest(async()=>({ok:true,json:async()=>future}),now);
 assert.equal(scheduledRowsAt(fp,fp.validUntil-1).length,1);
 assert.equal(scheduledRowsAt(fp,fp.validUntil).length,0);
});

test('only explicit operational demand proof projects a public anchor; private and unlisted stay absent',async()=>{
 const positive={operational_has_active_seat:true,operational_commitment_state:'attested_active'};
 const empty={operational_has_active_seat:false,operational_commitment_state:'empty',count_available:true,active_registration_count:0,
   pending_payment_registration_count:0,operational_has_stale_commitment:false};
 const fixtures=[{...valid,...positive},{...valid,...empty,canonical_session_id:'b',external_class_id:'2',start_at:'2027-01-04T17:00:00Z',end_at:'2027-01-04T19:00:00Z'},
  {...valid,active_registration_count:4,count_available:true,canonical_session_id:'c',external_class_id:'3',start_at:'2027-01-05T17:00:00Z',end_at:'2027-01-05T19:00:00Z'},
  {...valid,...positive,visibility:'private',canonical_session_id:'d'},
  {...valid,...positive,visibility:'unlisted',canonical_session_id:'e'},
  {...valid,...empty,pending_payment_registration_count:1,canonical_session_id:'f',external_class_id:'4',start_at:'2027-01-06T17:00:00Z',end_at:'2027-01-06T19:00:00Z'}];
 const m=await canonicalManifest(snap(fixtures),async()=>{throw Error('no route proof')},now);
 assert.deepEqual(m.classes.map(x=>x.demandState),['occupied','empty','unknown','unknown']);
 assert.deepEqual(m.classes.map(x=>x.scheduleRole||null),['anchor',null,null,null]);
 assert.ok(m.classes.every(x=>x.bookingUrl===null));
 const parsed=await readManifest(async()=>({ok:true,json:async()=>m}),now);
 assert.deepEqual(parsed.rows.map(x=>x.scheduleRole),['anchor',null,null,null]);
 const forged={...m,classes:m.classes.map(x=>({...x,scheduleRole:'anchor',demandState:'unknown'}))};
 assert.ok((await readManifest(async()=>({ok:true,json:async()=>forged}),now)).rows.every(x=>x.scheduleRole===null));
});

test('same-snapshot explicit choice classification omits only verified alternatives and their form reads',async()=>{
 const empty={operational_has_active_seat:false,operational_commitment_state:'empty',count_available:true,
  active_registration_count:0,pending_payment_registration_count:0,operational_has_stale_commitment:false};
 const positive={operational_has_active_seat:true,operational_commitment_state:'attested_active'};
 const names=['Synthetic ACLS Initial','Synthetic ACLS Renewal','Synthetic PALS Initial','Synthetic PALS Renewal'];
 const alternatives=[14,19,28].flatMap(day=>names.map((name,i)=>({...valid,...empty,
  canonical_session_id:'choice-'+day+'-'+i,external_class_id:String(day*10+i),course_name:name,
  start_at:'2027-01-'+day+'T19:00:00Z',end_at:'2027-01-'+day+'T23:00:00Z'})));
 const anchors=[1,2,3].map(i=>({...valid,...positive,canonical_session_id:'seat-'+i,external_class_id:String(i),course_name:'Synthetic seat '+i}));
 const pool={...valid,start_at:'2027-02-15T16:00:00Z',end_at:'2027-02-15T19:00:00Z',
  location_name:'Earl Jackson Pool',canonical_session_id:'pool-family',external_class_id:'nseaswim-pool-family-2027-02-15'};
 const event={...pool,canonical_session_id:'pool-bls',external_class_id:'nseaswim-pool-bls-2027-02-15'};
 const source=snap([...alternatives,...anchors,pool,event]);
 const members=alternatives.map((s,i)=>({canonicalSessionId:s.canonical_session_id,choiceBlockId:'block-'+Math.floor(i/4),
  choiceAlternativeId:'alternative-'+i,state:'verified_uncommitted'}));
 const proof={complete:true,snapshotGeneratedAt:source.generated_at,generationId:'fixture-generation',members,protectedBlockIds:[]};
 const calls=[];
 const request=async url=>{const id=new URL(url).searchParams.get('session');calls.push(id);const row=anchors.find(s=>s.external_class_id===id);
  return {ok:!!row,json:async()=>({ok:true,selection:{session:id},profile:{schemaVersion:'native-checkout.form.v1',baseCents:7500},session:{startsAt:row.start_at,remainingSeats:3}})}};
 const manifest=await canonicalManifest(source,request,now,proof);
 assert.deepEqual(calls.sort(),['1','2','3']);
 assert.equal(manifest.classes.length,5);
 assert.equal(manifest.classes.filter(x=>x.registrationMode==='online_checkout').length,3);
 assert.deepEqual(manifest.choiceProtection,{generationId:'fixture-generation',complete:true,blockIds:[]});
 assert.equal(JSON.stringify(manifest).includes('choice-14-0'),false);
 const read=await readManifest(async()=>({ok:true,json:async()=>manifest}),now);
 assert.equal(read.choiceGenerationId,'fixture-generation');
 const {modeRows}=require('../docs/assets/live-class-index.js');
 const offers=members.map((m,i)=>({requestOnlyChoice:true,choiceGenerationId:proof.generationId,kind:'offer',
  course:{courseName:alternatives[i].course_name,location:valid.location_name,choiceBlockId:m.choiceBlockId,choiceAlternativeId:m.choiceAlternativeId},
  context:{date:alternatives[i].start_at.slice(0,10),startTime:'14:00'}}));
 assert.equal(modeRows(read.rows,offers,'anchors',read.choiceGenerationId,read.protectedChoiceBlocks).length,5);
 assert.equal(modeRows(read.rows,offers,'barnacles',read.choiceGenerationId,read.protectedChoiceBlocks).length,5);
 assert.equal(modeRows(read.rows,offers,'all',read.choiceGenerationId,read.protectedChoiceBlocks).filter(x=>x.requestOnlyChoice).length,12);
 const first=snap([{...alternatives[0],...positive,active_registration_count:1},...source.sessions.slice(1)]);
 const protectedProof={...proof,members:[{...members[0],state:'protected'},...members.slice(1)],protectedBlockIds:['block-1']};
 calls.length=0;
 const next=await canonicalManifest(first,request,now,protectedProof);
 assert.deepEqual(calls.sort(),['1','2','3'],'choice family never receives an ungated form read');
 assert.equal(next.classes.length,6);
 assert.deepEqual(next.choiceProtection.blockIds,['block-0','block-1']);
 const nextRead=await readManifest(async()=>({ok:true,json:async()=>next}),now);
 assert.equal(modeRows(nextRead.rows,offers,'all',nextRead.choiceGenerationId,nextRead.protectedChoiceBlocks).filter(x=>x.requestOnlyChoice).length,4);
 assert.equal(next.classes.filter(x=>x.choiceBlockId==='block-0'&&x.scheduleRole==='anchor').length,1);
 const unknown=snap([{...alternatives[0],count_available:false,active_registration_count:null,operational_commitment_state:'unknown'},...source.sessions.slice(1)]);
 const stale=await canonicalManifest(unknown,async()=>({ok:false}),now,proof);
 assert.equal(stale.choiceGenerationId,undefined,'contradictory membership must not attest a generation');
 const wrong=await canonicalManifest(source,async()=>({ok:false}),now,{...proof,snapshotGeneratedAt:'wrong'});
 assert.equal(wrong.choiceGenerationId,undefined);
 assert.equal(wrong.classes.length,17,'do not retire alternatives based on a stale classifier');
});
