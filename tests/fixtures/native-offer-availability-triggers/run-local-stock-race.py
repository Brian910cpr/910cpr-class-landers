#!/usr/bin/env python3
"""Optional disposable native PostgreSQL race, never part of the live app."""
import os
import re
import subprocess
from pathlib import Path

SOURCE = Path(__file__).with_name("digital-addon-inventory-transaction.test.mjs")
DB = "checkout_race_fixture"

def assert_serialized(psql, env, cmd, order, winner, waiter, expected_second):
    import select
    import time
    with subprocess.Popen(psql, env=env, text=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first:
        with subprocess.Popen(psql, env=env, text=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as second:
            try:
                first.stdin.write(f"begin; {winner}\n")
                first.stdin.flush()
                if not select.select([first.stdout], [], [], 8)[0] or first.stdout.readline().strip() != "t":
                    raise AssertionError(f"{order}: first operation did not acquire the hold lock.")
                second.stdin.write("set application_name='lw_fixture_settlement_waiter';"
                                   "set statement_timeout='12s';" + waiter + "\n")
                second.stdin.close()
                deadline = time.monotonic() + 7
                while time.monotonic() < deadline:
                    waiting = cmd("select count(*) from pg_stat_activity where "
                                  "application_name='lw_fixture_settlement_waiter' "
                                  "and cardinality(pg_blocking_pids(pid)) > 0;")
                    if waiting.stdout.strip() == "1":
                        break
                    time.sleep(0.05)
                else:
                    raise AssertionError(f"{order}: second connection did not block on the first.")
                first.stdin.write("commit;\n")
                first.stdin.close()
                if first.wait(timeout=8) or second.wait(timeout=8):
                    raise AssertionError(f"{order}: a synthetic transaction failed.")
                if second.stdout.read().strip() != expected_second:
                    raise AssertionError(f"{order}: the waiting operation returned an unexpected state.")
            finally:
                for child in (first, second):
                    if child.poll() is None:
                        child.kill()


def check_settlement_order(psql, env, cmd, paid_first):
    """Inject conflicting synthetic evidence and prove hold lock serialization."""
    order = "paid_first" if paid_first else "expiry_first"
    checkout = "cs_test_" + order
    paid = f"select see_paid('{order}','{checkout}');"
    expire = f"select release_code('{order}',11,'{checkout}');"
    winner, waiter = (paid, expire) if paid_first else (expire, paid)
    cmd(f"insert into unit_fixture values ('unit-{order}',null,false);"
        f"select hold_code('{order}',10);"
        f"update hold_fixture set started=true, checkout='{checkout}' where id='{order}';")
    assert_serialized(psql, env, cmd, order, winner, waiter, "f")
    expected = f"{order}|t|t" if paid_first else "unowned|f|f"
    actual = cmd(f"select coalesce(u.owner,'unowned'),u.paid,h.paid "
                 f"from unit_fixture u,hold_fixture h where u.id='unit-{order}' and h.id='{order}';")
    if actual.stdout.strip() != expected:
        raise AssertionError(f"{order}: order and unit state diverged.")
    if not paid_first:
        cmd("select hold_code('replacement',20);")
        if cmd(paid).stdout.strip() != "f" or cmd(
                f"select owner,paid from unit_fixture where id='unit-{order}';"
        ).stdout.strip() != "replacement|f":
            raise AssertionError("Late payment must not consume the replacement order's unit.")
    print(f"PASS: {order} serialized conflicting synthetic evidence without transferring a paid unit.")


def check_room_pause_order(psql, env, cmd):
    """Use the drafted pause function and a reduced paid-writer lock probe."""
    source = SOURCE.with_name("publish-heartsaver-pilot.sql").read_text()
    start = "create function lw_offer_events.pause_heartsaver_pilot_room"
    fn = source[source.index(start):].split("\n$$;", 1)[0] + "\n$$;"
    cmd("""
      create schema lw_offer_events;
      create table lw_offer_events.publication(singleton bool primary key,source_revision bigint,canonical_revision bigint);
      insert into lw_offer_events.publication values(true,4,4);
      create table public.resources(id uuid primary key,location_id uuid not null,active bool not null);
      insert into public.resources values('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002',true);
      create table lw_offer_events.heartsaver_pilot_room_binding(scope_id text primary key,resource_id uuid,location_id uuid);
      insert into lw_offer_events.heartsaver_pilot_room_binding
      select 'brian-shipyard-b.v1',id,location_id from public.resources;
      create function public.fixture_paid_writer_room_probe() returns bool language plpgsql as $$
      begin
        perform 1 from lw_offer_events.publication where singleton for update;
        perform 1 from public.resources where id='00000000-0000-0000-0000-000000000001' and active for share;
        return found;
      end; $$;
    """ + fn)
    pause = "select lw_offer_events.pause_heartsaver_pilot_room('00000000-0000-0000-0000-000000000001');"
    paid = "select public.fixture_paid_writer_room_probe();"
    check = "select r.active,p.source_revision,p.canonical_revision from public.resources r,lw_offer_events.publication p;"
    assert_serialized(psql, env, cmd, "room_paid_first", paid, pause, "t")
    if cmd(check).stdout.strip() != "f|5|5":
        raise AssertionError("The room pause did not fence publication after the room reader committed.")
    cmd("update public.resources set active=true;")
    assert_serialized(psql, env, cmd, "room_pause_first", pause, paid, "f")
    if cmd(check).stdout.strip() != "f|6|6":
        raise AssertionError("The waiting paid-writer probe did not see the paused room revision.")
    print("PASS: Room pause and paid-writer room probe serialized in both lock orders.")


def main():
    if os.environ.get("LW_RUN_LOCAL_STOCK_RACE") != "1":
        raise SystemExit("Stock race not enabled; use a fresh local checkout_race_fixture database.")
    port = os.environ.get("LW_STOCK_RACE_PORT", "")
    if not re.fullmatch(r"[0-9]{4,5}", port) or not 1024 <= int(port) <= 65535:
        raise SystemExit("Supply an explicit local test PostgreSQL port.")
    sql = SOURCE.read_text().split("await db.exec(`", 1)[1].split("`);", 1)[0]
    # Fixed local destination; no database URL or inherited connection override.
    env = {"PATH": os.environ["PATH"], "PGCONNECT_TIMEOUT": "3"}
    password = os.environ.get("LW_STOCK_RACE_PASSWORD")
    if password:
        env["PGPASSWORD"] = password
    psql = ["psql", "-X", "-qAt", "-h", "127.0.0.1", "-p", port,
            "-U", "checkout_fixture", "-d", DB, "-v", "ON_ERROR_STOP=1"]
    def cmd(statement, check=True):
        return subprocess.run(psql, input=statement, env=env, text=True, capture_output=True,
                              timeout=15, check=check)
    # Prove the destination has no prior public relations and opt in to a fresh DB.
    result = cmd("select current_database(),(select count(*) from pg_tables where schemaname='public');")
    if result.stdout.strip() != DB + "|0":
        raise SystemExit("Refusing to use a nonempty or unexpected database.")
    cmd(sql)
    with subprocess.Popen(psql, env=env, text=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first:
        try:
            first.stdin.write("begin; select hold_code('first', 10);\n\\echo FIRST_HAS_UNIT\n")
            first.stdin.flush()
            import select
            if not select.select([first.stdout], [], [], 8)[0]:
                raise AssertionError("First transaction did not reserve in time.")
            # The SELECT void result comes first, followed by psql's explicit marker.
            line = first.stdout.readline()
            if line.strip() != "FIRST_HAS_UNIT":
                line = first.stdout.readline()
            if line.strip() != "FIRST_HAS_UNIT":
                raise AssertionError("First transaction did not confirm its reservation.")
            second = cmd("select hold_code('second', 10);", check=False)
            if second.returncode == 0 or "stock_unavailable" not in second.stderr:
                raise AssertionError("Second reservation should skip the locked unit and fail.")
            first.stdin.write("commit;\n\\q\n")
            first.stdin.flush()
            if first.wait(timeout=8):
                raise AssertionError("First transaction did not commit.")
        finally:
            if first.poll() is None:
                first.kill()
    check = cmd("select owner,(select count(*) from hold_fixture) from unit_fixture;")
    if check.stdout.strip() != "first|1":
        raise AssertionError("Expected one winning hold and no abandoned second row.")
    print("PASS: Two native PostgreSQL connections raced for the last digital unit.")
    check_settlement_order(psql, env, cmd, paid_first=True)
    check_settlement_order(psql, env, cmd, paid_first=False)
    check_room_pause_order(psql, env, cmd)

if __name__ == "__main__":
    main()
