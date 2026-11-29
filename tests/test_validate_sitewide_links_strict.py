from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import audit_sitewide_links
from scripts import validate_sitewide_links_strict


class StrictLinkAuditTests(unittest.TestCase):
    def test_query_and_fragment_resolve_against_current_document(self) -> None:
        for relative, expected in [
            ("index.html", "/#request-form"),
            ("group-training.html", "/group-training.html#request-form"),
            ("training/index.html", "/training/index.html#request-form"),
        ]:
            with self.subTest(source=relative):
                source = audit_sitewide_links.DOCS_DIR / relative
                _, normalized, target, fragment = audit_sitewide_links.classify_destination(
                    "?program=AHA%20ACLS%20Group#request-form", source
                )
                self.assertEqual(normalized, expected)
                self.assertEqual(target, source)
                self.assertEqual(fragment, "request-form")

    def test_query_does_not_hide_missing_anchor_or_change_explicit_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            source = docs / "group-training.html"
            source.write_text('<a href="?program=HSI#missing">Request HSI</a>', encoding="utf-8")
            with patch.object(audit_sitewide_links, "DOCS_DIR", docs), patch.object(
                audit_sitewide_links, "ROOT", docs
            ):
                [row] = audit_sitewide_links.audit()
                self.assertEqual(row.status, "BROKEN")
                self.assertIn("anchor missing on target page", row.notes)
                _, _, target, _ = audit_sitewide_links.classify_destination(
                    "/index.html?program=HSI#missing", source
                )
                self.assertEqual(target, docs / "index.html")

    def test_missing_internal_target_blocks_publication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            debug = root / "debug"
            docs.mkdir()
            debug.mkdir()
            (docs / "index.html").write_text(
                '<!doctype html><html><body><a href="/missing.html">Missing target</a></body></html>',
                encoding="utf-8",
            )
            csv_path = debug / "sitewide_link_button_audit.csv"
            md_path = debug / "sitewide_link_button_audit.md"

            with (
                patch.object(audit_sitewide_links, "ROOT", root),
                patch.object(audit_sitewide_links, "DOCS_DIR", docs),
                patch.object(audit_sitewide_links, "DEBUG_DIR", debug),
                patch.object(audit_sitewide_links, "CSV_PATH", csv_path),
                patch.object(audit_sitewide_links, "MD_PATH", md_path),
            ):
                rc = validate_sitewide_links_strict.main()

            self.assertEqual(rc, 1)
            self.assertTrue(csv_path.exists())
            self.assertTrue(md_path.exists())

            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))

            broken = [row for row in rows if row.get("status") == "BROKEN"]
            self.assertEqual(len(broken), 1)
            self.assertEqual(broken[0].get("normalized_destination"), "/missing.html")
            self.assertIn("BROKEN", md_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
