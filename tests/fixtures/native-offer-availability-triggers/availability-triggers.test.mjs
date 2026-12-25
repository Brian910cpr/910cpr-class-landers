import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';
const dir = new URL('./supabase/migrations/', import.meta.url);
const migration = readFileSync(new URL(readdirSync(dir).find(x => x.endsWith('.sql')), dir),'utf8');
const a='00000000-0000-0000-0000-000000000001', b='00000000-0000-0000-0000-000000000002';
test('scope, lifecycle, replay, rollback, and no public queue access in PostgreSQL', async () => {
  const db=await PGlite.create();
  try {
    await db.exec(`create role anon; create role authenticated; create role service_role;
      create table class_sessions(id uuid primary key,start_at timestamptz,end_at timestamptz,
        lead_instructor_id uuid,resource_id uuid,location_id uuid,visibility text,status text,
        registration_status text,max_students int,price int,consumption_start_at timestamptz,consumption_end_at timestamptz);
      create table native_checkout_generated_sessions(class_session_id uuid primary key, state text);
      create table landerware_public_orders(id int primary key,class_session_id uuid,status text,
        hold_expires_at timestamptz,paid_at timestamptz,checkout_url text);
      grant select on native_checkout_generated_sessions to service_role;
      grant select,insert,update on landerware_public_orders, native_checkout_generated_sessions to service_role;`);
    await db.exec(migration);
    await db.exec('grant select,update on class_sessions to service_role; set role service_role');
    const get=async(id=a)=>(await db.query('select generation,dirty from lw_offer_events.availability_dirty where class_session_id=$1',[id])).rows[0];
    const expect=async(generation,dirty=true,id=a)=>assert.deepEqual(await get(id),{generation,dirty});
    await db.query("insert into landerware_public_orders values (1,$1,'held',now()+interval '15 minutes',null,null)",[b]);
    assert.equal(await get(b),undefined,'unrelated checkout must not enqueue');
    await db.query("insert into native_checkout_generated_sessions values ($1,'holding')",[a]);
    await expect(1);
    await db.query("insert into landerware_public_orders values (2,$1,'held',now()+interval '15 minutes',null,null)",[a]);
    await expect(2);
    await db.exec("update landerware_public_orders set status='checkout_open',checkout_url='test' where id=2");
    await expect(2);
    await db.exec("update landerware_public_orders set checkout_url='new test url',status='checkout_open' where id=2");
    await expect(2);
    await db.exec("begin; update landerware_public_orders set status='paid',paid_at=now() where id=2; rollback");
    await expect(2);
    await db.exec("update landerware_public_orders set status='paid',paid_at=now() where id=2");
    await expect(3);
    await db.exec("update landerware_public_orders set status='paid' where id=2;");
    await expect(3);
    const ack=async(n)=>db.query('update lw_offer_events.availability_dirty set dirty=false where class_session_id=$1 and generation=$2 and dirty',[a,n]);
    assert.equal((await ack(2)).affectedRows,0,'stale publisher cannot clear a new change');
    assert.equal((await ack(3)).affectedRows,1);
    await expect(3,false);
    await db.query("insert into landerware_public_orders values (3,$1,'held',now()+interval '15 minutes',null,null)",[a]);
    await expect(4);
    await db.exec("update landerware_public_orders set status='expired' where id=3");
    await expect(5);
    await db.query("update native_checkout_generated_sessions set state='released' where class_session_id=$1",[a]);
    await expect(6);
    await db.query("update native_checkout_generated_sessions set state='released' where class_session_id=$1",[a]);
    await expect(6);
    await db.exec('reset role');
    await db.query("insert into lw_offer_events.existing_anchor_scope values ($1)",[b]);
    await db.query("insert into class_sessions(id,status) values ($1,'scheduled')",[b]);
    await db.exec('set role service_role');
    await db.query("update landerware_public_orders set status='paid',paid_at=now() where id=1");
    await expect(1,true,b);
    await db.query("update class_sessions set status='cancelled' where id=$1",[b]);
    await expect(2,true,b);
    await db.query("update class_sessions set status='cancelled' where id=$1",[b]);
    await expect(2,true,b);
    await db.exec('reset role; set role anon');
    await assert.rejects(db.exec('select * from lw_offer_events.availability_dirty'), /permission denied/);
    await db.exec('reset role; set role authenticated');
    await assert.rejects(db.exec('select * from lw_offer_events.availability_dirty'), /permission denied/);
  } finally { await db.close(); }
});
