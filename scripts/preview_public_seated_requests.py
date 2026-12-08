"""Replay a protected canonical demand file into an isolated preview. No publishing."""
import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from scripts.public_seated_request_envelope import ts
from scripts.public_seated_request_feed import add_seated_requests


def load_json(path, limit=5*1024*1024):
    with Path(path).open("rb") as file:
        raw = file.read(limit+1)
    if len(raw)>limit:
        raise ValueError("input is too large for isolated preview")
    return json.loads(raw)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("demand","baseline","policy","closures","preview-dir"):
        p.add_argument("--"+name,required=True)
    p.add_argument("--same-run-binding", help="Digest computed by the private preview job; no public input.")
    p.add_argument("--now",help="Optional replay clock; output is never an active feed.")
    args=p.parse_args()
    dest=Path(args.preview_dir).resolve(strict=True)
    if not dest.is_dir() or not dest.name.startswith("private-preview-") or any(
        part in ("docs","public","static") for part in dest.parts):
        p.error("use an isolated private-preview-* directory")
    now=ts(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        p.error("invalid replay clock")
    policy, closures = load_json(args.policy), load_json(args.closures)
    if policy.get("schemaVersion") != "public-seated-request-policy.preview.v1":
        p.error("unknown scoped preview policy")
    if closures.get("schemaVersion") != "public-registration-closures.v1":
        p.error("unknown closure policy")
    page=policy.get("page")
    if not isinstance(page,str) or not re.fullmatch(r"/[a-z0-9-]+\.html",page):
        p.error("invalid page")
    preview=add_seated_requests(load_json(args.baseline, limit=24*1024*1024),load_json(args.demand),now,page,
                                policy["courses"],policy["venues"],closures.get("closures"),
                                binding=args.same_run_binding)
    if preview is None:
        p.error("request proof or publication baseline failed validation; no output written")
    fd,temp=tempfile.mkstemp(dir=dest,suffix=".tmp")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump(preview,stream,separators=(",",":"))
        os.replace(temp,dest/(page[1:-5]+".preview.json"))
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    print("Isolated calendar preview generated; no feed was published.")


if __name__=="__main__":
    main()
