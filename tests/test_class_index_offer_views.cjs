'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const rows=require('../docs/assets/live-class-index.js');
const resolver=require('../docs/assets/resolved-selector-availability.js');
const now=Date.parse('2026-12-26T16:50:00Z');
const date='2026-12-29', location='Wilmington; Shipyard Blvd', page='/bls.html';
const course=(time, extra={})=>({courseId:'209806',courseName:'AHA BLS Provider',courseFamily:'BLS',
  offerType:'dynamic_appointment',scheduleRole:'open_day',availabilityBlockId:'block-a',
  instructor:'Brian Ennis',date,startTime:time,location,durationMinutes:120,...extra});
const packet=(items,extra={})=>({schemaVersion:resolver.schemaVersion,publicPage:'docs'+page,
  generatedAt:'2026-12-26T16:45:00Z',validUntil:'2026-12-26T17:00:00Z',
  liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['block-a']},
  dates:[{date,startTimes:items.map(c=>({startTime:c.startTime,courses:[c]}))}],...extra});
const feed=payload=>({...resolver,fetchCurrentPublication:async()=>payload});
const canonical={kind:'anchor',scheduleRole:'anchor',demandState:'occupied',course:{courseName:'AHA BLS Provider',location:'910CPR Office - Shipyard Blvd'},
  context:{date,startTime:'10:00'}};
test('three modes use the authoritative current barnacle role without hiding other public offers',async()=>{
  const pub=packet([course('08:00',{scheduleRole:'barnacle'}),course('09:00'),course('10:00')]);
  const load=await rows.loadOffers(feed(pub),[canonical],now,{bls:page,duplicate:page});
  assert.deepEqual(load.offers.map(x=>x.kind),['barnacle','offer']);
  assert.equal(rows.modeRows([canonical],load.offers,'anchors').length,1);
  assert.equal(rows.modeRows([canonical],load.offers,'barnacles').length,2);
  assert.equal(rows.modeRows([canonical],load.offers,'all').length,3);
  assert.equal(rows.modeRows([{...canonical,scheduleRole:'barnacle'}],load.offers,'anchors').length,0);
  assert.ok(load.offers.every(x=>x.option===undefined),'do not advertise online registration without readback');
  assert.equal(rows.selectView(load.offers,{date,course:'AHA BLS Provider',location:'910CPR Office - Shipyard Blvd'}).matched.length,2);
});
test('expired, private, full, blocked, wrong-family and non-dynamic source rows are never promoted',async()=>{
  const pub=packet([course('07:00',{isPrivate:true}),course('08:00',{isFull:true}),
    course('09:00',{availabilityBlockId:'unauthorized'}),course('10:00',{courseFamily:'PALS'}),
    course('11:00',{validUntil:'2026-12-26T16:49:00Z'}),course('12:00',{offerType:'seated_class'}),
    course('13:00',{courseName:'private@example.com'})]);
  assert.deepEqual((await rows.loadOffers(feed(pub),[],now,{bls:page})).offers,[]);
  const stale=packet([course('10:00')],{validUntil:'2026-12-26T16:49:00Z'});
  assert.deepEqual(await rows.loadOffers(feed(stale),[],now,{bls:page}),{offers:[],partial:true,unavailable:['BLS']});
});
test('failed family publication does not discard verified offers from the rest',async()=>{
  const fail={...resolver,fetchCurrentPublication:async url=>{if(url.includes('pals'))throw Error('offline');return packet([course('14:30',{scheduleRole:'barnacle'})])}};
  const result=await rows.loadOffers(fail,[],now,{pals:'/pals.html',bls:page});
  assert.equal(result.partial,true);assert.deepEqual(result.unavailable,['PALS']);assert.equal(result.offers[0].context.startTime,'14:30');
});

test('request-only times retain their label state without a per-time email destination', async()=>{
 const offered=course('08:00',{scheduleRole:'barnacle'});
 const mock={...feed(packet([offered])),registrationAction:()=>({mode:'schedule-email-request',href:'mailto:example@example.invalid?subject=individual-slot'})};
 const result=await rows.loadOffers(mock,[],now,{bls:page});
 assert.equal(result.offers.length,1);
 assert.equal(result.offers[0].requestOnly,true);
 assert.equal(result.offers[0].canCheck,false);
 assert.equal(result.offers[0].requestHref,undefined);
 assert.equal(JSON.stringify(result).includes('mailto:'),false);
});

test('an in-flight offer refresh keeps a newly unscheduled matching offer',async()=>{
 const originalNow=Date.now; Date.now=()=>now;
 try {
  const element=()=>({dataset:{},children:[],handlers:{},value:'',
   append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},
   querySelector(){return this.children.find(n=>n.tag==='h2')||element()},
   addEventListener(k,f){this.handlers[k]=f},setAttribute(){}});
  const host=element(), status=element();status.firstElementChild=element();
  const ids=Object.fromEntries(['class-filter-count','class-filter-empty','class-filter-reset',
   'class-index-more','class-index-previous','class-filter-course','class-filter-date','class-filter-location'].map(k=>[k,element()]));
  ids['class-index-feed-status']=status;
  const radio=Object.assign(element(),{checked:true,value:'all'});
  let tick, release;
  const gate=new Promise(resolve=>{release=resolve});
  const doc={defaultView:{location:{href:'https://www.910cpr.com/classes/'},setInterval(f){tick=f}},
   querySelector:()=>host,getElementById:k=>ids[k],querySelectorAll:()=>[radio],
   createElement:tag=>Object.assign(element(),{tag}),addEventListener(){}};
  const manifest=(rows,generation)=>({schemaVersion:'landerware.public-scheduled-checkout.v1',
   generatedAt:new Date(generation).toISOString(),validUntil:new Date(now+600000).toISOString(),
   coverage:'complete',classes:rows});
  const initial={name:canonical.course.courseName,location:canonical.course.location,date,startTime:'10:00',
   bookingUrl:null,registrationMode:'scheduled_only',scheduleRole:'anchor',demandState:'occupied'};
  let reads=0;
  const request=async()=>({ok:true,json:async()=>++reads===1?manifest([initial],now-2000):manifest([],now-1000)});
  const pending={...resolver,fetchCurrentPublication:async url=>{
   if(!url.endsWith('/bls.json'))throw Error('not in this fixture');
   await gate;return packet([course('10:00')]);
  }};
  const flush=()=>new Promise(resolve=>setImmediate(resolve));
  await rows.mount(doc,{validCalendarDate:()=>false},request,pending);
  assert.equal(host.children.length,1);
  radio.handlers.change();
  tick();await flush();
  assert.equal(host.children.length,0);
  release();await flush();
  assert.equal(host.children.length,1);
  assert.equal(host.children[0].dataset.kind,'offer');
 } finally {Date.now=originalNow}
});

test('visibility return refreshes seat counts, rejects an older packet and expires after a failed read',async()=>{
 const originalNow=Date.now; let clock=now; Date.now=()=>clock;
 try {
  const element=()=>({dataset:{},children:[],handlers:{},value:'',
   append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},
   querySelector(){return this.children.find(n=>n.tag==='h2')||element()},
   addEventListener(k,f){this.handlers[k]=f},setAttribute(){}});
  const host=element(),status=element();status.firstElementChild=element();
  const ids=Object.fromEntries(['class-filter-count','class-filter-empty','class-filter-reset',
   'class-index-more','class-index-previous','class-filter-course','class-filter-date','class-filter-location'].map(k=>[k,element()]));
  ids['class-index-feed-status']=status;
  const radio=Object.assign(element(),{checked:true,value:'anchors'});
  let tick; const handlers={};
  const doc={hidden:false,defaultView:{location:{href:'https://www.910cpr.com/classes/'},setInterval(f){tick=f}},
   querySelector:()=>host,getElementById:k=>ids[k],querySelectorAll:()=>[radio],
   createElement:tag=>Object.assign(element(),{tag}),addEventListener(k,f){handlers[k]=f}};
  const manifest=(seats,generation,expiry)=>({schemaVersion:'landerware.public-scheduled-checkout.v1',
   generatedAt:new Date(generation).toISOString(),validUntil:new Date(expiry).toISOString(),
   coverage:'complete',classes:[{name:'AHA BLS Provider',location,date,startTime:'10:00',
    bookingUrl:'https://www.910cpr.com/register/checkout/?session=123',registrationMode:'online_checkout',remainingSeats:seats,scheduleRole:'anchor',demandState:'occupied'}]});
  let reads=0;
  const responses=[manifest(3,now-2000,now+60000),manifest(1,now-1000,now+120000),
   manifest(3,now-2000,now+180000)];
  const request=async()=>{const p=responses[reads++];if(!p)throw Error('unavailable');return {ok:true,json:async()=>p}};
  const flush=()=>new Promise(resolve=>setImmediate(resolve));
  const seatText=()=>host.children[0].children[0].children[3].textContent;
  await rows.mount(doc,{validCalendarDate:()=>false},request,resolver);
  assert.match(seatText(),/3 seats available/);
  doc.hidden=true;handlers.visibilitychange();await flush();assert.equal(reads,1);
  doc.hidden=false;handlers.visibilitychange();await flush();assert.equal(reads,2);
  assert.match(seatText(),/1 seat available/);
  tick();await flush();assert.equal(reads,3);assert.match(seatText(),/1 seat available/);
  clock=now+90000;tick();await flush();assert.equal(reads,4);
  assert.match(seatText(),/1 seat available/);
  assert.equal(status.hidden,false);
  clock=now+120000;tick();await flush();assert.equal(host.children.length,0);
 } finally {Date.now=originalNow}
});

test('expanded inventory expires even when its refresh is pending',async()=>{
 const originalNow=Date.now; let clock=now; Date.now=()=>clock;
 let release;
 try {
  const element=()=>({dataset:{},children:[],handlers:{},value:'',
   append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},
   querySelector(){return this.children.find(n=>n.tag==='h2')||element()},
   addEventListener(k,f){this.handlers[k]=f},setAttribute(){}});
  const host=element(),status=element();status.firstElementChild=element();
  const ids=Object.fromEntries(['class-filter-count','class-filter-empty','class-filter-reset',
   'class-index-more','class-index-previous','class-filter-course','class-filter-date','class-filter-location'].map(k=>[k,element()]));
  ids['class-index-feed-status']=status;
  const radio=Object.assign(element(),{checked:true,value:'all'});
  let tick, reads=0;
  const gate=new Promise(resolve=>{release=resolve});
  const doc={defaultView:{location:{href:'https://www.910cpr.com/classes/'},setInterval(f){tick=f}},
   querySelector:()=>host,getElementById:k=>ids[k],querySelectorAll:()=>[radio],
   createElement:tag=>Object.assign(element(),{tag}),addEventListener(){}};
  const request=async()=>({ok:true,json:async()=>({schemaVersion:'landerware.public-scheduled-checkout.v1',
   generatedAt:new Date(now-1000).toISOString(),validUntil:new Date(now+1200000).toISOString(),coverage:'complete',classes:[]})});
  const pending={...resolver,fetchCurrentPublication:async url=>{
   if(!url.endsWith('/bls.json'))throw Error('not in this fixture');
   if(++reads>1) await gate;
   return packet([course('10:00')]);
  }};
  const flush=()=>new Promise(resolve=>setImmediate(resolve));
  await rows.mount(doc,{validCalendarDate:()=>false},request,pending);
  radio.handlers.change();await flush();
  assert.equal(host.children.length,1);
  clock=now+60000;tick();await flush();
  assert.equal(reads,2);assert.equal(host.children.length,1);
  clock=Date.parse('2026-12-26T17:00:00Z');tick();await flush();
  assert.equal(host.children.length,0,'expired offer must disappear before the pending fetch resolves');
  release();await flush();
  assert.equal(host.children.length,0,'old response cannot restore expired offer');
 } finally {release?.();Date.now=originalNow}
});

test('anchor view excludes unknown and empty shells but preserves separately labeled verified event routes; only proven empty nonbookable shells yield',async()=>{
 const shell={...canonical,kind:'scheduled',scheduleRole:null,demandState:'empty',registrationMode:'scheduled_only',option:null};
 const unknown={...shell,demandState:'unknown'};
 const event={...shell,registrationMode:'event_registration',option:{href:'/poolbls#register'}};
 const offer=(await rows.loadOffers(feed(packet([course('10:00',{scheduleRole:'barnacle'})])),[],now,{bls:page})).offers[0];
 assert.ok(offer);
 assert.deepEqual(rows.modeRows([shell,unknown,event],[],'anchors'),[event]);
 assert.deepEqual(rows.modeRows([canonical],[offer],'anchors'),[canonical]);
 for(const mode of ['barnacles','all']){
  assert.deepEqual(rows.modeRows([shell],[offer],mode),[offer]);
  assert.deepEqual(rows.modeRows([unknown],[offer],mode),[unknown]);
  assert.deepEqual(rows.modeRows([canonical],[offer],mode),[canonical]);
  assert.deepEqual(rows.modeRows([event],[offer],mode),[event]);
  assert.deepEqual(rows.modeRows([shell,unknown],[offer],mode),[shell,unknown]);
 }
 assert.deepEqual(rows.modeRows([shell],[{...offer,kind:'offer'}],'barnacles'),[shell]);
});

test('attested advanced choice alternatives are request-only, generation-bound and never checkout or anchors',async()=>{
 const advanced=[['ACLS','241108','ACLS Initial'],['ACLS','209818','ACLS Renewal'],['PALS','209805','PALS Provider'],['PALS','251496','PALS Renewal']];
 const generation='fixture-generation',block='fixture-shared-choice',startTime='14:00';
 const choices=advanced.map(([courseFamily,courseId,courseName])=>course(startTime,{courseFamily,courseId,courseName,
  instructor:'Qualified instructor',durationMinutes:240,offerType:'request_only_choice',authority:'verified-advanced-choice.v1',
  choiceState:'verified_uncommitted',scheduleRole:'open_day',publicSelectable:true,choiceBlockId:block,
  choiceAlternativeId:'alternative-'+courseId,choiceGenerationId:generation,countAvailable:true,
  activeRegistrationCount:0,pendingPaymentRegistrationCount:0,hasStaleCommitment:false,
  validUntil:'2026-12-26T17:00:00Z'}));
 const pub=(path,items)=>packet(items,{publicPage:'docs'+path,choiceGenerationId:generation,
   liveAvailabilityGuard:{enabled:true,renderedDates:[date],sourceBlocksUsed:['block-a'],choiceBlocksUsed:[block]}});
 const sources={'/acls.html':pub('/acls.html',choices.slice(0,2)),'/pals.html':pub('/pals.html',choices.slice(2))};
 const mocked={...resolver,fetchCurrentPublication:async u=>sources[u.includes('/acls.json')?'/acls.html':'/pals.html']};
 const result=await rows.loadOffers(mocked,[],now,{acls:'/acls.html',pals:'/pals.html'});
 assert.equal(result.offers.length,4);
 assert.ok(result.offers.every(r=>r.requestOnlyChoice&&r.requestOnly&&!r.canCheck&&r.kind==='offer'));
 assert.equal(rows.modeRows([],result.offers,'anchors',generation).length,0);
 assert.equal(rows.modeRows([],result.offers,'barnacles',generation).length,0);
 assert.equal(rows.modeRows([],result.offers,'all',generation).length,4);
 assert.equal(rows.modeRows([],result.offers,'all','newer-generation').length,0);
 assert.equal(rows.modeRows([],result.offers,'all').length,0);
 const shell={kind:'scheduled',scheduleRole:null,demandState:'empty',registrationMode:'scheduled_only',option:null,
  choiceBlockId:block,choiceAlternativeId:choices[2].choiceAlternativeId,
  course:{courseName:'PALS Initial (alias)',location},context:{date,startTime}};
 assert.deepEqual(rows.modeRows([shell],result.offers,'all',generation),result.offers);
 for(const demandState of ['occupied','unknown']){
  const committed={...shell,demandState,scheduleRole:demandState==='occupied'?'anchor':null};
  assert.deepEqual(rows.modeRows([committed],result.offers,'all',generation),[committed]);
 }
 const c=choices[0],proof=resolver.scheduleViewProof(sources['/acls.html'],'/acls.html');
 const context={date,startTime,pagePath:'/acls.html',scheduleView:proof,instant:now};
 assert.equal(resolver.registrationAction(c,context,{}).mode,'schedule-email-request');
 assert.equal(await resolver.liveCheckoutOption(c,context,()=>{throw Error('checkout must not be probed')}),null);
 // The actual family-page renderer calls applyCustomerCheckout after appending
 // the request link. A checkout-only postprocessor must not erase that CTA.
 const action=resolver.registrationAction(c,context,{});
 const link={href:action.href,hidden:false,isConnected:true,removeAttribute(name){delete this[name];}};
 const notice={textContent:action.notice,isConnected:true};
 resolver.applyCustomerCheckout(link,notice,c,context,action);
 assert.equal(link.href,action.href);
 assert.equal(link.hidden,false);
 assert.equal(notice.textContent,action.notice);
 const malformed={...c,pendingPaymentRegistrationCount:1};
 const badLink={href:action.href,hidden:false,isConnected:true,removeAttribute(name){delete this[name];}};
 resolver.applyCustomerCheckout(badLink,{isConnected:true},malformed,context,action);
 assert.equal(badLink.href,undefined);
 assert.equal(badLink.hidden,true);

 for(const bad of [{durationMinutes:120},{durationMinutes:150},{durationMinutes:239},{durationMinutes:'240'},{durationMinutes:Infinity},
  {countAvailable:false},{pendingPaymentRegistrationCount:1},{activeRegistrationCount:1},
  {hasStaleCommitment:true},{choiceGenerationId:'wrong'},{choiceBlockId:'wrong'},{choiceAlternativeId:''},
  {courseId:'509474'},{isPrivate:true},{validUntil:'2026-12-26T16:49:00Z'},
  {bookingUrl:'https://www.910cpr.com/register/checkout/?session=123'}]){
  assert.equal(Boolean(resolver.scheduleViewEligible({...c,...bad},date,startTime,context)),false);
 }
});

test('display dedup retains protection for distinct choice blocks and conflicting demand',async()=>{
 const gen='fixture-generation';
 const shell={name:'Synthetic same display',location,date,startTime:'14:00',durationMinutes:120,
  remainingSeats:null,bookingUrl:null,registrationMode:'scheduled_only',demandState:'empty',
  choiceBlockId:'block-a',choiceAlternativeId:'a1'};
 const classes=[shell,{...shell,choiceBlockId:'block-b',choiceAlternativeId:'b1',demandState:'unknown'},
  {...shell,demandState:'unknown'}];
 const manifest=await rows.readManifest(async()=>({ok:true,json:async()=>({
  schemaVersion:'landerware.public-scheduled-checkout.v1',generatedAt:new Date(now-1000).toISOString(),
  validUntil:new Date(now+600000).toISOString(),coverage:'complete',choiceGenerationId:gen,choiceProtection:{generationId:gen,complete:true,blockIds:[]},classes})}),now);
 assert.equal(manifest.rows.length,1,'retain existing display dedup');
 assert.deepEqual(new Set(manifest.protectedChoiceBlocks),new Set(['block-a','block-b']));
 const option=block=>({requestOnlyChoice:true,choiceGenerationId:gen,kind:'offer',
  course:{courseName:'Synthetic other course '+block,location,choiceBlockId:block,choiceAlternativeId:'alt-'+block},
  context:{date,startTime:'14:00'}});
 const visible=rows.modeRows([...manifest.rows,canonical],[option('block-a'),option('block-b'),option('block-c')],
  'all',manifest.choiceGenerationId,manifest.protectedChoiceBlocks);
 assert.deepEqual(visible.filter(x=>x.requestOnlyChoice).map(x=>x.course.choiceBlockId),['block-c']);
 assert.ok(visible.includes(canonical),'unrelated seated anchor remains');
});

test('non-display protection requires complete matching generation and never creates a scheduled row',async()=>{
 const gen='fixture-generation';
 const protection={generationId:gen,complete:true,blockIds:['blocked']};
 const packet={schemaVersion:'landerware.public-scheduled-checkout.v1',
  generatedAt:new Date(now-1000).toISOString(),validUntil:new Date(now+600000).toISOString(),
  coverage:'complete',choiceGenerationId:gen,classes:[],choiceProtection:protection};
 const option=block=>({requestOnlyChoice:true,choiceGenerationId:gen,kind:'offer',
  course:{courseName:'Synthetic '+block,location,choiceBlockId:block,choiceAlternativeId:'alt-'+block},
  context:{date,startTime:'14:00'}});
 const choices=[option('blocked'),option('unrelated')];
 const read=async p=>rows.readManifest(async()=>({ok:true,json:async()=>p}),now);
 const visible=m=>rows.modeRows(m.rows,choices,'all',m.choiceGenerationId,m.protectedChoiceBlocks);
 const valid=await read(packet);
 assert.deepEqual(valid.rows,[]);
 assert.deepEqual(visible(valid),[choices[1]]);
 const negatives=[{...packet,choiceProtection:undefined},{...packet,coverage:'partial'},
  ...[{generationId:'older'},{complete:false},{blockIds:['blocked','blocked']},
      {blockIds:['invalid token']},{blockIds:null}].map(p=>({...packet,choiceProtection:{...protection,...p}}))];
 for(const p of negatives) {
  const manifest=await read(p);
  assert.equal(manifest.choiceGenerationId,null);
  assert.deepEqual(visible(manifest),[]);
 }
 assert.deepEqual(visible(await read({...packet,choiceProtection:{...protection,blockIds:[]}})),choices);
});

test('default mount preserves existing three native routes and both Pool routes without inventing anchors',async()=>{
 const originalNow=Date.now; Date.now=()=>now;
 try {
  const element=()=>({dataset:{},children:[],handlers:{},value:'',
   append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},
   querySelector(){return this.children.find(n=>n.tag==='h2')||element()},
   addEventListener(k,f){this.handlers[k]=f},setAttribute(){}});
  const host=element(),status=element();status.firstElementChild=element();
  const ids=Object.fromEntries(['class-filter-count','class-filter-empty','class-filter-reset',
   'class-index-more','class-index-previous','class-filter-course','class-filter-date','class-filter-location'].map(k=>[k,element()]));
  ids['class-index-feed-status']=status;
  const radio=Object.assign(element(),{checked:true,value:'anchors'});
  const doc={defaultView:{location:{href:'https://www.910cpr.com/classes/'},setInterval(){}},
   querySelector:()=>host,getElementById:k=>ids[k],querySelectorAll:()=>[radio],
   createElement:tag=>Object.assign(element(),{tag}),addEventListener(){}};
  const basic={location:'910CPR Office - Shipyard Blvd',date:'2027-01-14',startTime:'14:00',durationMinutes:240};
  const shells=Array.from({length:12},(_,i)=>({...basic,name:'Synthetic course '+i,registrationMode:'scheduled_only',bookingUrl:null}));
  const routes=Array.from({length:3},(_,i)=>({...basic,name:'Existing registration '+i,registrationMode:'online_checkout',
   bookingUrl:'https://www.910cpr.com/register/checkout/?session='+String(101+i),remainingSeats:3}));
  const pool={date:'2027-02-15',startTime:'11:00',durationMinutes:180,location:'Earl Jackson Pool',remainingSeats:null};
  const events=[{...pool,name:'Community event',registrationMode:'free_registration',bookingUrl:'https://www.910cpr.com/pool#register'},
   {...pool,name:'Community BLS',registrationMode:'event_registration',bookingUrl:'https://www.910cpr.com/poolbls#register'}];
  const packet={schemaVersion:'landerware.public-scheduled-checkout.v1',generatedAt:new Date(now-1000).toISOString(),
   validUntil:new Date(now+600000).toISOString(),coverage:'complete',classes:[...shells,...routes,...events]};
  const request=async()=>({ok:true,json:async()=>packet});
  const parsed=await rows.readManifest(request,now);
  assert.equal(parsed.rows.filter(r=>r.scheduleRole==='anchor').length,0);
  assert.equal(rows.modeRows(parsed.rows,[],'anchors').length,5);
  await rows.mount(doc,{validCalendarDate:()=>false},request,undefined);
  assert.equal(host.children.length,5);
  assert.deepEqual(host.children.map(c=>c.dataset.kind).sort(),['event','event','registration','registration','registration']);
  assert.deepEqual(host.children.map(c=>c.children[1].children[0].href).sort(),
   ['/pool#register','/poolbls#register','/register/checkout/?session=101','/register/checkout/?session=102','/register/checkout/?session=103']);
  assert.ok(host.children.every(c=>!c.children[0].children[0].textContent.includes('Anchor')));
  packet.classes.push({...basic,name:'Confirmed course',bookingUrl:null,registrationMode:'scheduled_only',scheduleRole:'anchor',demandState:'occupied'});
  await rows.mount(doc,{validCalendarDate:()=>false},request,undefined);
  assert.equal(host.children.length,6);
  assert.equal(host.children.filter(c=>c.dataset.kind==='anchor').length,1);
 } finally {Date.now=originalNow}
});
