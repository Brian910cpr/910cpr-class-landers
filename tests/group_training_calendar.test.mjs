import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const require=createRequire(import.meta.url);
const {easternDay,dayRange,attributedLink}=require('../docs/assets/group-training-calendar.js');

test('date boundary follows Eastern time rather than the server date',()=>{
  assert.equal(easternDay(new Date('2026-12-06T02:00:00Z')),'2026-12-05');
  assert.equal(easternDay(new Date('2026-12-06T05:00:00Z')),'2026-12-06');
  assert.equal(easternDay(new Date('2026-07-06T03:59:00Z')),'2026-07-05');
});
test('request calendar spans month/year boundaries and leap day',()=>{
  const days=dayRange('2027-12-31');
  assert.equal(days.size,366);
  assert.ok(days.has('2028-02-29'));
  assert.equal([...days.keys()].at(-1),'2028-12-30');
  assert.ok(!days.has('2027-12-30'));
});
test('course link preserves campaign reference without copying contact fields',()=>{
  const source=new URL('https://www.910cpr.com/group-training.html?utm_source=910cpr_outreach&utm_content=PTEST&email=private%40example.com#group-heartsaver');
  const next=new URL(attributedLink('/courses/heartsaver-first-aid-cpr-aed.html#course',source),source);
  assert.equal(next.pathname,'/courses/heartsaver-first-aid-cpr-aed.html');
  assert.equal(next.searchParams.get('utm_content'),'PTEST');
  assert.equal(next.searchParams.get('utm_source'),'910cpr_outreach');
  assert.equal(next.searchParams.has('email'),false);
  assert.equal(next.hash,'#course');
});
test('legacy group alias keeps campaign reference and preferred date',()=>{
  let target;
  vm.runInNewContext(readFileSync(new URL('../docs/assets/group-training-flow.js',import.meta.url),'utf8'),{
    URL,location:{href:'https://www.910cpr.com/group/?utm_content=PTEST&preferred_date=2026-12-20#group-heartsaver',replace:value=>{target=value;}}
  });
  const next=new URL(target,'https://www.910cpr.com');
  assert.equal(next.pathname,'/group-training.html');
  assert.equal(next.searchParams.get('utm_content'),'PTEST');
  assert.equal(next.searchParams.get('preferred_date'),'2026-12-20');
  assert.equal(next.hash,'#group-heartsaver');
});
test('BLS alias retains attribution when opening its standalone quote',()=>{
  let target;
  vm.runInNewContext(readFileSync(new URL('../docs/assets/group-training-flow.js',import.meta.url),'utf8'),{
    URL,location:{href:'https://www.910cpr.com/group/?program=AHA%20BLS%20Group&utm_campaign=example&utm_content=PTEST',replace:value=>{target=value;}}
  });
  const next=new URL(target,'https://www.910cpr.com');
  assert.equal(next.pathname,'/bls-group/');
  assert.equal(next.searchParams.get('utm_content'),'PTEST');
  assert.equal(next.searchParams.get('utm_campaign'),'example');
});
