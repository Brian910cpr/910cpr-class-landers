// Candidate policy examples only. Minutes on a synthetic single day; no runtime publication.
import {test} from 'node:test';
import assert from 'node:assert/strict';

function dayChoices({course, windows, generated, sessions, holds, now}) {
  if (course === 'acls' || course === 'pals') return {mode:'amy-policy', offers:[]};
  const overlaps=(a,b)=>a.start<b.end&&b.start<a.end;
  const incompatible=(a,b)=>overlaps(a,b)&&(a.instructor===b.instructor||a.room===b.room);
  const eligible=o=>o.end>o.start&&o.verified===true&&o.public===true&&o.course===course&&o.seats>0&&o.start>now;
  const protectedHolds=holds.filter(h=>h.status==='paid-review'||h.status==='active'&&h.expires>now);
  const existing=sessions.filter(s=>s.active&&s.public&&s.course===course);
  if(existing.length){
    return {mode:'existing',offers:existing.filter(eligible).sort((a,b)=>a.start-b.start).slice(0,1)};
  }
  const blockers=[...sessions.filter(s=>s.active),...protectedHolds];
  const fits=o=>windows.some(w=>w.instructor===o.instructor&&w.room===o.room&&w.start<=o.start&&w.end>=o.end);
  const available=generated.filter(o=>eligible(o)&&Number.isInteger(o.localMinute)&&o.localMinute%30===0&&fits(o)&&
    !blockers.some(b=>incompatible(o,b)||protectedHolds.includes(b)&&b.course===course)).sort((a,b)=>a.start-b.start);
  const anchors=sessions.filter(s=>s.active&&s.public&&s.anchor&&s.course!==course)
    .filter(s=>windows.some(w=>s.instructor===w.instructor||s.room===w.room)).sort((a,b)=>a.start-b.start);
  if(!anchors.length)return {mode:'open',offers:available};
  const before=available.filter(o=>o.end<=anchors[0].start).at(-1);
  const after=available.find(o=>o.start>=anchors.at(-1).end);
  return {mode:'beside-anchor',offers:[before,after].filter(Boolean)};
}
const base={id:'offer-0900',course:'bls',instructor:'brian',room:'room-b',start:540,end:660,localMinute:540,public:true,verified:true,seats:4};
const windows=[{instructor:'brian',room:'room-b',start:480,end:1080}];
const offers=[540,570,600,615,690,780,810].map(start=>({...base,id:String(start),start,end:start+120,localMinute:start}));
const calc=x=>dayChoices({course:'bls',windows,generated:offers,sessions:[],holds:[],now:0,...x});
const starts=x=>calc(x).offers.map(o=>o.start).join(',');
const cases=[
 ['open dates use all eligible half-hour starts','540,570,600,690,780,810',()=>starts()],
 ['existing public course uses only booked exact start','555',()=>starts({sessions:[{...base,start:555,active:true}]})],
 ['a full existing course does not manufacture an alternative','',()=>starts({sessions:[{...base,active:true,seats:0}]})],
 ['different-course anchor yields at most one verified start each side','600,780',()=>starts({sessions:[{...base,course:'heartsaver',active:true,anchor:true,start:720,end:780}]})],
 ['a private session blocks matching resources, not the entire day','540,570,600,780,810',()=>starts({sessions:[{...base,active:true,public:false,start:720,end:780}]})],
 ['an unresolved paid hold still protects its slot','',()=>starts({holds:[{...base,status:'paid-review',expires:-1}]})],
 ['an expired unpaid hold can reopen only eligible remaining choices','540,570,600,690,780,810',()=>starts({holds:[{...base,status:'active',expires:-1}]})],
 ['a session without verified checkout has no sellable offer','',()=>starts({sessions:[{...base,active:true,verified:false}]})],
 ['ACLS/PALS do not use ordinary day grid','amy-policy,amy-policy',()=>[calc({course:'acls'}).mode,calc({course:'pals'}).mode].join(',')],
];

for(const [label,wanted,run] of cases)test(label,()=>assert.equal(run(),wanted));
