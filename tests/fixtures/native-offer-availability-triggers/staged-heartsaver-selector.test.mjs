import test from 'node:test';
import assert from 'node:assert/strict';
import {createStagedHeartsaverSelectorAction} from './staged-heartsaver-selector.mjs';
const origin='https://heartsaver-pilot.test';
const offerId='lw-offer-v2-'+'a'.repeat(64);
const registrationUrl=origin+'/register/?session='+offerId;
const fallback={mode:'schedule-email-request',href:'mailto:test@example.test',label:'Request This Session'};
const now=Date.parse('2030-01-10T12:00:00Z');
const selected={kind:'dynamic_offer',offerId,courseId:'209809',startsAt:'2030-01-10T08:30:00-05:00',endsAt:'2030-01-10T10:30:00-05:00',location:'Shipyard Room B'};
const offer={...selected,registrationUrl,amountCents:9500,seatCount:2};
const quote={...offer,startsAt:'2030-01-10T13:30:00Z',endsAt:'2030-01-10T15:30:00Z',currency:'usd'};
const snapshot={revision:0,observedAt:'2030-01-10T11:58:00Z',validUntil:'2030-01-10T12:10:00Z',offers:[offer]};
const calls=[];
function route({feed=snapshot,reply=quote,clock=()=>now}={}){
 return createStagedHeartsaverSelectorAction({origin,clock,request:async(url,opts)=>{
  calls.push(url.pathname);assert.equal(url.origin,origin);assert.equal(opts.method,'GET');assert.equal(opts.redirect,'error');
  if(url.pathname==='/offers.json')return Response.json(feed);
  assert.equal(url.searchParams.get('offer'),offerId);
  return reply?Response.json(reply):Response.json({error:'offer_unavailable'},{status:409});
 }});
}
test('only exact fresh Heartsaver feed and checkout quote produce the same staged link',async()=>{
 calls.length=0;
 assert.deepEqual(await route()(selected,fallback),{mode:'native',href:registrationUrl,label:'Register',notice:''});
 assert.deepEqual(calls,['/offers.json','/api/offer-checkout/']);
 assert.throws(()=>createStagedHeartsaverSelectorAction({origin:'https://www.910cpr.com'}),/isolated_selector_required/);
});
test('other selections, skills and genuine preexisting registration stay untouched',async()=>{
 calls.length=0;
 const f=route();
 await Promise.all([{...selected,kind:'seated_class'},{...selected,courseId:'209806'},{...selected,offerId:'14801194'}]
  .map(async s=>assert.equal(await f(s,fallback),fallback)));
 for(const mode of ['native','skills-reservation']){
  const existing={mode,href:'already-selected'};
  assert.equal(await f(selected,existing),existing);
 }
 assert.deepEqual(calls,[]);
});
test('expiry, stale price, wrong course or room, missing link and withdrawn quote preserve the original request',async()=>{
 let t=0;
 for(const opts of [
  {feed:{...snapshot,offers:[offer,offer]}},{feed:{...snapshot,validUntil:'2030-01-10T12:00:00Z'}},
  {feed:{...snapshot,offers:[{...offer,courseId:'209806'}]}},
  {feed:{...snapshot,offers:[{...offer,registrationUrl:'https://elsewhere.test/register/'}]}},
  {reply:{...quote,amountCents:9600}},{reply:{...quote,location:'Some other room'}},
  {reply:{...quote,endsAt:'2030-01-10T15:45:00Z'}},{reply:{...quote,seatCount:0}},
  {reply:null},{clock:()=>++t===1?now:now+11*60000}
 ])assert.equal(await route(opts)(selected,fallback),fallback);
});
