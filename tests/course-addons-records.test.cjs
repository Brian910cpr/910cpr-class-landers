const assert=require('node:assert/strict');
const {test}=require('node:test');
const fs=require('node:fs');
const vm=require('node:vm');
const {inspect}=require('../docs/assets/checkout-course-addons.js');
const {combine}=require('../docs/admin/course-addons.js');
const book={key:'aha_bls_provider_manual_ebook',display_name:'eBook',active:true,unit_amount:1899};
const aid={key:'aha_heartsaver_first_aid_online',display_name:'First Aid',active:true,unit_amount:6000};
test('only active supported add-ons with unambiguous pricing may appear',()=>{
  assert.equal(inspect('209806',[book],true)[0].state,'Shown at checkout');
  assert.equal(inspect('209809',[book],true)[0].state,'Not shown by checkout');
  assert.equal(inspect('209806',[book],false)[0].state,'Disabled');
  assert.equal(inspect('209806',[{...book,active:false}],true)[0].state,'Disabled');
  assert.equal(inspect('209806',[book,book],true)[0].state,'Needs review');
  assert.equal(inspect('209806',[{...book,unit_amount:'1899'}],true)[0].state,'Needs review');
  assert.equal(inspect('209806',[{...book,unit_amount:-1}],true)[0].state,'Needs review');
});
test('exact ID only: same-named courses do not inherit add-ons; unmatched entry visible',()=>{
  const rows=combine([{name:'BLS',enrollware_course_id:209806},{name:'BLS'}],[
    {course_id:'209806',course_name:'Exact',currency:'usd',active:true,addons:[book]},
    {course_id:'209809',course_name:'Other',active:true,addons:[]}
  ],inspect);
  assert.equal(rows.length,3);
  assert.equal(rows.find(r=>r.id==='209806').addons[0].price,1899);
  assert.equal(rows.find(r=>!r.id).state,'No checkout ID on this record');
  assert.equal(rows.find(r=>r.id==='209809').state,'No add-ons configured');
});
test('actual 1-2-3 form uses the same eligibility and exact amount per student',()=>{
  const source=fs.readFileSync('docs/register/index.html','utf8');
  const part=source.slice(source.indexOf('const AHA_BLS_MANUAL_URL'),source.indexOf('function studentHtml'));
  const options=vm.runInNewContext(part+';productOptions',{
    window:{LanderWareCourseAddons:{inspect}},esc:x=>x,money:x=>'$'+x.toFixed(2)
  });
  const html=options(3,{courseId:209806,addons:[book,{...aid,active:false}]});
  assert.match(html,/name="manual-3" value="ebook" data-manual-choice data-price="18.99"/);
  assert.match(html,/Manual eBook — \$18\.99/);
  assert.doesNotMatch(html,/value="online"|\$17\.49/);
  assert.match(html,/value="own-copy"/);
  assert.match(html,/value="physical"/);
  assert.match(html,/value="none"/);
  assert.equal(options(0,{courseId:209809,addons:[book]}),'');
  assert.doesNotMatch(options(0,{courseId:209806}),/value="ebook"/);
});
test('course catalog view is after owner authorization and excludes billing codes',()=>{
  const source=fs.readFileSync('supabase/functions/owner-dashboard/index.ts','utf8');
  assert.ok(source.indexOf('await authorized(req)')<source.indexOf("==='course-addons'"));
  const endpoint=source.slice(source.indexOf('async function courseCheckoutRecords'),source.indexOf('async function readMailbox'));
  assert.doesNotMatch(endpoint,/billing_codes|source_snapshot/);
});
