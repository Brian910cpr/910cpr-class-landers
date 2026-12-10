import assert from "node:assert/strict";
import test from "node:test";
import selector from "../docs/assets/resolved-selector-availability.js";
const until = () => new Promise(resolve => setImmediate(resolve));

test("only selected scope queries availability, throttles a duplicate, and reads yes/no", async () => {
  let changed=0, called=0, now=Date.parse("2026-12-10T23:15:00Z");
  const lookup=selector.createJan2RenewalLookup({changed:()=>{changed++;},clock:()=>now,
    request:async (url,o)=>{called++; assert.match(url,/renewal-2027-01-02$/);
      assert.equal(o.credentials,"omit"); assert.equal(o.cache,"no-store");
      return Response.json({available:called===1});}});
  lookup.refresh(false); assert.equal(called,0);
  lookup.refresh(true); lookup.refresh(true); assert.equal(called,1);
  await until();
  assert.deepEqual(lookup.state(),{pending:false,proof:{checkedAt:now,available:true}});
  assert.equal(changed,1);
  now += 29_999; lookup.refresh(true); assert.equal(called,1);
  now += 1; lookup.refresh(true); assert.equal(called,2);
  await until();
  assert.deepEqual(lookup.state(),{pending:false,proof:{checkedAt:now,available:false}});
});

test("late replies after selecting another date or course cannot render", async () => {
  let pending, signal, updates=0;
  const lookup=selector.createJan2RenewalLookup({changed:()=>{updates++;},
    clock:()=>Date.parse("2026-12-10T23:15:00Z"),
    request:(_, opts)=>new Promise(resolve=>{pending=resolve;signal=opts.signal;})});
  lookup.refresh(true);
  assert.equal(lookup.state().pending,true);
  lookup.refresh(false); assert.equal(signal.aborted,true);
  pending(Response.json({available:true}));
  await until();
  assert.deepEqual(lookup.state(),{pending:false,proof:null});
  assert.equal(updates,0);
});

test("failed and malformed responses never make a requestable seat", async () => {
  for(const reply of [new Response(null,{status:503}),Response.json({available:"yes"})]) {
    const lookup=selector.createJan2RenewalLookup({changed:()=>{}, request:async()=>reply,
      clock:()=>Date.parse("2026-12-10T23:15:00Z")});
    lookup.refresh(true);
    await until();
    assert.deepEqual(lookup.state(),{pending:false,proof:null});
  }
});
