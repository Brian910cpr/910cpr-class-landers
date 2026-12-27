'use strict';
const assert=require('node:assert/strict');
const {test}=require('node:test');
const {mkdtempSync,cpSync,readFileSync,writeFileSync,rmSync}=require('node:fs');
const {join,resolve}=require('node:path');
const {tmpdir}=require('node:os');
const {pathToFileURL}=require('node:url');
const {createHash}=require('node:crypto');
const ID='10000000-0000-4000-8000-000000000001', PERSON='10000000-0000-4000-8000-000000000002';
const MANUAL='10000000-0000-4000-8000-000000000003', EMPTY='10000000-0000-4000-8000-000000000004';
const token='lw_s_'+'a'.repeat(64);
const fixtureLead={id:PERSON,display_name:'Fixture Lead',active:true};
const reg=(id,status)=>({id,status,customers:{id:'person-'+id,first_name:'Synthetic',last_name:id,email:id+'@example.invalid'}});
const row={id:ID,source:'owner_confirmed_reschedule',status:'completed',registration_backend:'landerware',
  external_class_id:'lw-owner-fixture',external_session_evidence:{destination_is_native_landerware:true,workspace_link_basis:'verified_owner_request_and_current_roster',owner_authorized_at:'2026-12-01T12:00:00Z',reconciles_workspace_id:ID},
  start_at:'2026-12-27T16:00:00Z',end_at:'2026-12-27T18:00:00Z',courses:{name:'Synthetic BLS'},
  locations:{name:'Synthetic Room'},lead_instructor_id:PERSON,canonical_lead:fixtureLead,
  instructor_roles:[{role:'lead',instructor_id:PERSON,person:fixtureLead},{role:'assistant',instructor_id:'assistant',person:{id:'assistant',display_name:'Fixture Assistant',active:true}}],
  registrations:['active','confirmed','completed','registered','canceled'].map(x=>reg(x,x))};
const manual = (id, registrations, overrides={}) => ({...row,id,source:'manual',status:'scheduled',visibility:'public',
  registration_status:'open',external_class_id:'lw-'+id,external_session_evidence:{},max_students:12,registrations,
  landerware_sessions:[{external_session_id:'lw-'+id,starts_at:row.start_at,ends_at:row.end_at}],...overrides});
const nativeManual=manual(MANUAL,[reg('n1','confirmed'),reg('n2','active')]), nativeEmpty=manual(EMPTY,[]);
const seats=(count,more={})=>({registered:count,nativeRegistered:count,externallyRegistered:0,holds:0,capacity:12,remaining:12-count,...more});
let app;
async function boot(){
  if(app)return app;
  const tmp=mkdtempSync(join(tmpdir(),'pz-owner-'));
  const source=resolve(__dirname,'../supabase/functions');
  for(const path of ['canonical-session-workspace','_shared'])cpSync(join(source,path),join(tmp,path),{recursive:true});
  const sched=join(tmp,'canonical-scheduling-demand');
  require('node:fs').mkdirSync(sched);
  cpSync(join(source,'canonical-scheduling-demand','manual-checkout-demand-proof.ts'),join(sched,'manual-checkout-demand-proof.ts'));
  const handler=join(tmp,'canonical-session-workspace/index.ts'), data=readFileSync(handler,'utf8');
  writeFileSync(handler,data.replace(/^import "jsr:[^"]+";\s*/m,''));
  let entry;
  globalThis.Deno={env:{get:k=>({SUPABASE_URL:'https://fixture.invalid',SUPABASE_SERVICE_ROLE_KEY:'isolated-test-only'})[k]},serve:h=>{entry=h}};
  const oldFetch=globalThis.fetch, expiry=new Date(Date.now()+30*86400000).toISOString();
  globalThis.fetch=async (url,init)=>{
    const u=new URL(url);
    assert.equal(u.origin,'https://fixture.invalid');
    if(u.pathname.endsWith('/owner_browser_sessions')){
      const proof=u.searchParams.get('token_sha256');
      return Response.json(proof==='eq.'+createHash('sha256').update(token).digest('hex')?[{expires_at:expiry,grant:{expires_at:expiry}}]:[]);
    }
    if(u.pathname.endsWith('/class_sessions')){
      const select=u.searchParams.get('select');
      assert.match(select,/canonical_lead:people!class_sessions_lead_instructor_id_fkey/);
      assert.match(select,/instructor_roles:class_session_instructors!class_session_instructors_class_session_id_fkey/);
      assert.match(select,/landerware_sessions_class_session_id_fkey\(external_session_id,starts_at,ends_at\)/);
      const id=u.searchParams.get('id')?.slice(3);
      return Response.json(id?[row,nativeManual,nativeEmpty].filter(r=>r.id===id):[row,nativeManual,nativeEmpty]);
    }
    if(u.pathname.endsWith('/landerware_public_seat_state')){
      const {p_session_id:id}=JSON.parse(init.body);
      assert.equal(init.method,'POST');
      assert.ok([MANUAL,EMPTY].includes(id),'never proxy seat proof for unrelated sessions');
      return Response.json(seats(id===MANUAL?2:0));
    }
    if(u.pathname.endsWith('/enrollware_reconciliation_health'))return Response.json({sessions:[]});
    if(u.pathname.endsWith('/participant_credentials')||u.pathname.endsWith('/class_session_documents'))return Response.json([]);
    throw Error('Unexpected fixture request: '+u.pathname);
  };
  const mod=await import(pathToFileURL(handler).href);
  const staff=await import(pathToFileURL(join(tmp,'canonical-session-workspace/instructor-assignment.ts')).href);
  const proof=await import(pathToFileURL(join(tmp,'_shared/external-roster-proof.ts')).href);
  app={entry,mod,staff,proof,dispose(){globalThis.fetch=oldFetch;delete globalThis.Deno;rmSync(tmp,{recursive:true,force:true})}};
  return app;
}
test('exact owner handler denies anonymous/invalid calls and agrees across list, detail, proof, and members',async()=>{
  const {entry}=await boot();
  const end='https://edge.fixture.invalid/functions/v1/canonical-session-workspace';
  const get=(q,t)=>entry(new Request(end+'?'+q,{headers:t?{'x-landerware-owner-session':t}:{}}));
  assert.equal((await get('session_id='+ID)).status,401);
  assert.equal((await get('session_id='+ID,'lw_s_'+'b'.repeat(64))).status,401);
  const d=await get('session_id='+ID,token); assert.equal(d.status,200);
  const payload=await d.json(), current=payload.session;
  assert.equal(current.session_id,ID); assert.equal(current.participant_count,4);
  assert.deepEqual(new Set(current.registration_ids),new Set(['active','confirmed','completed','registered']));
  assert.equal(current.registered_count,current.participants.length);
  assert.equal(current.instructor_assignment.lead_name,'Fixture Lead');
  assert.deepEqual(current.instructor_assignment.assistants,[{name:'Fixture Assistant',active:true}]);
  const list=await get('from=2026-12-27&to=2026-12-28',token);
  const summary=(await list.json()).sessions[0];
  assert.deepEqual(summary.registration_ids,current.registration_ids);
  assert.deepEqual(summary.instructor_assignment,current.instructor_assignment);
});
test('owner-local proof preserves deployed native predicates without widening other callers',async()=>{
  const {mod,proof}=await boot();
  assert.equal(proof.registrationProof(row).count_available,false);
  const verifiedPool={...row,source:'910cpr-2027-pool',external_class_id:'nseaswim-pool-family-2027-02-15'};
  assert.equal(mod.summarizeSession(verifiedPool).participant_count,4);
  assert.equal(mod.summarizeSession({...row,external_session_evidence:{}}).participant_count,null);
  const external={...row,source:'enrollware',external_class_id:'1234',registration_backend:'enrollware',registrations:[{...reg('active','active'),external_registration_id:'id-active'}]};
  assert.equal(mod.summarizeSession(external).participant_count,null);
  assert.equal(mod.summarizeSession({...external,external_reconciliation:{complete:true,source_observed_at:new Date().toISOString(),active_registration_count:1,active_external_registration_ids:['id-active']}}).participant_count,1);
  assert.equal(mod.summarizeSession({...external,external_reconciliation:{complete:true,source_observed_at:new Date(Date.now()-7200000).toISOString(),active_registration_count:1,active_external_registration_ids:['id-active']}}).participant_count,null);
});
test('canonical instructor projection reuses all seven private guard cases',async()=>{
  const {staff}=await boot();
  const lead=fixtureLead;
  const assistant={role:'assistant',instructor_id:'assistant',person:{id:'assistant',display_name:'Assistant',active:true}};
  const base={lead_instructor_id:PERSON,canonical_lead:lead,instructor_roles:[]};
  const matching={role:'lead',instructor_id:PERSON,person:lead};
  const cases=[
    [{...base,instructor_roles:[matching,assistant]},'assigned',1,true],
    [{...base,lead_instructor_id:null,canonical_lead:null},'unassigned',0,false],
    [{...base,canonical_lead:{...lead,active:false}},'inactive_lead_review',0,false],
    [{...base,instructor_roles:[{...assistant,role:'lead'}]},'assignment_conflict',0,false],
    [{...base,instructor_roles:[{...matching,role:'assistant'}]},'assignment_conflict',0,false],
    [{...base,instructor_roles:[assistant,assistant]},'assigned',1,false],
    [{...base,canonical_lead:null},'unassigned',0,false],
  ];
  for(const [input,state,count,corroborated] of cases){
    const obj=staff.instructorAssignment(input);
    assert.deepEqual([obj.state,obj.assistants.length,obj.lead_corroborated],[state,count,corroborated]);
  }
  assert.equal(staff.instructorAssignment({...base,instructor_roles:undefined}).state,'assignment_unavailable');
  assert.equal(staff.instructorAssignment({...base,instructor_roles:[{...assistant,person:null}]}).assistants_state,'unverified');
});
test('authorized exact self-bound manual and truly empty native classes agree between list and detail',async()=>{
  const {entry}=await boot();
  const endpoint='https://edge.fixture.invalid/functions/v1/canonical-session-workspace';
  const get=q=>entry(new Request(endpoint+'?'+q,{headers:{'x-landerware-owner-session':token}}));
  const list=(await (await get('from=2026-12-27&to=2026-12-28')).json()).sessions;
  for(const [key,expected] of [[MANUAL,2],[EMPTY,0]]){
    const response=await get('session_id='+key);
    assert.equal(response.status,200);
    const detail=(await response.json()).session, summary=list.find(r=>r.session_id===key);
    assert.equal(detail.roster_available,true);
    assert.equal(detail.participant_count,expected);
    assert.equal(detail.participant_count,detail.participants.length);
    assert.deepEqual(detail.registration_ids,summary.registration_ids);
    assert.equal(detail.native_manual_seat_proof,true);
    assert.equal(detail.instructor_assignment.lead_name,'Fixture Lead');
  }
});
test('manual native proof rejects wrong IDs, ambiguous/workspace mismatch, stale/unknown and external seat proofs',async()=>{
  const {mod}=await boot();
  for(const input of [
    {...nativeManual,external_class_id:'lw-'+EMPTY},
    {...nativeManual,landerware_sessions:[]},
    {...nativeManual,landerware_sessions:[...nativeManual.landerware_sessions,...nativeManual.landerware_sessions]},
    {...nativeManual,landerware_sessions:[{...nativeManual.landerware_sessions[0],external_session_id:'foreign'}]},
    {...nativeManual,landerware_sessions:[{...nativeManual.landerware_sessions[0],ends_at:nativeManual.start_at}]},
    {...nativeManual,registration_backend:'enrollware'},
    {...nativeManual,visibility:'private'},
  ])assert.equal(mod.summarizeSession(input,seats(2)).participant_count,null);
  for(const data of [null,seats(1),seats(2,{externallyRegistered:1,nativeRegistered:1}),seats(2,{remaining:12})])
    assert.equal(mod.summarizeSession(nativeManual,data).participant_count,null);
});
test.after(()=>app?.dispose());
