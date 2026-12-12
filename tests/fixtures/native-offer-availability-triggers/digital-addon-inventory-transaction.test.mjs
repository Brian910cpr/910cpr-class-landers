// Disposable PostgreSQL rehearsal only. No real order, stock, or provider calls.
import test from 'node:test';
import assert from 'node:assert/strict';
import {PGlite} from '@electric-sql/pglite';

test('temporary seats and digital units commit together, and late-paid units stay protected',async()=>{
 const db=new PGlite();
 try {
 await db.exec(`
  create table hold_fixture(id text primary key, checkout text, started bool not null default false,
    paid bool not null default false, expires_at int not null, check (started or checkout is null));
  create table unit_fixture(id text primary key, owner text references hold_fixture, paid bool not null default false,
    check (not paid or owner is not null));
  insert into unit_fixture values('unit-1',null,false);
  create function hold_code(p_id text,p_expires int) returns void language plpgsql as $$
  declare u text;
  begin
   insert into hold_fixture(id,expires_at) values(p_id,p_expires);
   select id into u from unit_fixture where owner is null and not paid order by id for update skip locked limit 1;
   if u is null then raise exception 'stock_unavailable'; end if;
   update unit_fixture set owner=p_id where id=u;
  end $$;
  create function see_paid(p_id text,p_checkout text) returns bool language plpgsql as $$
  declare h hold_fixture;
  begin
   select * into h from hold_fixture where id=p_id for update;
   if h.checkout is null or h.checkout is distinct from p_checkout then return false; end if;
   -- A late-paid order with released stock cannot claim another order's code.
   perform 1 from unit_fixture where owner=p_id and not paid for update;
   if not found and not h.paid then return false; end if;
   update unit_fixture set paid=true where owner=p_id;
   update hold_fixture set paid=true where id=p_id;
   return true;
  end $$;
  create function release_code(p_id text,p_now int,p_verified_expired_unpaid_checkout text)
  returns bool language plpgsql as $$
  declare h hold_fixture;
  begin
   select * into h from hold_fixture where id=p_id for update;
   if not found or h.paid or h.expires_at>p_now then return false; end if;
   if not ((not h.started and h.checkout is null and p_verified_expired_unpaid_checkout is null)
       or (h.started and h.checkout is not null and h.checkout is not distinct from p_verified_expired_unpaid_checkout))
    then return false; end if;
   update unit_fixture set owner=null where owner=p_id and not paid;
   return found;
  end $$;

  -- Caller must already have verified the provider signature, account, amount, and currency.
  create table settlement_review_fixture(
   hold_id text primary key references hold_fixture, checkout text not null,
   first_event text not null unique, reason text not null check (reason='stock_unavailable_after_release'));
  create function settle_code_or_review(p_id text,p_checkout text,p_verified_event text)
  returns text language plpgsql as $$
  declare h hold_fixture;
  begin
   select * into h from hold_fixture where id=p_id for update;
   if not found or h.checkout is null or h.checkout is distinct from p_checkout
     or nullif(btrim(p_verified_event),'') is null then return 'unmatched'; end if;
   if exists(select 1 from settlement_review_fixture where hold_id=p_id) then return 'needs_review'; end if;
   if see_paid(p_id,p_checkout) then return 'retained'; end if;
   insert into settlement_review_fixture values(p_id,p_checkout,p_verified_event,'stock_unavailable_after_release');
   return 'needs_review';
  end $$;
 `);
 const one=async(sql, args=[]) => (await db.query(sql,args)).rows[0];
 await db.query('select hold_code($1,$2)',['first',10]);
 await assert.rejects(db.query('select hold_code($1,$2)',['second',20]),/stock_unavailable/);
 assert.equal((await one("select count(*)::int as n from hold_fixture where id='second'")).n,0);
 await db.query("update hold_fixture set started=true where id='first'");
 assert.equal((await one("select release_code('first',11,null) as ok")).ok,false);
 await db.query("update hold_fixture set checkout='cs_test_exact' where id='first'");
 assert.equal((await one("select release_code('first',11,'cs_test_other') as ok")).ok,false);
 assert.equal((await one("select see_paid('first','cs_test_exact') as ok")).ok,true);
 assert.equal((await one("select release_code('first',12,'cs_test_exact') as ok")).ok,false);
 assert.deepEqual(await one('select owner,paid from unit_fixture'),{owner:'first',paid:true});
 assert.equal((await one("select settle_code_or_review('first','cs_test_exact','evt_first') as result")).result,'retained');
 assert.equal((await one('select count(*)::int n from settlement_review_fixture')).n,0);
 await db.query("insert into unit_fixture values ('unit-2',null,false)");
 await db.query('select hold_code($1,$2)',['unpaid',20]);
 await db.query("update hold_fixture set started=true,checkout='cs_test_closed' where id='unpaid'");
 assert.equal((await one("select release_code('unpaid',21,'cs_test_closed') as ok")).ok,true);
 await db.query('select hold_code($1,$2)',['next',30]);
 assert.equal((await one("select settle_code_or_review('unpaid','cs_test_other','evt_wrong') as result")).result,'unmatched');
 assert.equal((await one("select settle_code_or_review('unpaid','cs_test_closed',' ') as result")).result,'unmatched');
 assert.equal((await one('select count(*)::int n from settlement_review_fixture')).n,0);
 for(const event of ['evt_late','evt_late','evt_another_exact_delivery']){
  assert.equal((await one("select settle_code_or_review('unpaid','cs_test_closed',$1) as result",[event])).result,'needs_review');
 }
 assert.deepEqual((await db.query("select * from settlement_review_fixture")).rows,[{
  hold_id:'unpaid',checkout:'cs_test_closed',first_event:'evt_late',reason:'stock_unavailable_after_release'
 }]);
 assert.equal((await one("select paid from hold_fixture where id='unpaid'")).paid,false);
 assert.deepEqual(await one("select owner,paid from unit_fixture where id='unit-2'"),{owner:'next',paid:false});
 } finally {await db.close();}
});
