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
  vm.runInNewContext(script,{location,URL,document:{querySelector:()=>form}});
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
test('public group chooser has six real paths and does not expose obsolete group package prices',()=>{
  const html=from('docs/group-training.html'), old=from('docs/request_group_session.html');
  assert.equal([...html.matchAll(/data-group-request/g)].length,1);
  assert.match(html,/href="\/bls-group\/">Get BLS Group Quote/);
  for(const slug of ['heartsaver','arc','hsi','acls','pals'])assert.match(html,new RegExp('id="group-'+slug+'"'));
  assert.doesNotMatch(old,/\$(?:700|999) for up to 12 participants/);
  assert.doesNotMatch(html,/request_group_session\.html/);
});
