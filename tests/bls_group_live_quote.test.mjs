import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import vm from 'node:vm';
import filters from '../docs/assets/calendar-time-filters.js';
import pickerCore from '../docs/assets/group-calendar-picker.js';

const html = readFileSync(new URL('../docs/bls-group/index.html', import.meta.url), 'utf8');
const js = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].at(-1)[1];
const clock=Date.parse('2026-11-30T14:01:00Z');
function calculator({payload=null,embedded=false,withPicker=false}={}) {
  let now=clock, printed=0, downloaded=null, fetched=0;
  const nodes = Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(([,id]) => [id,{
    textContent:'', value:'', hidden:id==='group-calendar'||id==='group-checkout-summary', listeners:{},
    addEventListener(event, callback){this.listeners[event]=callback;this.update=callback;},
    setAttribute(key,value){this[key]=value;},focus(){this.focused=true;},
    replaceChildren(option){this.options=[option];this.value='';},add(option){this.options.push(option);}
  }]));
  Object.assign(nodes.headcount,{max:'10000',valueAsNumber:12});
  const selected={value:'book'},location={hash:'',href:''},topLocation={href:''};
  nodes.format.querySelector=()=>selected;
  nodes['training-location'].value='facility';
  const document={
    getElementById:id=>nodes[id],documentElement:{classList:{contains:()=>embedded}},querySelectorAll:()=>[],body:{append(){}},createElement:()=>({click(){},remove(){}})
  };
  let rendered,pickerActions,filterControl,onFilter;
  const calendarModules=withPicker?{
    CalendarTimeFilters:{...filters,mount(_element,opts){onFilter=opts.onChange;return filterControl={constraints:null};}},
    GroupCalendarPicker:{...pickerCore,mount(_element,options){pickerActions=options;return {render(x){rendered=x;}};}}
  }:{};
  vm.runInNewContext(js,{...calendarModules,document,Intl,Number,Object,location,URLSearchParams,
    Date:class extends Date{static now(){return now;}},
    window:{top:{location:topLocation},addEventListener(){},setTimeout(){},print(){printed++;}},
    URL:{createObjectURL(blob){downloaded=blob;return 'blob:test';},revokeObjectURL(){}},Blob,
    AbortSignal:{timeout(){}},Option:class{constructor(label,value){Object.assign(this,{label,value});}},
    fetch:async (url,options)=>{
      fetched++;assert.equal(url,'/data/bls-group-windows.json'); assert.equal(options.credentials,'omit');
      return {ok:!!payload,headers:{get:()=> 'application/json'},json:async()=>payload};
    }
  });
  return {nodes,selected,location,topLocation,rendered:()=>rendered,pickerActions,filter:rules=>{filterControl.constraints=rules;onFilter();},printed:()=>printed,downloaded:()=>downloaded,fetched:()=>fetched,tick: n=>now+=n};
}

test('published calculator itemizes approved rates and responds to format and count',()=>{
  const {nodes,selected}=calculator();
  assert.equal(nodes.total.textContent,'$832.40');
  assert.equal(nodes.instructor.textContent,'$350.00');
  assert.equal(nodes.supplies.textContent,'$240.00');
  assert.equal(nodes.material.textContent,'$242.40');
  selected.value='heartcode';
  nodes.format.update();
  assert.equal(nodes.instructor.textContent,'$250.00');
  assert.equal(nodes.total.textContent,'$946.00');
  assert.equal(nodes.material.textContent,'$456.00');
  nodes.headcount.valueAsNumber=8;
  nodes.headcount.update();
  assert.equal(nodes.total.textContent,'$714.00');
});

test('invalid headcounts never show a total and the page cannot book or charge',()=>{
  const {nodes}=calculator();
  for (const count of [0,-1,1.5,10001,NaN]) {
    nodes.headcount.valueAsNumber=count;
    nodes.headcount.update();
    assert.equal(nodes.estimate.hidden,true);
    assert.equal(nodes['estimate-message'].hidden,false);
  }
  assert.doesNotMatch(html,/<form\b|stripe\.com|XMLHttpRequest|sendBeacon|method:\s*['"]POST/i);
});

test('email draft, printing and PDF use the current itemized quote; nothing sends on its own',async()=>{
  const x=calculator();const {nodes,selected}=x;
  assert.equal(x.fetched(),0);
  assert.match(nodes['email-quote'].href,/^mailto:\?/);
  assert.match(decodeURIComponent(nodes['email-quote'].href),/Estimated total: \$832\.40/);
  selected.value='heartcode';nodes.format.update();
  assert.match(decodeURIComponent(nodes['email-quote'].href),/Estimated total: \$946\.00/);
  nodes['print-quote'].listeners.click();
  nodes['download-quote'].listeners.click();
  assert.equal(x.printed(),1);
  assert.equal(x.downloaded().type,'application/pdf');
  const pdf=await x.downloaded().text();
  assert.match(pdf,/^%PDF-1.4/);
  assert.match(pdf,/Estimated total: \$946\.00/);
  assert.match(pdf,/Call Brian: 910-395-5193/);
  assert.match(pdf,/Pay\. Scheduling TBD\./);
  assert.match(pdf,/910cpr\.com\/group-training\.html#group-bls/);
  assert.match(pdf,/Class length: 2 to 2\.5 hours/);
  assert.doesNotMatch(pdf,/(?:\\bfive|(?<![\\d.])\\b5)[ -]+hours?/i);
  const startxref=Number(pdf.match(/startxref\n(\d+)/)[1]);
  assert.equal(pdf.slice(startxref,startxref+4),'xref');
  assert.equal(x.location.href,'');
});
test('no feed leaves no start to pick and the alternate path carries quote details, not a date',async()=>{
  const x=calculator(),{nodes}=x;
  nodes['schedule-now'].listeners.click();
  await settle();
  assert.equal(nodes['group-calendar'].hidden,false);
  assert.equal(nodes['calendar-heading'].focused,true);
  assert.equal(nodes['verified-time-wrap'].hidden,true);
  assert.equal(nodes['group-checkout-summary'].hidden,true);
  assert.match(nodes['calendar-status'].textContent,/No times are available to book online/);
  assert.equal(nodes['training-date'],undefined);
  assert.equal(nodes['request-time'],undefined);
  nodes['request-without-time'].listeners.click({preventDefault(){}});
  const request=new URL(x.location.href,'https://www.910cpr.com');
  assert.equal(request.pathname,'/group-training.html');
  assert.equal(request.hash,'#request-form');
  assert.deepEqual(Object.fromEntries(request.searchParams),{program:'AHA BLS Group',headcount:'12',format:'book',setting:'facility'});
  const main=readFileSync(new URL('../docs/group-training.html',import.meta.url),'utf8');
  assert.match(main,/<textarea name="preferred_times" rows="3" maxlength="500"/);
  assert.doesNotMatch(main,/data-group-preferred-date/);
});
const snapshot={schemaVersion:'bls-group-windows.v1',publishedAt:'2026-11-30T14:00:00Z',
  validUntil:'2026-11-30T14:04:00Z',windows:[
    {start:'2026-12-10T15:00:00Z',end:'2026-12-10T20:00:00Z',format:'book',setting:'facility',maxPeople:12},
    {start:'2026-12-10T13:00:00Z',end:'2026-12-10T18:00:00Z',format:'heartcode',setting:'bus',maxPeople:8},
  ]};
const settle=()=>new Promise(resolve=>setImmediate(resolve));
test('only exact format, venue and capacity get fresh verified five-hour suggestions',async()=>{
  const x=calculator({payload:snapshot}),{nodes,selected}=x;
  nodes['schedule-now'].listeners.click();
  await settle();
  nodes['verified-date'].value='2026-12-10';nodes['verified-date'].update();
  assert.equal(nodes['verified-date-wrap'].hidden,false);
  assert.equal(nodes['verified-date'].options[1].value,'2026-12-10');
  assert.equal(nodes['verified-time-wrap'].hidden,false);
  assert.equal(nodes['verified-time'].options[1].label,'10:00 AM ET');
  nodes.headcount.valueAsNumber=13;nodes.headcount.update();
  assert.equal(nodes['verified-time-wrap'].hidden,true);
  nodes.headcount.valueAsNumber=8;selected.value='heartcode';nodes.format.update();
  assert.equal(nodes['verified-time-wrap'].hidden,true);
  nodes['training-location'].value='bus';nodes['training-location'].update();
  nodes['verified-date'].value='2026-12-10';nodes['verified-date'].update();
  assert.equal(nodes['verified-time'].options[1].label,'8:00 AM ET');
  x.tick(180001);nodes['training-location'].update();
  assert.equal(nodes['verified-time-wrap'].hidden,true);
});
test('incorrect duration and generic availability schema never show bookable-looking windows',async()=>{
  for(const payload of [{...snapshot,schemaVersion:'group-request-windows.v1'},
    {...snapshot,windows:[{...snapshot.windows[0],end:'2026-12-10T19:00:00Z'}]}]){
    const {nodes}=calculator({payload});
    nodes['schedule-now'].listeners.click();
    await settle();assert.equal(nodes['verified-time-wrap'].hidden,true);
  }
});

test('the public page never presents the internal availability span as class duration',()=>{
  assert.doesNotMatch(html,/(?:\\bfive|(?<![\\d.])\\b5)[ -]+hours?\b/i);
  assert.match(html,/Allow 2 to 2½ hours for each group class/);
});

test('15 still gets standard pricing; 16 and 31 quote additional groups and offer instructor review',async()=>{
  const x=calculator(),{nodes,selected}=x;
  const update=n=>{nodes.headcount.valueAsNumber=n;nodes.headcount.update();};
  update(15);
  assert.equal(nodes.total.textContent,'$953.00');
  assert.equal(nodes['extra-instructors'].hidden,true);
  update(16);
  assert.equal(nodes.instructor.textContent,'$700.00');
  assert.equal(nodes.total.textContent,'$1,343.20');
  assert.equal(nodes['extra-instructors'].hidden,false);
  const together=new URL(nodes['extra-instructors'].href,'https://www.910cpr.com');
  assert.equal(together.searchParams.get('group_layout'),'instructor');
  assert.equal(together.searchParams.get('headcount'),'16');
  nodes['schedule-now'].listeners.click();
  assert.match(nodes['calendar-status'].textContent,/For split groups/);
  nodes['request-without-time'].listeners.click({preventDefault(){}});
  assert.equal(new URL(x.location.href,'https://www.910cpr.com').searchParams.get('group_layout'),'split');
  nodes['download-quote'].listeners.click();
  assert.match(await x.downloaded().text(),/Split-group estimated total: \$1,343.20/);
  selected.value='heartcode';
  update(24);
  assert.equal(nodes.instructor.textContent,'$500.00');
  update(25);
  assert.equal(nodes.instructor.textContent,'$750.00');
  assert.match(nodes['calendar-help'].textContent,/3 groups, with up to 12 per group/);
  update(31);
  assert.equal(nodes.instructor.textContent,'$750.00');
  assert.equal(nodes.total.textContent,'$2,548.00');
  update(15);
  assert.equal(nodes['extra-instructors'].hidden,true);
  assert.equal(nodes['schedule-now'].textContent,'Schedule Now');
});

test('split-group handoff from the embedded quote opens the main request page',()=>{
  const x=calculator({embedded:true});
  x.nodes.headcount.valueAsNumber=16;
  x.nodes.headcount.update();
  x.nodes['request-without-time'].listeners.click({preventDefault(){}});
  assert.match(x.topLocation.href,/group_layout=split/);
  assert.match(x.topLocation.href,/#request-form$/);
  assert.equal(x.location.href,'');
});

test('calendar picker uses the shared timing filter without expanding group availability',async()=>{
  const x=calculator({payload:snapshot,withPicker:true,embedded:true});
  x.nodes['schedule-now'].listeners.click();
  await settle();
  assert.deepEqual([...x.rendered().days.keys()],['2026-12-10']);
  x.pickerActions.onDate('2026-12-10');
  assert.equal(x.rendered().starts[0].time,'10:00');
  x.filter(filters.compile(['evening'],'','2026-11-30'));
  assert.equal(x.rendered().days.size,0);
  assert.equal(x.rendered().starts.length,0);
  assert.match(x.nodes['calendar-status'].textContent,/no times match/i);
  x.filter(filters.compile([],'Thursday morning','2026-11-30'));
  x.pickerActions.onDate('2026-12-10');
  assert.equal(x.rendered().starts[0].time,'10:00');
  x.pickerActions.onStart('10:00');
  assert.equal(x.nodes['group-checkout-summary'].hidden,false);
  assert.match(x.nodes['selected-group-start'].textContent,/Dec 10.*10:00 AM Eastern/);
  x.nodes['request-without-time'].listeners.click({preventDefault(){}});
  assert.doesNotMatch(x.topLocation.href,/preferred_date|preferred_time/);
  x.tick(180001);x.nodes['training-location'].update();
  assert.equal(x.rendered().starts.length,0);
});
test('calendar grid survives year changes and shows correct February lengths',()=>{
  assert.equal(pickerCore.monthOffset('2026-12-31',1),'2027-01-01');
  assert.equal(pickerCore.monthDates('2028-02-01').filter(Boolean).length,29);
  assert.equal(pickerCore.monthDates('2027-02-01').filter(Boolean).length,28);
});
test('missing live group feed does not accept a made-up date',async()=>{
  const x=calculator({withPicker:true});
  x.nodes['schedule-now'].listeners.click();
  await settle();
  x.pickerActions.onDate('2026-12-05');
  assert.equal(x.rendered().selectedDay,'');
  assert.equal(x.rendered().days.size,0);
  assert.equal(x.rendered().starts.length,0);
});

test('printed BLS quote identifies 910CPR and Brian before the estimate',()=>{
  assert.match(html,/quote-print-brand[\s\S]*<strong>910CPR<\/strong>[\s\S]*Call Brian · 910-395-5193<\/a>/);
  assert.match(html,/Pay\. Scheduling TBD\.[\s\S]*A date is reserved only once confirmed/);
});

test('bus scheduling caps at eight even if the feed supplies more seats; facility and requests are unaffected',async()=>{
  const payload={...snapshot, windows:[
    {...snapshot.windows[0],maxPeople:12},
    {...snapshot.windows[0],setting:'bus',maxPeople:12}
  ]};
  const x=calculator({payload}),{nodes}=x;
  nodes.headcount.valueAsNumber=8;nodes.headcount.update();
  nodes['schedule-now'].listeners.click();await settle();
  nodes['training-location'].value='bus';nodes['training-location'].update();
  nodes['verified-date'].value='2026-12-10';nodes['verified-date'].update();
  assert.equal(nodes['verified-date-wrap'].hidden,false);
  assert.equal(nodes['verified-time-wrap'].hidden,false);
  nodes.headcount.valueAsNumber=9;nodes.headcount.update();
  assert.equal(nodes['verified-date-wrap'].hidden,true);
  assert.equal(nodes['verified-time-wrap'].hidden,true);
  assert.equal(nodes['group-checkout-summary'].hidden,true);
  assert.match(nodes['request-without-time'].href,/headcount=9.*setting=bus/);
  nodes['training-location'].value='facility';nodes['training-location'].update();
  assert.equal(nodes['verified-date-wrap'].hidden,false);
});
