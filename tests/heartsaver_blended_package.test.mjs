import test from 'node:test';
import assert from 'node:assert/strict';
import { HEARTSAVER_BLENDED_PACKAGES as packages, resolveHeartsaverBlendedPackage as form,
  buildPaidBlendedFulfillment as assignments } from '../supabase/functions/_shared/heartsaver-blended-package.mjs';

const key='heartsaver-first-aid-cpr-aed-blended';
const selection={packageKey:key,publicCourseId:'329495',path:'blended_package'};
const release={packageKey:key,enabled:true,productId:'product-fixture',currency:'usd',
  configuredPackageCents:9500,courseBindingVerified:true,signedSandboxFulfillmentVerified:true};
const inventory={productId:'product-fixture',sku:'25-1440',active:true,fulfillmentMode:'digital_code',
  customerDeliveryVerified:true,exactConfiguration:true,availableUnits:2};
test('published package totals match each specific AHA online SKU',()=>{
  assert.deepEqual(Object.values(packages).map(p=>[p.publicCourseId,p.totalCents,p.onlineSku]),
    [['329495',9500,'25-1440'],['209808',8000,'25-1401'],['251545',9500,'25-1404']]);
});
test('no enabling configuration, no package or implied delivery on existing skills-only',()=>{
  assert.equal(form(selection),null);
  assert.equal(form({...selection,path:'skills_only'},release,inventory),null);
  assert.equal(form({...selection,publicCourseId:'509474'},release,inventory),null);
  assert.equal(form({...selection,packageKey:'toString'},release,inventory),null);
});
test('included course is a zero-extra-charge line within the approved total and no buy link',()=>{
  const model=form(selection,release,inventory,2);
  assert.equal(model.totalCents,19000);
  assert.equal(model.included[0].information,'Included');
  assert.equal(model.included[0].additionalCents,0);
  assert.equal(model.included[0].notice,'Online course included; 910CPR sends access separately after payment.');
  assert.equal(Object.hasOwn(model.included[0],'url'),false);
});
for(const patch of [{enabled:false},{configuredPackageCents:5500},{courseBindingVerified:false},{signedSandboxFulfillmentVerified:false}])
  test('stop when release witness disagrees: '+Object.keys(patch)[0],()=>assert.equal(form(selection,{...release,...patch},inventory),null));
for(const patch of [{availableUnits:0},{availableUnits:1},{sku:'20-1471'},{sku:'25-1404'},{productId:'other'},{active:false},{customerDeliveryVerified:false},{exactConfiguration:false}])
  test('stock and exact verified delivery required: '+JSON.stringify(patch),()=>assert.equal(form(selection,release,{...inventory,...patch},2),null));
test('peer programs are catalogued without enabling an unverified purchase',()=>{
  const p=packages['heartsaver-pediatric-blended'];
  assert.equal(form({path:'blended_package',packageKey:p.key,publicCourseId:p.publicCourseId},
    {...release,packageKey:p.key,configuredPackageCents:p.totalCents},{...inventory,sku:p.onlineSku}),null);
});
const profile={packageKey:key,productId:'product-fixture',expectedSku:'25-1440',currency:'usd'};
const students=[{registrationId:'first'},{registrationId:'second'}];
const reservations=students.map((s,i)=>({...s,unitId:'unit-'+i,productId:'product-fixture',sku:'25-1440',state:'reserved_for_paid_registration'}));
const paid={verifiedPaid:true,trustedBound:profile,orderTotalCents:19000,students,reservations};
test('one unique reserved unit per paid registration goes to an idempotent private delivery queue',()=>{
  assert.equal(assignments(paid)[0].delivery,'manual_internal');
  assert.equal(assignments(paid)[0].templateKey,'retail-addon-fulfillment-v2');
  assert.deepEqual(assignments(paid).map(x=>x.idempotencyKey),['heartsaver-online:first','heartsaver-online:second']);
  assert.deepEqual(assignments({...paid,reservations:[...reservations].reverse()}),assignments(paid));
});
for (const patch of [{verifiedPaid:false},{orderTotalCents:11000},{reservations:[reservations[0]]},
  {reservations:[reservations[0],{...reservations[1],unitId:reservations[0].unitId}]},
  {reservations:[reservations[0],{...reservations[1],sku:'25-1404'}]}])
  test('paid fulfillment fails closed: '+JSON.stringify(patch),()=>assert.equal(assignments({...paid,...patch}),null));
