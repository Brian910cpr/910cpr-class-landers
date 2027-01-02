"""Validate the exact prospective publication tree, not its diff."""
import collections
import json
import subprocess
import sys


def inspect(commit, cwd=None):
    def git(*args):
        return subprocess.run(["git", *args], cwd=cwd, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout
    # Resolve a commit before enumeration; never accept arbitrary path arguments.
    sha = git("rev-parse", "--verify", "--end-of-options", commit + "^{commit}").strip().decode("ascii")
    raw = git("ls-tree", "-r", "-z", "--full-tree", "--name-only", sha)
    if not raw or not raw.endswith(b"\0"):
        raise ValueError("missing or incomplete tree inventory")
    counts = collections.Counter()
    paths = raw[:-1].split(b"\0")
    for path in paths:
        if not path or b"\\" in path or any(p in (b"", b".", b"..") for p in path.split(b"/")):
            counts["invalid_path"] += 1
        # Check case variants as well; the publisher has Windows and Linux jobs.
        folded = path.lower()
        if folded == b"data/runtime/calendar_snapshots" or folded.startswith(b"data/runtime/calendar_snapshots/"):
            counts["restricted_snapshot"] += 1
        if folded in (b"data/audit/live_availability_snapshot_preview.json", b"data/audit/calendar_snapshot_export_summary.json", b"data/audit/calendar_snapshot_export_report.md", b"data/audit/live_availability_snapshot_report.md", b"data/audit/live_availability_snapshot_trace.json", b"data/audit/live_availability_snapshot_trace.md"):
            counts["restricted_audit"] += 1
    return {"commit": sha, "tracked_count": len(paths), "violations": dict(counts), "ok": not counts}


def main():
    if len(sys.argv) != 2:
        return 2
    try:
        result = inspect(sys.argv[1])
    except (subprocess.SubprocessError, ValueError, UnicodeError, OSError):
        print(json.dumps({"ok": False, "error": "tree_inspection_failed"}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
