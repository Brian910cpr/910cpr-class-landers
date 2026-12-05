"""Offline reproduction against actual workflow probe and iCal CLI; no outbound network."""
import contextlib
import argparse
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import MagicMock, patch
import urllib.error
from scripts import build_sessions_current as source
from scripts import validate_public_refresh_output as guard

ROOT = Path(__file__).resolve().parents[1]
workflow = (ROOT / ".github/workflows/refresh-public-site.yml").read_text()
probe_step = workflow.split("- name: Compute Enrollware iCal hash", 1)[1].split("- name:", 1)[0]
probe = probe_step.split("$script = @'\n", 1)[1].split("\n          '@", 1)[0]
import textwrap
probe = textwrap.dedent(probe)
sample = {
    "transport_failure": urllib.error.URLError("synthetic unreachable"),
    "html_200": b"<!doctype html><html><body>Sign in</body></html>",
    "truncated_ics_200": b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nEND:VCALENDAR\r\n",
    "valid_empty_ics_200": b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n",
    "valid_occupied_ics_200": (
        b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:12345\r\n"
        b"SUMMARY:AHA BLS Provider (Initial)\r\nDTSTART:20901208T153000Z\r\n"
        b"DTEND:20901208T173000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"),
}
sample["partial_invalid_start_ics_200"] = sample["valid_occupied_ics_200"].replace(
    b"END:VCALENDAR", b"BEGIN:VEVENT\r\nUID:67890\r\nDTSTART:NOT-A-DATE\r\nEND:VEVENT\r\nEND:VCALENDAR")
sample["duplicate_start_ics_200"] = sample["valid_occupied_ics_200"].replace(
    b"DTSTART:20901208T153000Z\r\n", b"DTSTART:20901208T153000Z\r\nDTSTART:20901208T163000Z\r\n")
sample["duplicate_end_ics_200"] = sample["valid_occupied_ics_200"].replace(
    b"DTEND:20901208T173000Z\r\n", b"DTEND:20901208T173000Z\r\nDTEND:20901208T163000Z\r\n")
sample["invalid_explicit_end_ics_200"] = sample["valid_occupied_ics_200"].replace(
    b"DTEND:20901208T173000Z", b"DTEND:NOT-A-DATE")
sample["valid_fallback_identity_ics_200"] = sample["valid_occupied_ics_200"].replace(b"UID:12345\r\n", b"")
PRIOR = json.dumps({
    "build":{"generated_at":"2026-11-23T12:00:00-05:00", "source_mode":"enrollware_ical_authoritative"},
    "sessions":[{"session_id":"12345","timing":{"start_at":"2090-12-08T10:30:00-05:00"}}],
}, sort_keys=True).encode()

def outcome(fn):
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            fn()
        return "pass"
    except (ValueError, urllib.error.URLError) as e:
        return f"{type(e).__name__}:{str(e)[:110]}"

def run_case(label, response, warm):
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        destination = d/"data/sessions_current.json"
        out = d/"actions-out"; out.touch()
        if warm:
            destination.parent.mkdir(parents=True)
            destination.write_bytes(PRIOR)
        response_obj = MagicMock()
        response_obj.__enter__.return_value.read.return_value = response
        kwargs = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response_obj}
        args = ["build_sessions_current", "--source", "enrollware_ical", "--repo-root", str(d),
                "--course-map", str(ROOT/"data/config/course_map.json"), "--ical-url", "https://example.test/calendar"]
        a = Path.cwd()
        try:
            os.chdir(d)
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(out), "LANDER_ENROLLWARE_ICAL_URL": "https://example.test/calendar"}):
                with patch("urllib.request.urlopen", **kwargs):
                    public_probe = outcome(lambda: exec(compile(probe,"workflow probe","exec"),{}))
                    with patch.object(sys, "argv", args), patch.object(source, "BuildStatusReporter", return_value=MagicMock()), patch.object(source, "enrollment_url_unavailable_reason",return_value=None):
                        admin_import = outcome(source.main)
        finally:
            os.chdir(a)
        target = destination.read_bytes() if destination.exists() else None
        output = json.loads(target) if target else {}
        return {
            "case":label, "warm":warm, "public_probe":public_probe, "probe_outputs_written":bool(out.stat().st_size),
            "admin_import":admin_import, "prior_bytes_untouched": target == PRIOR if warm else target is None,
            "target_exists":target is not None,
            "source_rows":len(output["sessions"]) if target else None,
            "build_source_mode":output.get("build",{}).get("source_mode"),
            "freshness_unchanged":output.get("build",{}).get("generated_at") == "2026-11-23T12:00:00-05:00" if warm else None,
        }

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--require-safe',action='store_true')
    args = parser.parse_args()
    safe_cases = []
    for k,v in sample.items():
        for warm in (False, True):
            result = run_case(k, v, warm)
            print(json.dumps(result, sort_keys=True))
            if k in ("valid_occupied_ics_200", "valid_fallback_identity_ics_200"):
                safe_cases.append(result["public_probe"] == result["admin_import"] == "pass"
                                  and result["source_rows"] == 1)
            else:
                safe_cases.append(result["public_probe"] != "pass" and result["admin_import"] != "pass"
                                  and not result["probe_outputs_written"] and result["prior_bytes_untouched"]
                                  and (result["freshness_unchanged"] if warm else not result["target_exists"]))
    if args.require_safe:
        assert all(safe_cases), "availability input guard accepted, overwrote or refreshed unverified coverage"
    for name,rows in (("empty_final_schedule",[]),("native_only_nonempty_final_schedule",[{"session_id":"lw-fixture"}])):
        touched=[]
        def read(path):
            if path == guard.SCHEDULE_PATH: return {"sessions":rows}
            touched.append(path.name)
            raise ValueError("stopped after initial nonempty guard")
        with patch.object(guard,"load_json",side_effect=read):
            summary=outcome(guard.main)
        print(json.dumps({"case":name,"outcome":summary,"reached_later_validation":bool(touched)}))

if __name__ == "__main__": main()
