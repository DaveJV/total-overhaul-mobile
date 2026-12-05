from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mobile_config.settings import parse_settings_text
from mobile_config.validate import (
    parse_openmw_text,
    scan_manifest,
    validate_openmw,
    validate_settings,
)


class OpenmwValidationTests(unittest.TestCase):
    def _text(self, content: str = "A.esm", data: str = "/t/data/0000") -> str:
        return "\n".join(
            [
                "fallback-archive=Morrowind.bsa",
                f'data="{data}"',
                f"content={content}",
                "groundcover=grass.esp",
                "encoding=win1252",
                "",
            ]
        )

    def test_valid_config_passes(self) -> None:
        report = validate_openmw(
            text=self._text(),
            expected_data_dirs=["/t/data/0000"],
            expected_fallback=["Morrowind.bsa"],
            expected_content=["A.esm"],
            expected_groundcover=["grass.esp"],
            expected_encoding="win1252",
        )
        self.assertEqual(report.errors, [])

    def test_reordered_content_fails(self) -> None:
        report = validate_openmw(
            text=self._text(content="B.esm"),
            expected_data_dirs=["/t/data/0000"],
            expected_fallback=["Morrowind.bsa"],
            expected_content=["A.esm"],
            expected_groundcover=["grass.esp"],
            expected_encoding="win1252",
        )
        self.assertTrue(any("content_order" in error for error in report.errors))

    def test_unexpected_key_fails(self) -> None:
        text = self._text() + "resources=/pc/resources\n"
        parsed = parse_openmw_text(text)
        self.assertTrue(parsed["unknown"])
        report = validate_openmw(
            text=text,
            expected_data_dirs=["/t/data/0000"],
            expected_fallback=["Morrowind.bsa"],
            expected_content=["A.esm"],
            expected_groundcover=["grass.esp"],
            expected_encoding="win1252",
        )
        self.assertTrue(report.errors)


class SettingsValidationTests(unittest.TestCase):
    def test_valid_settings_pass(self) -> None:
        text = "[Shaders]\nmax lights = 6\n"
        report = validate_settings(
            text=text,
            expected={("Shaders", "max lights"): "6"},
            parse_func=parse_settings_text,
        )
        self.assertEqual(report.errors, [])

    def test_launcher_owned_key_fails(self) -> None:
        text = "[Video]\nresolution x = 1920\n"
        report = validate_settings(
            text=text,
            expected={("Video", "resolution x"): "1920"},
            parse_func=parse_settings_text,
        )
        self.assertTrue(report.errors)

    def test_duplicate_key_fails(self) -> None:
        text = "[Shaders]\nmax lights = 6\nmax lights = 8\n"
        report = validate_settings(
            text=text,
            expected={("Shaders", "max lights"): "8"},
            parse_func=parse_settings_text,
        )
        self.assertTrue(any("duplicate" in error for error in report.errors))

    def test_unknown_key_fails(self) -> None:
        text = "[General]\nnot a key = 1\n"
        report = validate_settings(
            text=text,
            expected={("General", "not a key"): "1"},
            parse_func=parse_settings_text,
        )
        self.assertTrue(report.errors)


class ManifestScanTests(unittest.TestCase):
    def _write(self, root: Path, rows: list[dict]) -> Path:
        path = root / "manifest.jsonl"
        path.write_text(
            "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
        )
        return path

    def test_keep_rows_pass(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = self._write(Path(temp.name), [{"decision": "keep"}])
        result = scan_manifest(path)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["decisions"], {"keep": 1})

    def test_transform_and_omit_rows_fail(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = self._write(
            Path(temp.name),
            [{"decision": "transform"}, {"decision": "omit"}],
        )
        result = scan_manifest(path)
        self.assertEqual(len(result["errors"]), 2)

    def test_output_fields_fail(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = self._write(
            Path(temp.name),
            [{"decision": "keep", "output_path": "x.dds", "output_bytes": 1}],
        )
        result = scan_manifest(path)
        self.assertTrue(result["errors"])


if __name__ == "__main__":
    unittest.main()
