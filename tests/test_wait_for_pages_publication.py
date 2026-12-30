"""Synthetic freshness/identity regressions for the read-only Pages observer gate."""
import io
import json
import os
import tempfile
import unittest
from http.client import IncompleteRead
from unittest.mock import patch

from scripts.wait_for_pages_publication import main, matching_pages_run, read_runs

REFRESH_DONE = "2026-11-18T17:04:48Z"
SHA = "164f3e23f5bf037e7a69002e5a59719701e3dcf0"


def run(created, sha=SHA, status="completed", conclusion="success", name="pages build and deployment"):
    return dict(created_at=created, head_sha=sha, status=status,
                conclusion=conclusion, name=name)


class PagesPublicationWaitTests(unittest.TestCase):
    def test_matching_new_pages_deployment(self):
        item = run("2026-11-18T17:04:47Z")
        self.assertEqual(matching_pages_run([item], SHA, REFRESH_DONE), item)

    def test_old_release_cannot_satisfy_fresh_commit(self):
        self.assertIsNone(matching_pages_run(
            [run("2026-11-18T17:04:47Z", sha="another-commit")], SHA, REFRESH_DONE))
        self.assertIsNone(matching_pages_run(
            [run("2026-11-18T16:52:00Z")], SHA, REFRESH_DONE))

    def test_wrong_workflow_cannot_count_as_deployment(self):
        self.assertIsNone(matching_pages_run(
            [run("2026-11-18T17:04:47Z", name="Refresh admin availability")],
            SHA, REFRESH_DONE))

    def test_latest_matching_run_is_not_hidden_by_older_success(self):
        early = run("2026-11-18T17:04:47Z")
        latest = run("2026-11-18T17:05:47Z", status="in_progress", conclusion=None)
        self.assertEqual(matching_pages_run([early, latest], SHA, REFRESH_DONE), latest)

    def test_sha_scoped_api_query_and_complete_bounded_pagination(self):
        first = [run("2026-11-18T17:04:47Z")] * 30
        second = [run("2026-11-18T17:05:47Z")]
        requests = []

        def response(request, timeout):
            requests.append((request.full_url, timeout))
            rows = first if len(requests) == 1 else second
            return io.BytesIO(json.dumps({"workflow_runs": rows}).encode())

        with patch("scripts.wait_for_pages_publication.urlopen", side_effect=response):
            items = read_runs("example/repo", "test-token", SHA)
        self.assertEqual(len(items), 31)
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(f"head_sha={SHA}" in url for url, _ in requests))
        self.assertTrue(all("per_page=30" in url for url, _ in requests))
        self.assertIn("page=2", requests[-1][0])

    def test_incomplete_github_response_retries_then_verifies_actual_sha(self):
        event = {"workflow_run": {"name": "Refresh admin availability",
                "conclusion": "success", "updated_at": REFRESH_DONE}}
        with tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8") as handle:
            json.dump(event, handle)
            handle.flush()
            with patch.dict(os.environ, {"GITHUB_EVENT_PATH": handle.name,
                    "GITHUB_REPOSITORY": "example/repo", "GITHUB_SHA": SHA,
                    "GITHUB_TOKEN": "test-token"}):
                with patch("scripts.wait_for_pages_publication.read_runs",
                           side_effect=[IncompleteRead(b"partial", 200),
                                        [run("2026-11-18T17:05:47Z")]]) as api:
                    with patch("scripts.wait_for_pages_publication.time.sleep"):
                        self.assertEqual(main(), 0)
            self.assertEqual(api.call_count, 2)

    def test_bounded_pages_exhaustion_fails_closed(self):
        full = [run("2026-11-18T17:04:47Z")] * 30
        def response(_request, timeout):
            # Each HTTP request gets its own stream, just like urlopen.
            return io.BytesIO(json.dumps({"workflow_runs": full}).encode())
        with patch("scripts.wait_for_pages_publication.urlopen", side_effect=response):
            with self.assertRaisesRegex(ValueError, "bounded pagination"):
                read_runs("example/repo", "test-token", SHA)

    def test_empty_filtered_collection_uses_bounded_exact_fallback(self):
        wrong_sha = run("2026-11-18T17:05:49Z", sha="wrong")
        wrong_name = run("2026-11-18T17:05:49Z", name="Refresh admin availability")
        early = run("2026-11-18T17:04:47Z")
        failed = run("2026-11-18T17:05:47Z", conclusion="failure")
        requests = []

        def response(request, timeout):
            requests.append(request.full_url)
            rows = [] if len(requests) == 1 else [wrong_sha, wrong_name, early, failed]
            return io.BytesIO(json.dumps({"workflow_runs": rows}).encode())

        with patch("scripts.wait_for_pages_publication.urlopen", side_effect=response):
            items = read_runs("example/repo", "test-token", SHA)
        self.assertEqual(items, [early, failed])
        self.assertIn("head_sha=", requests[0])
        self.assertNotIn("head_sha=", requests[1])
        self.assertEqual(len(requests), 2)
        self.assertEqual(matching_pages_run(items, SHA, REFRESH_DONE), failed)

    def test_fallback_without_exact_match_stays_closed(self):
        def response(request, timeout):
            rows = [run("2026-11-18T17:05:47Z", sha="wrong")]
            return io.BytesIO(json.dumps({"workflow_runs": rows}).encode())
        with patch("scripts.wait_for_pages_publication.urlopen", side_effect=response):
            self.assertEqual(read_runs("example/repo", "test-token", SHA), [])

    def test_stale_filtered_exact_match_does_not_hide_recent_fallback(self):
        stale = run("2026-11-18T16:52:00Z")
        fresh = run("2026-11-18T17:05:47Z")
        with patch("scripts.wait_for_pages_publication.urlopen", side_effect=[
            io.BytesIO(json.dumps({"workflow_runs": [stale]}).encode()),
            io.BytesIO(json.dumps({"workflow_runs": [fresh]}).encode()),
        ]) as api:
            items = read_runs("example/repo", "test-token", SHA, REFRESH_DONE)
        self.assertEqual(api.call_count, 2)
        self.assertEqual(matching_pages_run(items, SHA, REFRESH_DONE), fresh)

    def test_equal_creation_times_choose_latest_attempt_then_run_id(self):
        old = dict(run("2026-11-18T17:05:47Z"), id=4, run_attempt=1)
        retry = dict(old, run_attempt=2, status="in_progress", conclusion=None)
        newer = dict(old, id=5, run_attempt=1, conclusion="failure")
        self.assertEqual(matching_pages_run([old, retry], SHA, REFRESH_DONE), retry)
        self.assertEqual(matching_pages_run([newer, retry], SHA, REFRESH_DONE), newer)

    def test_exact_deployment_completes_after_old_wait_bound(self):
        event = {"workflow_run": {"name": "Refresh admin availability",
                "conclusion": "success", "updated_at": REFRESH_DONE}}
        pending = run("2026-11-18T17:04:47Z", status="in_progress", conclusion=None)
        ready = run("2026-11-18T17:04:47Z")
        with tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8") as handle:
            json.dump(event, handle)
            handle.flush()
            with patch.dict(os.environ, {"GITHUB_EVENT_PATH": handle.name,
                    "GITHUB_REPOSITORY": "example/repo", "GITHUB_SHA": SHA,
                    "GITHUB_TOKEN": "test-token"}):
                with patch("scripts.wait_for_pages_publication.read_runs",
                           side_effect=[[pending], [pending], [ready]]) as api, \
                     patch("scripts.wait_for_pages_publication.time.monotonic",
                           side_effect=[0, 210, 303]), \
                     patch("scripts.wait_for_pages_publication.time.sleep"):
                    self.assertEqual(main(), 0)
                self.assertEqual(api.call_count, 3)

    def test_wrong_commit_still_fails_after_extended_bound(self):
        event = {"workflow_run": {"name": "Refresh admin availability",
                "conclusion": "success", "updated_at": REFRESH_DONE}}
        with tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8") as handle:
            json.dump(event, handle)
            handle.flush()
            with patch.dict(os.environ, {"GITHUB_EVENT_PATH": handle.name,
                    "GITHUB_REPOSITORY": "example/repo", "GITHUB_SHA": SHA,
                    "GITHUB_TOKEN": "test-token"}):
                with patch("scripts.wait_for_pages_publication.read_runs",
                           return_value=[run("2026-11-18T17:04:47Z", sha="wrong")]), \
                     patch("scripts.wait_for_pages_publication.time.monotonic",
                           side_effect=[0, 420]), \
                     patch("scripts.wait_for_pages_publication.time.sleep"):
                    self.assertEqual(main(), 1)

    def test_absent_run_fails_closed(self):
        self.assertIsNone(matching_pages_run([], SHA, REFRESH_DONE))


if __name__ == "__main__":
    unittest.main()
