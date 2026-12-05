from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.settings import parse_settings_text
from total_overhaul_mobile.mobile_config.validate import (
    parse_openmw_text,
    scan_manifest,
    validate_openmw,
    validate_override,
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

    def test_replace_is_parsed_but_rejected_in_the_global_file(self) -> None:
        text = "replace=data\n" + self._text()
        parsed = parse_openmw_text(text)
        self.assertEqual(parsed["replace"], ["data"])
        report = validate_openmw(
            text=text,
            expected_data_dirs=["/t/data/0000"],
            expected_fallback=["Morrowind.bsa"],
            expected_content=["A.esm"],
            expected_groundcover=["grass.esp"],
            expected_encoding="win1252",
        )
        self.assertTrue(any("global_cfg_has_no_replace" in error for error in report.errors))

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

    def test_override_validation_requires_launcher_layer(self) -> None:
        text = "\n".join(
            [
                "replace=data",
                "replace=content",
                "replace=groundcover",
                "replace=fallback-archive",
                "fallback-archive=Morrowind.bsa",
                'data="/t/Data Files"',
                "content=Morrowind.esm",
                "content=launcher-settings.omwscripts",
                "groundcover=grass.esp",
                "encoding=win1252",
                "",
            ]
        )
        report = validate_override(
            text=text,
            expected_data_dirs=["/t/Data Files"],
            expected_fallback=["Morrowind.bsa"],
            expected_content=["Morrowind.esm", "launcher-settings.omwscripts"],
            expected_groundcover=["grass.esp"],
            expected_encoding="win1252",
            expected_replace=[
                "data",
                "content",
                "groundcover",
                "fallback-archive",
            ],
            launcher_data_dirs=["/t/Data Files"],
            launcher_content=["launcher-settings.omwscripts"],
        )
        self.assertEqual(report.errors, [])

        missing = validate_override(
            text=text.replace("content=launcher-settings.omwscripts\n", ""),
            expected_data_dirs=["/t/Data Files"],
            expected_fallback=["Morrowind.bsa"],
            expected_content=["Morrowind.esm"],
            expected_groundcover=["grass.esp"],
            expected_encoding="win1252",
            expected_replace=["data", "content", "groundcover", "fallback-archive"],
            launcher_data_dirs=["/t/Data Files"],
            launcher_content=["launcher-settings.omwscripts"],
        )
        self.assertTrue(
            any("launcher_content_preserved" in error for error in missing.errors)
        )

    def test_override_validation_rejects_replace_config_and_saves(self) -> None:
        text = "\n".join(
            [
                "replace=config",
                "replace=data",
                "replace=content",
                "replace=groundcover",
                "replace=fallback-archive",
                "fallback-archive=Morrowind.bsa",
                'data="/t/Data Files/saves"',
                "content=Morrowind.esm",
                "content=launcher-settings.omwscripts",
                "groundcover=grass.esp",
                "encoding=win1252",
                "",
            ]
        )
        report = validate_override(
            text=text,
            expected_data_dirs=["/t/Data Files/saves"],
            expected_fallback=["Morrowind.bsa"],
            expected_content=["Morrowind.esm", "launcher-settings.omwscripts"],
            expected_groundcover=["grass.esp"],
            expected_encoding="win1252",
            expected_replace=[
                "config",
                "data",
                "content",
                "groundcover",
                "fallback-archive",
            ],
            launcher_data_dirs=["/t/Data Files/saves"],
            launcher_content=["launcher-settings.omwscripts"],
        )
        self.assertTrue(any("no_replace_config" in error for error in report.errors))
        self.assertTrue(any("no_pc_saves" in error for error in report.errors))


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
