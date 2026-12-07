#!/usr/bin/env python3
"""Optional disposable native PostgreSQL race, never part of the live app."""
import os
import re
import subprocess
from pathlib import Path

SOURCE = Path(__file__).with_name("digital-addon-inventory-transaction.test.mjs")
DB = "checkout_race_fixture"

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

if __name__ == "__main__":
    main()
