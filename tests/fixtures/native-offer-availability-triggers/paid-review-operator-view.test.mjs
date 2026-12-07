import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {PGlite} from '@electric-sql/pglite';

const read = name => readFileSync(new URL(name, import.meta.url), 'utf8');
const id = n => '00000000-0000-0000-0000-' + String(n).padStart(12, '0');
const busy = 'canonical_promotion_concurrent_schedule_write';

test('paid exceptions appear once after retry exhaustion and disappear after settlement', async () => {
  const db = new PGlite();
  try {
    await db.exec(`
      create role anon;
      create role authenticated;
      create role service_role;
      create schema lw_offer_events;
      grant usage on schema lw_offer_events to anon, authenticated, service_role;
      create table public.class_sessions (id uuid primary key);
      create table lw_offer_events.offer_hold (id uuid primary key, state text not null);
    `);
    await db.exec(read('./calendar-paid-seating.sql'));
    await db.exec(read('./paid-review-retry.sql'));
    await db.exec(read('./paid-review-operator-view.sql'));
    const tasks = () => db.query('select * from lw_offer_events.paid_review_operator_queue order by order_id');
    const claim = () => db.query('select order_id, attempt from lw_offer_events.claim_busy_paid_seating_retries(1)');
    const makeDue = () => db.query("update lw_offer_events.paid_offer_reconciliation set retry_after=clock_timestamp() - interval '1 minute' where order_id=$1", [id(1)]);
    for (const [n,result,reason] of [[1,'payment_review',busy],[2,'payment_review','hold_already_released'],[3,'paid',null],[4,'seating',null],[5,'payment_review','stock_unavailable_after_release']]) {
      await db.query("insert into lw_offer_events.offer_hold(id,state) values($1,'open')", [id(n)]);
      await db.query(`insert into lw_offer_events.paid_offer_reconciliation
        (order_id,checkout_id,payment_intent_id,result,reason)
        values($1,$2,$3,$4,$5)`,[id(n),'cs_test_case_'+n,'pi_fixture_'+n,result,reason]);
    }
    await db.exec('set role service_role');
    const permanent = {order_id:id(2),task_reason:'manual_review_required',retry_attempts:0};
    const lostStock = {order_id:id(5),task_reason:'manual_review_required',retry_attempts:0};
    await db.query("update lw_offer_events.paid_offer_reconciliation set retry_after=clock_timestamp() - interval '1 minute' where order_id=$1", [id(5)]);
    assert.deepEqual((await claim()).rows,[], 'A paid order without stock never enters automated reseating');
    assert.deepEqual((await tasks()).rows,[permanent,lostStock]);
    for (let attempt=1; attempt<=3; attempt++) {
      await makeDue();
      assert.deepEqual((await claim()).rows,[{order_id:id(1),attempt}]);
      assert.deepEqual((await tasks()).rows,[permanent,lostStock], 'A claimed retry is still in flight during its backoff');
    }
    await makeDue();
    assert.deepEqual((await claim()).rows,[], 'Do not retry a fourth time');
    const expected=[{order_id:id(1),task_reason:'retry_exhausted',retry_attempts:3},permanent,lostStock];
    assert.deepEqual((await tasks()).rows,expected);
    assert.deepEqual((await tasks()).rows,expected, 'Readback is stable and contains no Stripe identifiers');
    await db.query("update lw_offer_events.paid_offer_reconciliation set result='paid',reason=null where order_id=$1", [id(1)]);
    assert.deepEqual((await tasks()).rows,[permanent,lostStock]);
    for (const role of ['anon','authenticated']) {
      await db.exec('reset role; set role '+role);
      await assert.rejects(tasks(), /permission denied/);
    }
  } finally {
    await db.close();
  }
});
