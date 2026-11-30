import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {test} from 'node:test';
const from = path=>fs.readFileSync(new URL('../'+path,import.meta.url),'utf8');
const script=from('docs/assets/group-training-flow.js');
function visit(path){
  const fields={};
  const form={elements:{namedItem:key=> fields[key] ??= {value:''}}};
  const location={href:'https://www.910cpr.com'+path,replace(value){this.target=value}};
  vm.runInNewContext(script,{location,URL,document:{querySelector:selector=>selector==='[data-group-request]'?form:null}});
  return {target:location.target,fields:Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.value]))};
}
test('group legacy bookmarks preserve exact programs and dates without becoming reservations',()=>{
  assert.equal(visit('/group.html').target,'/group-training.html');
  assert.equal(visit('/group.html#group-acls').target,'/group-training.html#group-acls');
  assert.equal(visit('/request_group_session.html?request_type=group&program=HeartCode+BLS+Group+Skills&headcount=8').target,'/bls-group/?headcount=8&format=heartcode');
  assert.equal(visit('/request_group_session.html?request_type=group&program=AHA+ACLS+Group&preferred_date=2026-12-07&preferred_time=10%3A00').target,'/group-training.html?program=AHA+ACLS+Group&preferred_date=2026-12-07&preferred_time=10%3A00#request-form');
});
test('separate individual or future-session requests do not enter group flow',()=>{
  assert.equal(visit('/request_group_session.html?program=AHA+Heartsaver+CPR+AED&preferred_date=2026-12-07').target,undefined);
  assert.equal(visit('/request_group_session.html?program=AHA+Heartsaver+CPR+AED&request_type=future_block').target,undefined);
});
test('canonical form does not silently default to BLS and BLS carries quote selections plus an optional date',()=>{
  assert.equal(visit('/group-training.html').fields.program,'');
  assert.equal(visit('/group-training.html#group-acls').fields.program,'AHA ACLS Group');
  assert.equal(visit('/group-training.html?program=AHA+PALS+Group#request-form').fields.program,'AHA PALS Group');
  assert.deepEqual(visit('/group-training.html?program=AHA+BLS+Group&headcount=8&format=heartcode&setting=bus&preferred_date=2026-12-07&preferred_time=10%3A00#request-form').fields,{
    program:'AHA BLS Group',headcount:'8',preferred_times:'2026-12-07 at 10:00 Eastern',comments:'Format: HeartCode BLS Online plus hands-on skills\nSetting: 910CPR mobile classroom'
  });
});
test('public group chooser has seven real paths and does not expose obsolete group package prices',()=>{
  const html=from('docs/group-training.html'), old=from('docs/request_group_session.html');
  assert.equal([...html.matchAll(/data-group-request/g)].length,1);
  assert.match(html,/href="#group-bls">Get BLS Group Quote/);
  for(const slug of ['heartsaver','arc','hsi','acls','pals','family-cpr'])assert.match(html,new RegExp('id="group-'+slug+'"'));
  assert.doesNotMatch(old,/\$(?:700|999) for up to 12 participants/);
  assert.doesNotMatch(html,/request_group_session\.html/);
});

test('family pages target the selected Group Training bookmark, and BLS reuses its quote calendar in place',()=>{
  const html=from('docs/group-training.html');
  for(const slug of ['bls','heartsaver','arc','hsi','acls','pals','family-cpr']){
    assert.match(from('docs/'+slug+'.html'),new RegExp('href="/group-training.html#group-'+slug+'"'));
    assert.equal([...html.matchAll(new RegExp('id="group-'+slug+'"','g'))].length,1);
    assert.match(html,new RegExp('href="#group-'+slug+'"'));
  }
  assert.match(html,/data-src="\/bls-group\/\?embedded=1"/);
  assert.match(from('docs/bls-group/index.html'),/href="#group-calendar"/);
});

test('unpriced groups can open an optional date selector without implying a reservation',()=>{
  const html=from('docs/group-training.html');
  assert.match(html,/data-group-date-selector/);
  assert.match(html,/preferred times, not open appointments/);
  assert.equal(visit('/group-training.html#group-arc').fields.program,'American Red Cross Group Training');
  assert.equal(visit('/group-training.html#group-hsi').fields.program,'HSI Group Training');
  assert.equal(visit('/group-training.html#group-other').fields.program,'');
});

test('hash changes on the open page select the correct request or load the BLS group calendar',()=>{
  const fields={};
  const form={elements:{namedItem:key=>fields[key]??={value:''}}};
  const frame={hidden:true,dataset:{src:'/bls-group/?embedded=1'},addEventListener(){}};
  const location={href:'https://www.910cpr.com/group-training.html',hash:''};
  let navigate;
  const window={addEventListener(name,callback){if(name==='hashchange')navigate=callback;}};
  const document={querySelector:s=>s==='[data-group-request]'?form:s==='[data-bls-group-frame]'?frame:null};
  vm.runInNewContext(script,{location,URL,window,document});
  assert.equal(frame.hidden,true);
  location.hash='#group-pals';navigate();
  assert.equal(fields.program.value,'AHA PALS Group');
  location.hash='#group-bls';navigate();
  assert.equal(frame.hidden,false);
  assert.equal(frame.src,'/bls-group/?embedded=1');
});

test('all family selectors end with an illustrated Group Training card and CTA',()=>{
  for(const slug of ['bls','heartsaver','arc','hsi','acls','pals','family-cpr']){
    const page=from('docs/'+slug+'.html');
    const card=page.match(/<section class="course-selector-footer" id="group"[\s\S]*?<\/section>/)?.[0];
    assert.ok(card,slug);
    assert.match(card,/<img src="\/images\/[^"]+"[^>]+alt="[^"]+"/);
    assert.match(card,new RegExp('href="/group-training.html#group-'+slug+'"'));
    assert.ok(page.indexOf(card)<page.indexOf('<div id="skills-course-option-list"'),slug);
  }
  assert.equal(visit('/group-training.html#group-family-cpr').fields.program,'AHA Family & Friends CPR Group');
});
