import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from scripts.run_validated_public_build import BUILD_MODULES, command_plan


class ValidatedPublicBuildTests(unittest.TestCase):
    @patch("scripts.run_validated_public_build.sys.executable", "python")
    def test_skip_tests_plan_contains_only_build_modules(self):
        self.assertEqual(command_plan(True), [["python", "-m", module] for module in BUILD_MODULES])

    def test_public_build_always_retires_elapsed_legacy_class_pages(self):
        self.assertIn("scripts.retire_expired_public_pages", BUILD_MODULES)
        self.assertGreater(
            BUILD_MODULES.index("scripts.retire_expired_public_pages"),
            BUILD_MODULES.index("scripts.build_landers"),
        )
        self.assertGreater(
            BUILD_MODULES.index("scripts.retire_expired_public_pages"),
            BUILD_MODULES.index("scripts.build_index_and_sitemap"),
        )

    @patch("scripts.run_validated_public_build.sys.executable", "python")
    def test_default_plan_finishes_with_repository_tests(self):
        self.assertEqual(command_plan(False)[-1], ["python", "-m", "unittest", "discover", "tests"])


    def test_group_quote_page_is_not_rendered_or_rewritten(self):
        from scripts import build_slug_hubs as hubs

        source = (hubs.ROOT / "docs" / "group-training.html").read_bytes()
        with TemporaryDirectory() as directory:
            output = Path(directory) / "group-training.html"
            output.write_bytes(source)
            render = Mock(side_effect=AssertionError("legacy group renderer called"))
            with patch.object(hubs, "OUTPUT_DIR", Path(directory)):
                self.assertEqual(hubs.write_slug_hub_page({"slug": "group-training"}, render, None), output)
            render.assert_not_called()
            self.assertEqual(output.read_bytes(), source)

    def test_incomplete_or_missing_group_page_fails_closed(self):
        from scripts import build_slug_hubs as hubs

        with TemporaryDirectory() as directory:
            output = Path(directory) / "group-training.html"
            render = Mock()
            with patch.object(hubs, "OUTPUT_DIR", Path(directory)):
                with self.assertRaises(FileNotFoundError):
                    hubs.write_slug_hub_page({"slug": "group-training"}, render, None)
                output.write_text('<section id="request-form"></section>', encoding="utf-8")
                with self.assertRaises(ValueError):
                    hubs.write_slug_hub_page({"slug": "group-training"}, render, None)
            render.assert_not_called()
            self.assertEqual(output.read_text(encoding="utf-8"), '<section id="request-form"></section>')

    def test_other_hubs_still_render_and_write(self):
        from scripts import build_slug_hubs as hubs

        with TemporaryDirectory() as directory:
            render = Mock(return_value="<main>Public class choices</main>")
            with patch.object(hubs, "OUTPUT_DIR", Path(directory)), patch.object(
                hubs, "apply_build_metadata", side_effect=lambda html, meta: html
            ) as metadata:
                output = hubs.write_slug_hub_page({"slug": "bls"}, render, "metadata")
            render.assert_called_once_with()
            metadata.assert_called_once_with("<main>Public class choices</main>", "metadata")
            self.assertEqual(output.read_text(encoding="utf-8"), "<main>Public class choices</main>\n")


if __name__ == "__main__":
    unittest.main()
