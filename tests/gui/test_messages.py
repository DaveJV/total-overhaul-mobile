"""AC6: every error code string raised in src/ has a catalog entry.

This test re-derives the raised-code set from source independently of
``messages.py``'s own ``_DISCOVERED_CODES`` list, so a future code added
anywhere in ``src/`` that is not also added to the catalog fails here.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from total_overhaul_mobile.gui import messages
from total_overhaul_mobile.packaging.adb import AdbError, AdbOutputTooLarge, AdbTimeout, ArgvTooLong

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "total_overhaul_mobile"

# raise SomeError("code_literal", ...) or raise SomeError(\n    "code_literal", ...)
_RAISE_PATTERN = re.compile(r'raise\s+(\w*(?:Error|Refused))\(\s*\n?\s*"([a-zA-Z0-9_]+)"')
# the _require_file(path, "code_literal", label) helper in pipeline/build.py
_REQUIRE_FILE_PATTERN = re.compile(r'_require_file\([^,]+,\s*"([a-zA-Z0-9_]+)"')

# Section 6 explicitly scopes the catalog to these exception classes, plus
# the AdbError family (message-only, keyed by class name) and the other
# message-only classes documented in messages.py.
_CODE_BEARING_CLASSES = {
    "BuildError", "DeployError", "ManifestError", "DeviceError",
    "AtlasDependencyError", "AtlasValidationError",
    "PlanRefused", "TransferRefused",
}


def _collect_codes() -> set[str]:
    codes: set[str] = set()
    for path in SRC_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for cls, code in _RAISE_PATTERN.findall(text):
            if cls in _CODE_BEARING_CLASSES:
                codes.add(code)
        codes.update(_REQUIRE_FILE_PATTERN.findall(text))
    return codes


class CatalogCoverageTests(unittest.TestCase):
    def test_every_raised_code_has_a_catalog_entry(self) -> None:
        codes = _collect_codes()
        self.assertGreater(len(codes), 50, "sanity: the extraction should find many codes")
        missing = sorted(
            code for code in codes if code not in messages.CATALOG
        )
        self.assertEqual(missing, [], f"codes with no catalog entry: {missing}")

    def test_lookup_by_code_string_never_falls_back_for_known_codes(self) -> None:
        for code in _collect_codes():
            entry = messages.lookup(code)
            self.assertEqual(entry.code, code)

    def test_beta_codes_from_section_6_are_present(self) -> None:
        beta_codes = [
            "cancelled", "code_digest_unavailable",
            "audit_source_missing", "audit_source_invalid", "audit_engine_unknown",
            "audit_items_empty", "audit_scan_failed", "audit_cancelled",
            "audit_output_inside_repository", "audit_output_unwritable",
        ]
        for code in beta_codes:
            self.assertIn(code, messages.CATALOG, code)


class AdbClassKeyedTests(unittest.TestCase):
    def test_adb_error_is_keyed_by_class(self) -> None:
        entry = messages.lookup(AdbError("boom"))
        self.assertEqual(entry.code, "adb_error")

    def test_argv_too_long_is_keyed_by_class(self) -> None:
        entry = messages.lookup(ArgvTooLong("boom"))
        self.assertEqual(entry.code, "adb_argv_too_long")

    def test_adb_timeout_is_keyed_by_class(self) -> None:
        entry = messages.lookup(AdbTimeout("boom"))
        self.assertEqual(entry.code, "adb_timeout")

    def test_adb_output_too_large_resolves_to_adb_error(self) -> None:
        entry = messages.lookup(AdbOutputTooLarge("boom"))
        self.assertEqual(entry.code, "adb_error")


class UnknownCodeFallbackTests(unittest.TestCase):
    def test_unknown_code_never_raises(self) -> None:
        entry = messages.lookup("totally_unknown_code_xyz")
        self.assertEqual(entry.code, messages.UNKNOWN_CODE)

    def test_unknown_exception_class_never_raises(self) -> None:
        entry = messages.lookup(RuntimeError("plain"))
        self.assertEqual(entry.code, messages.UNKNOWN_CODE)

    def test_format_details_never_raises(self) -> None:
        text = messages.format_details(RuntimeError("plain message"))
        self.assertIn("plain message", text)


if __name__ == "__main__":
    unittest.main()
