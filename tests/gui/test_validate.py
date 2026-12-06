"""AC3: unit tests for validation (docs/release-beta.md section 9)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from total_overhaul_mobile.gui import validate


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class SourceConfigTests(unittest.TestCase):
    def test_missing_cfg_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "openmw.cfg"
            errors = validate.source_config_errors(missing)
            self.assertTrue(any("missing" in e for e in errors))

    def test_unparseable_cfg_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _write(Path(tmp) / "openmw.cfg", "this is not a valid line at all without equals\n")
            errors = validate.source_config_errors(cfg)
            self.assertTrue(any("could not be parsed" in e for e in errors))

    def test_missing_data_dir_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _write(root / "openmw.cfg", f'data="{root / "does-not-exist"}"\n')
            errors = validate.source_config_errors(cfg)
            self.assertTrue(any("data dir is missing" in e for e in errors))

    def test_existing_data_dir_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "Data Files"
            data_dir.mkdir()
            cfg = _write(root / "openmw.cfg", f'data="{data_dir}"\n')
            errors = validate.source_config_errors(cfg)
            self.assertEqual(errors, [])


class StagingLocationTests(unittest.TestCase):
    def test_staging_inside_repo_is_refused(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        self.assertTrue((repo_root / ".git").exists())
        candidate = repo_root / "tests" / "gui" / "fixtures" / "staging-inside-repo"
        errors = validate.staging_errors(candidate)
        self.assertTrue(any("Git repository" in e for e in errors))

    def test_staging_inside_source_tree_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source_root = Path(tmp) / "mods"
            source_root.mkdir()
            candidate = source_root / "staging"
            errors = validate.staging_errors(candidate, source_roots=[source_root])
            self.assertTrue(any("overlaps" in e for e in errors))

    def test_staging_outside_repo_and_source_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source_root = Path(tmp) / "mods"
            source_root.mkdir()
            candidate = Path(tmp) / "staging"
            errors = validate.staging_errors(candidate, source_roots=[source_root])
            self.assertEqual(errors, [])


class FreeSpaceTests(unittest.TestCase):
    def test_insufficient_free_space_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch(
                "total_overhaul_mobile.gui.validate.shutil.disk_usage",
                return_value=mock.Mock(free=1024),
            ):
                errors = validate.free_space_errors(
                    Path(tmp), budget_gib=50.0, reserve_gib=10.0
                )
            self.assertTrue(any("insufficient_free_space" in e for e in errors))

    def test_sufficient_free_space_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            huge = 500 * (1024**3)
            with mock.patch(
                "total_overhaul_mobile.gui.validate.shutil.disk_usage",
                return_value=mock.Mock(free=huge),
            ):
                errors = validate.free_space_errors(
                    Path(tmp), budget_gib=50.0, reserve_gib=10.0
                )
            self.assertEqual(errors, [])


class TexconvHashTests(unittest.TestCase):
    def test_wrong_hash_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _write(Path(tmp) / "texconv.exe", "not the real binary")
            errors = validate.texconv_errors(fake)
            self.assertTrue(any("atlas_encoder_mismatch" in e for e in errors))

    def test_matching_hash_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "texconv.exe"
            fake.write_bytes(b"pinned-binary-content")
            pinned = hashlib.sha256(fake.read_bytes()).hexdigest()
            with mock.patch.object(validate, "PINNED_TEXCONV_SHA256", pinned):
                errors = validate.texconv_errors(fake)
            self.assertEqual(errors, [])


class PathShapeTests(unittest.TestCase):
    def test_unicode_and_spaces_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Profil Ñandú 风景 folder"
            errors = validate.workspace_errors(path)
            # Only a possible length warning is acceptable; no rejection for
            # Unicode or spaces themselves.
            self.assertFalse(any("Unicode" in e or "space" in e.lower() for e in errors))

    def test_overlong_path_is_a_warning_not_a_hard_failure(self) -> None:
        # Windows MAX_PATH (260) is a soft limit here: NTFS + the backend's
        # existing long-path handling can exceed it, so this only warns.
        with tempfile.TemporaryDirectory() as tmp:
            long_name = "x" * 240
            path = Path(tmp) / long_name
            warning = validate.path_length_warning(path)
            if len(str(path)) > validate.WINDOWS_MAX_PATH:
                self.assertIsNotNone(warning)
                self.assertIn("MAX_PATH", warning)
            else:
                self.skipTest("temp dir prefix too short to exceed MAX_PATH in this run")


class ClearanceParsingTests(unittest.TestCase):
    def _write_clearance(self, path: Path, **overrides: object) -> Path:
        data = {
            "gate": "G0.5-static",
            "source": "tom audit",
            "items": {"PluginA.esp": "verified", "PluginB.esp": "blocked"},
            "unknowns": ["lua_api: unknown - not scanned"],
            "warnings": ["data_dir_missing: /x"],
            "basis": "static: present + Lua API revision; not runtime verified",
            "generator": "tom audit",
            "source_config_sha256": "a" * 64,
        }
        data.update(overrides)
        _write(path, json.dumps(data))
        return path

    def test_parse_clearance_extracts_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_clearance(Path(tmp) / "clearance.json")
            info = validate.parse_clearance(path)
            self.assertEqual(info.verdict_counts, {"verified": 1, "blocked": 1})
            self.assertEqual(len(info.unknowns), 1)
            self.assertFalse(info.provenance_unknown)

    def test_external_clearance_without_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_clearance(
                Path(tmp) / "clearance.json", generator=None, source_config_sha256=None
            )
            info = validate.parse_clearance(path)
            self.assertTrue(info.provenance_unknown)
            stale = validate.clearance_staleness(info, config=path)
            self.assertIsNone(stale)

    def test_staleness_detects_a_changed_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = _write(Path(tmp) / "openmw.cfg", 'content="A.esp"\n')
            digest = validate.compute_source_config_sha256(config)
            clearance = self._write_clearance(
                Path(tmp) / "clearance.json", source_config_sha256=digest
            )
            info = validate.parse_clearance(clearance)
            self.assertFalse(validate.clearance_staleness(info, config=config))
            config.write_text('content="A.esp"\ncontent="B.esp"\n', encoding="utf-8")
            self.assertTrue(validate.clearance_staleness(info, config=config))


if __name__ == "__main__":
    unittest.main()
