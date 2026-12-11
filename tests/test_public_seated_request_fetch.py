from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts import fetch_canonical_scheduling_demand as demand


class PrivateSeatedPreviewFetchTests(TestCase):
    def test_scope_is_not_read_from_the_endpoint_override(self):
        base = demand.DEFAULT_URL + "?seated_request_preview=heartsaver-shipyard-v1&unrelated=1"
        default = parse_qs(urlsplit(demand.request_url(base)).query)
        self.assertEqual(set(default), {"from", "to"})
        scoped = parse_qs(urlsplit(demand.request_url(base, jan2_renewal_preview=True)).query)
        self.assertEqual(scoped, dict(default, seated_request_preview=["bls-renewal-shipyard-v1"]))
        with self.assertRaises(ValueError):
            demand.request_url("https://example.test/functions/v1/canonical-scheduling-demand",
                               jan2_renewal_preview=True)

    def test_fetch_explicit_environment_optin_does_not_change_default(self):
        now = datetime(2026, 12, 10, 22, 20, tzinfo=timezone.utc)
        packet = {"schema_version": demand.SCHEMA_VERSION, "generated_at": now.isoformat(),
                  "sessions": [], "non_session_sources": []}
        for optin in (None, "false", "true"):
            with self.subTest(optin=optin), TemporaryDirectory() as tmp:
                env = {"HOT_SYNC_ADMIN_KEY": "fixture-only"}
                if optin is not None:
                    env["LANDER_JAN2_RENEWAL_REQUEST_PREVIEW"] = optin
                with patch.dict(demand.os.environ, env, clear=True), \
                     patch.object(demand, "OUTPUT", Path(tmp) / "packet.json"), \
                     patch.object(demand, "STATUS_OUTPUT", Path(tmp) / "status.json"), \
                     patch.object(demand, "fetch", return_value=packet) as fetch:
                    self.assertEqual(demand.run(now=now), 0)
                    flags = {"jan2_renewal_preview": True} if optin == "true" else {}
                    fetch.assert_called_once_with(url=demand.DEFAULT_URL, key="fixture-only", **flags)
