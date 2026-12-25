import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { PGlite } from '@electric-sql/pglite';
const dir = new URL('./supabase/migrations/', import.meta.url);
const migration = readFileSync(new URL(readdirSync(dir).find(x => x.endsWith('.sql')), dir),'utf8');
const a='00000000-0000-0000-0000-000000000001', b='00000000-0000-0000-0000-000000000002';

const publication=readFileSync(new URL('./publication.sql',import.meta.url),'utf8');
test('one fenced revision owns all three artifacts; changes invalidate the old bundle', async () => {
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
    await db.exec(publication);
    await db.exec('set role service_role');

    const read=async()=> (await db.query('select published_revision,web,calendar,csv from lw_offer_events.fresh_publication')).rows;
    const publish=async(rev,mark,observed=-1,valid=120)=> (await db.query(
      "select lw_offer_events.commit_publication($1,now()+make_interval(secs=>$2),now()+make_interval(secs=>$3),$4,$5,$6) ok",
      [rev,observed,valid,{mark},'calendar '+mark,'csv '+mark])).rows[0].ok;
    const dirty=async(id)=>db.query('select lw_offer_events.mark_dirty($1)',[id]);
    assert.deepEqual(await read(),[]);
    await dirty(a);
    assert.equal(await publish(1,'initial'),true);
    assert.deepEqual(await read(),[{published_revision:1,web:{mark:'initial'},calendar:'calendar initial',csv:'csv initial'}]);
    assert.equal(await publish(1,'older',-30),false);
    assert.equal(await publish(1,'expired',-30,-1),false);
    assert.equal(await publish(1,'too-long',-1,3600),false);
    await dirty(b);
    assert.deepEqual(await read(),[],'a new offer can invalidate the snapshot before an older worker knows it exists');
    assert.equal(await publish(1,'obsolete'),false);
    assert.equal(await publish(2,'rebuilt'),true);
    await db.exec(`begin; select lw_offer_events.mark_dirty('${a}'); rollback`);
    assert.deepEqual(await read(),[{published_revision:2,web:{mark:'rebuilt'},calendar:'calendar rebuilt',csv:'csv rebuilt'}]);
    await db.exec("update lw_offer_events.publication set valid_until = now() - interval '1 seconds'");
    assert.deepEqual(await read(),[]);
    await db.exec('reset role; set role anon');
    await assert.rejects(db.exec('select * from lw_offer_events.fresh_publication'), /permission denied/);
  } finally { await db.close(); }
});
