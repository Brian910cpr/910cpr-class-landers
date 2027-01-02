import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {PGlite} from '@electric-sql/pglite';
const migration=readFileSync(new URL('./paid-review-retry.sql',import.meta.url),'utf8');

test('only transient paid review rows are leased for exactly three bounded attempts',async()=>{
  const db=await PGlite.create();
  try {
    await db.exec(`
      create role anon; create role authenticated; create role service_role;
      create schema lw_offer_events;
      grant usage on schema lw_offer_events to anon,service_role;
      create table lw_offer_events.paid_offer_reconciliation (
        order_id uuid primary key, checkout_id text, result text, reason text
      );
      grant select,update on lw_offer_events.paid_offer_reconciliation to service_role;
    `);
    await db.exec(migration);
    const id=i=>'00000000-0000-0000-0000-00000000000'+i;
    const insert=(i,result,reason)=>db.query(`
      insert into lw_offer_events.paid_offer_reconciliation
        (order_id,checkout_id,result,reason,retry_after) values ($1,$2,$3,$4,now()-interval '1 second')
    `,[id(i),'cs_test_'+i,result,reason]);
    const busy='canonical_promotion_concurrent_schedule_write';
    await insert(1,'payment_review',busy);
    await insert(2,'payment_review','canonical_promotion_grant_not_current');
    await insert(3,'paid',busy);
    await insert(4,'payment_review','hold_already_released');
    const claim=async limit=>(await db.query('select * from lw_offer_events.claim_busy_paid_seating_retries($1)',[limit])).rows;
    await db.exec('set role anon');
    await assert.rejects(claim(1),/permission denied/);
    await db.exec('set role service_role');
    await assert.rejects(claim(11),/invalid_paid_retry_limit/);
    for(let attempt=1;attempt<=3;attempt++){
      assert.deepEqual(await claim(10),[{order_id:id(1),checkout_id:'cs_test_1',attempt}]);
      assert.deepEqual(await claim(10),[],'a committed claim backs off before the next attempt');
      await db.query(`update lw_offer_events.paid_offer_reconciliation set retry_after=now()-interval '1 second' where order_id=$1`,[id(1)]);
    }
    assert.deepEqual(await claim(10),[],'exhausted rows remain for manual review');
    const row=(await db.query('select result,reason,retry_attempts from lw_offer_events.paid_offer_reconciliation where order_id=$1',[id(1)])).rows[0];
    assert.deepEqual(row,{result:'payment_review',reason:busy,retry_attempts:3});
  } finally {await db.close();}
});

import {retryBusyPaidSeating} from './retry-busy-paid-seating.mjs';
test('retry re-reads Stripe and never applies another order or unconfirmed payment',async()=>{
  const expected='00000000-0000-0000-0000-000000000001';
  const other='00000000-0000-0000-0000-000000000002';
  const rows=[{order_id:expected,checkout_id:'cs_test_match'},
    {order_id:expected,checkout_id:'cs_test_changed'},
    {order_id:expected,checkout_id:'cs_test_processing'},
    {order_id:expected,checkout_id:'cs_test_down'}];
  const calls=[];
  const payment={
    stripe:{retrieve:async id=>{
      calls.push(id);
      if(id.endsWith('down')) throw Error('provider unavailable');
      const order=id.endsWith('changed')?other:expected;
      return {id,mode:'payment', status:'complete',
        payment_status:id.endsWith('processing')?'unpaid':'paid',
        payment_intent:'pi_correct',client_reference_id:order,amount_total:9500,currency:'usd',
        metadata:{landerware_offer_order_id:order,landerware_order_id:order}};
    }},
    loadHeldOrder:async id=>({...{id,state:'held',currency:'usd',final_cents:9500},
      checkout_id:calls.at(-1)}),
    applyPaid:async o=>{
      assert.equal(o.orderId,expected);
      assert.equal(o.checkoutId,'cs_test_match');
      calls.push('apply-current-paid');
      return {status:'paid',classSessionId:'00000000-0000-0000-0000-000000000003'};
    }
  };
  assert.deepEqual(await retryBusyPaidSeating({claimOne:async()=>rows.shift(),payment}),
    {claimed:4,confirmed:1,pendingReview:3});
  assert.deepEqual(calls,['cs_test_match','apply-current-paid','cs_test_changed',
    'cs_test_processing','cs_test_down']);
});
