import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';
import {groupRequest} from '../supabase/functions/group-request/core.mjs';

const script = readFileSync(new URL('../docs/assets/group-request.js', import.meta.url), 'utf8');
const html = readFileSync(new URL('../docs/group-training.html', import.meta.url), 'utf8');
const generator = readFileSync(new URL('../scripts/build_slug_hubs.py', import.meta.url), 'utf8');
const start = Date.parse('2026-11-21T18:01:00Z');
const id = '654efac4-3a18-4c7e-82e7-b30fe015b111';
const endpoint = 'https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/group-request';
const baseFields = {name:'Fixture Person', email:'example@example.com', program:'BLS On-Site', request_type:'group', headcount:'18', companyWebsite:'', comments:'Onsite class', preferred_times:''};
const positive = {
  schemaVersion:'group-request-windows.v1', timeZone:'America/New_York',
  publishedAt:'2026-11-21T18:00:00Z', validUntil:'2026-11-21T18:05:00Z',
  windows:[
    {start:'2026-11-26T15:00:00Z',end:'2026-11-26T20:00:00Z'},
    {start:'2026-11-27T03:00:00Z',end:'2026-11-27T08:00:00Z'},
    {start:'2026-11-27T15:00:00Z',end:'2026-11-27T20:00:00Z'},
  ],
};
const response = (body, code=200) => ({ok:code >= 200 && code < 300, headers:{get:()=> 'application/json'}, json:async()=>body});

class Field {
  constructor(data={}) { Object.assign(this,{value:'',textContent:'',disabled:false,listeners:{},options:[]},data); }
  addEventListener(key, fn) { this.listeners[key] = fn; }
  add(value) { this.options.push(value); }
  replaceChildren(value) { this.value = value.value; this.options = [value]; }
}

async function setup({query='',snapshot=positive,post=[],valid=true,hostname='www.910cpr.com'}={}) {
  let now = start, tabSync = true;
  const dt = class extends Date { static now(){ return now; } };
  const buttons = new Field({type:'submit'});
  const status = new Field();
  const named = Object.fromEntries(Object.entries(baseFields).map(([k,value])=>[k,new Field({value})]));
  named.program.tagName='SELECT';
  const date = new Field({type:'date'}), picker = new Field({hidden:true}), selection = new Field({tagName:'SELECT'});
  const windowStatus = new Field(), industryContext = new Field({hidden:true}), setting = new Field({tagName:'SELECT'});
  const blsBox = new Field({hidden:true}), material = new Field({tagName:'SELECT',value:'book'}), estimate = new Field();
  const timers = [], requests = [], generatedIds = [];
  const handles = new Map(Object.entries({'[type="submit"]':buttons,'[data-group-preferred-date]':date,'[data-group-window-picker]':picker,'[data-group-window]':selection,'[data-group-window-status]':windowStatus,'[data-group-industry-context]':industryContext,'[data-group-setting]':setting,'[data-bls-group-options]':blsBox,'[data-bls-group-format]':material,'[data-bls-group-estimate]':estimate}));
  const elements = [...Object.values(named),buttons,date,selection,setting];
  elements.namedItem = k => named[k];
  const form = new Field({elements,reportValidity:()=>valid,querySelector:k=>handles.get(k)});
  const window = new Field({location:{search:query,hostname},setTimeout:fn=>timers.push(fn)});
  const context = vm.createContext({
    URLSearchParams, Date: dt, window,
    crypto:{randomUUID:()=>{generatedIds.push(id);return id;}},
    AbortSignal:{timeout:ms=>ms}, Option: class{constructor(label,value){Object.assign(this,{label,value});}},
    FormData:function(){return Object.entries(named).map(([k,v])=>[k,v.value]);},
    document:{getElementById:()=>status,querySelector:k=>k==='[data-group-request]'?form:{removeAttribute:key=>{assert.equal(key,'data-sync-program');tabSync=false;}}},
    fetch:async (url,options)=>{
      requests.push({url,options});
      if (url === '/data/group-request-windows.json') {
        if (snapshot instanceof Error) throw snapshot;
        return snapshot===null?response({},404):response(snapshot);
      }
      assert.equal(url,endpoint);
      const result = post.shift();
      if (result instanceof Error) throw result;
      const body = JSON.parse(options.body);
      groupRequest(body); // Real unchanged Edge validation; no network or service write.
      return result || response({received:true,reference:id});
    },
  });
  vm.runInContext(script,context);
  // Later hub-ui boot is allowed to set a program for original legacy tab flows only.
  if (tabSync && query.includes('program=First+Aid')) named.program.value='First Aid / CPR / AED';
  await new Promise(resolve=>setImmediate(resolve));
  now += 1800;
  const posts=()=>requests.filter(x=>x.url===endpoint);
  return {
    status, named, date, picker, selection, windowStatus, industryContext, setting, blsBox, material, estimate, requests, generatedIds, buttons, posts,
    postBody:()=>JSON.parse(posts().at(-1).options.body),
    selectDate(value){date.value=value;date.listeners.change();},
    submit(){return form.listeners.submit({preventDefault(){}});},
    tick(ms){now+=ms;},
    freezeExpiry(){timers.forEach(t=>t());},
    restore(){window.listeners.pageshow();},
  };
}

test('HTML and authoritative generator stay aligned; preferences are optional and only existing transport fields have names', () => {
  const form = s=>s.match(/<form data-group-request>[\s\S]*?<\/form>/)[0];
  assert.equal(form(html),form(generator));
  assert.match(html,/\/assets\/group-request\.js\?v=20261129-bls-group2/);
  assert.match(generator,/\/assets\/group-request\.js\?v=20261129-bls-group2/);
  assert.doesNotMatch(form(html), /<[^>]*name="(?:industry|date|selectedWindow|start|end)"/);
  assert.match(form(html),/website<input name="companyWebsite"/i);
});

test('no preferred time is required; snapshot fetch is anonymous, referrer-free and same origin; legacy program unchanged',async()=>{
  const x = await setup();
  assert.equal(x.picker.hidden,true);
  assert.equal(x.requests.length,1);
  const {url,options} = x.requests[0];
  assert.equal(url,'/data/group-request-windows.json');
  assert.equal(options.mode,'same-origin'); assert.equal(options.credentials,'omit');
  assert.equal(options.redirect,'error'); assert.equal(options.referrerPolicy,'no-referrer');
  assert.equal(options.method,'GET'); assert.equal(options.body,undefined);
  await x.submit();
  const posted=x.postBody();
  assert.equal(posted.program,'BLS On-Site');assert.equal(posted.preferred_times,'');
  assert.equal(posted.comments,'Onsite class');
  assert.match(x.status.textContent,/Reference .+not booked yet/);
});

test('matching date offers only exact five-hour windows, in ET, including overnight display; no hold is implied',async()=>{
  const x = await setup({query:'?industry=childcare'});
  assert.equal(x.picker.hidden,true);
  x.selectDate('2026-11-26');
  assert.equal(x.picker.hidden,false);
  assert.equal(x.selection.options.length,3);
  assert.match(x.selection.options[2].label,/to Fri, Nov 27, 2026/);
  x.selection.value=positive.windows[0].start;
  await x.submit();
  const sent=x.postBody();
  assert.equal(sent.program,'Not sure / help us choose');
  assert.match(sent.preferred_times,/Thu, Nov 26, 2026, 10:00 AM–3:00 PM ET \(not reserved\)/);
  assert.equal(sent.comments,'Industry page: Childcare & preschool\n\nOnsite class');
  assert.equal(sent.industry,undefined);
  assert.equal(sent.requestId,id);
});

test('missing, failed, stale, wrong duration, extra private keys or too-long leases keep date and other notes working',async()=>{
  for(const snapshot of [null,new Error('fetch blocked'),{...positive,validUntil:'2026-11-21T18:01:00Z'},
    {...positive,validUntil:'2026-11-21T18:06:00Z'}, {...positive, secret:'no-display'},
    {...positive,windows:[{...positive.windows[0],end:'2026-11-26T19:30:00Z'}]},
    {...positive,windows:[{...positive.windows[0],instructor:'not public'}]}]){
    const x=await setup({snapshot});
    x.selectDate('2026-11-26');
    assert.equal(x.picker.hidden,true);
    x.named.preferred_times.value='Actually Thursday afternoon could work';
    await x.submit();
    assert.equal(x.postBody().preferred_times,'Preferred date: 2026-11-26 (Eastern)\nActually Thursday afternoon could work');
  }
});

test('another date, time notes without a date, and tab-selected non-industry program remain supported',async()=>{
  let x=await setup({query:'?program=First+Aid'});
  x.selectDate('2026-11-28');
  assert.equal(x.picker.hidden,true);
  await x.submit();
  assert.equal(x.postBody().program,'First Aid / CPR / AED');
  assert.equal(x.postBody().preferred_times,'Preferred date: 2026-11-28 (Eastern)');
  x=await setup();
  x.named.preferred_times.value='Any Tuesday after lunch';
  await x.submit();
  assert.equal(x.postBody().preferred_times,'Any Tuesday after lunch');
});

test('expiry after selecting a slot removes it and announces the fallback; forged option does not submit',async()=>{
  const x=await setup();
  x.selectDate('2026-11-26');x.selection.value=positive.windows[0].start;
  x.tick(5*60*1000);x.freezeExpiry();
  assert.equal(x.picker.hidden,true);
  assert.match(x.windowStatus.textContent,/no longer suggested/);
  await x.submit();
  assert.equal(x.postBody().preferred_times,'Preferred date: 2026-11-26 (Eastern)');
  const y=await setup();
  y.selectDate('2026-11-26');y.selection.value='2123-02-02T10:00:00Z';
  await y.submit();
  assert.equal(y.posts().length,0);
  assert.match(y.status.textContent,/Review your date/);
});

test('reject unknown, duplicate, wrong case, prefix, prototype names, and URL personal data as origin',async()=>{
  for(const query of ['?industry=childcare%20','?industry=Childcare','?industry=childcare-x','?industry=childcare&industry=childcare','?industry=__proto__','?industry=%3Cscript%3E','?industry=nobody%40example.net']){
    const x=await setup({query});
    assert.equal(x.industryContext.hidden,true);
    await x.submit();
    assert.equal(x.postBody().comments,'Onsite class',query);
    assert.equal(x.postBody().program,'BLS On-Site',query);
  }
  const valid=await setup({query:'?industry=dental-offices&email=untrusted%40example.net'});
  valid.named.program.value='First Aid / CPR / AED';
  await valid.submit();
  assert.equal(valid.postBody().comments,'Industry page: Dental practices\n\nOnsite class');
  assert.equal(valid.postBody().email,'example@example.com');
  assert.equal(valid.postBody().program,'First Aid / CPR / AED');
});

test('timeout and 503 retry the exact same byte payload and UUID; editing or expiry never amend saved details',async()=>{
  const timeout=new Error('timed out');timeout.name='TimeoutError';
  const x=await setup({query:'?industry=merchant-mariners',post:[timeout,response({error:'Could not confirm'},503)]});
  x.selectDate('2026-11-26');x.selection.value=positive.windows[0].start;
  await x.submit();
  assert.match(x.status.textContent,/timed out.+originally submitted details/);
  assert.equal(x.named.comments.readOnly,true);
  assert.equal(x.selection.disabled,true);
  x.named.comments.value='A change must not accidentally update the prior submission';
  x.named.program.value='Edited';x.date.value='2026-11-27';
  x.tick(5*60*1000);x.restore();
  await x.submit();
  assert.match(x.status.textContent,/Could not confirm.+originally submitted details/);
  await x.submit();
  assert.match(x.status.textContent,/Request received/);
  await x.submit();
  assert.equal(x.posts().length,3);
  assert.equal(new Set(x.posts().map(p=>p.options.body)).size,1);
  assert.deepEqual(x.generatedIds,[id]);
});

test('preserves native required input checks, anti-spam timer and no false receipt',async()=>{
  let x=await setup({valid:false});
  await x.submit();assert.equal(x.posts().length,0);
  x=await setup({post:[response({received:true},200)]});
  x.tick(-400);
  await x.submit();assert.equal(x.posts().length,0);assert.match(x.status.textContent,/wait a moment/);
  x.tick(800);await x.submit();
  assert.doesNotMatch(x.status.textContent,/Request received/);assert.equal(x.buttons.disabled,false);
});


test('group quote sequence preserves optional timing, headcount and the selected training setting',async()=>{
  const form = html.match(/<form data-group-request>[\s\S]*?<\/form>/)[0];
  const legends = [...form.matchAll(/<legend>([^<]+)<\/legend>/g)].map(match=>match[1]);
  assert.deepEqual(legends,['1. Choose a course family','2. Choose a date or ask for another time','3. Tell us how many','4. Request your quote']);
  assert.match(form,/name="headcount" required/);
  const x=await setup({snapshot:null});
  x.named.program.value='';
  x.setting.value='910CPR training bus';
  x.named.preferred_times.value='Any Friday at 10 a.m.';
  await x.submit();
  const body=x.postBody();
  assert.equal(body.program,'Not sure / help us choose');
  assert.equal(body.preferred_times,'Any Friday at 10 a.m.');
  assert.equal(body.headcount,'18');
  assert.equal(body.comments,'Training setting: 910CPR training bus\n\nOnsite class');
  assert.doesNotMatch(x.status.textContent,/paid|price is locked/i);
  assert.match(x.status.textContent,/not booked yet.*quote/);
});


test('public branch preview can validate fields but never sends a group request',async()=>{
  const x=await setup({hostname:'branch.910cpr-class-landers.pages.dev'});
  await x.submit();
  assert.equal(x.posts().length,0);
  assert.match(x.status.textContent,/Preview validated.*No group request, booking, or payment/);
});

test('group bookmarks preselect only the exact course family and make ACLS/PALS request-only',async()=>{
  for(const [family,program] of [['bls','BLS Group'],['heartsaver','First Aid / CPR / AED'],['acls','ACLS'],['pals','PALS'],['arc-bls','American Red Cross BLS'],['arc-cpr','American Red Cross CPR / AED'],['hsi-bls','HSI BLS'],['hsi-cpr','HSI CPR / AED']]){
    const x=await setup({query:'?group='+family});
    assert.equal(x.named.program.value,program);
    assert.equal(x.buttons.textContent,['acls','pals'].includes(family)?'Request a written quote':'Request my quote');
    await x.submit();
    assert.equal(x.postBody().program,program);
    assert.equal(x.postBody().preferred_times,'');
  }
  for(const query of ['?group=__proto__','?group=BLS','?group=acls&group=pals']){
    assert.equal((await setup({query})).named.program.value,'BLS On-Site');
  }
});

test('BLS Group has a five-hour block and charges one instructor fee plus one material per person', async () => {
  const x = await setup({query:'?group=bls'});
  assert.equal(x.blsBox.hidden,false);
  assert.equal(x.material.required,true);
  x.named.headcount.value = '12';
  x.named.headcount.listeners.input();
  assert.match(x.estimate.textContent,/\$832\.40.*\$350\.00.*12 × \$20\.00 for cards and supplies.*12 × \$20\.20/);
  x.material.value='heartcode';
  x.material.listeners.change();
  assert.match(x.estimate.textContent,/\$1,046\.00.*\$350\.00.*12 × \$20\.00 for cards and supplies.*12 × \$38\.00/);
  await x.submit();
  assert.equal(x.postBody().headcount,'12');
  assert.match(x.postBody().comments,/300-minute.*HeartCode.*25-3553/);
  assert.doesNotMatch(x.postBody().comments,/\$1,046/);
});
test('BLS Group rejects unknown material and does not affect another provider', async () => {
  const x = await setup({query:'?group=bls'});
  x.material.value='__proto__';
  await x.submit();
  assert.equal(x.posts().length,0);
  assert.match(x.status.textContent,/Choose a BLS Group format/);
  x.named.program.value='HSI BLS';
  x.named.program.listeners.change();
  assert.equal(x.blsBox.hidden,true);
  assert.equal(x.material.required,false);
  assert.equal(x.estimate.textContent,'');
  await x.submit();
  assert.doesNotMatch(x.postBody().comments,/BLS Group|AHA item/);
});
