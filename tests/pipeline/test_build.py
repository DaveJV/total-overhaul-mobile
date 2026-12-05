from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline_fixtures import make_fixture, write_config, write_oversized_fixture

from total_overhaul_mobile.pipeline.build import BuildError, run_build
from total_overhaul_mobile.pipeline.config import load_config
from total_overhaul_mobile.pipeline.manifest import ManifestError, FinalRow, verify_payload
from total_overhaul_mobile.pipeline.util import sha256_file


def read_rows(path: Path) -> list[FinalRow]:
    rows: list[FinalRow] = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                rows.append(FinalRow(**json.loads(line)))
    return rows


class BuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        self.config_path = write_config(self.root / "config.toml", self.fixture)
        self.config = load_config(self.config_path)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_build_only_end_to_end_without_adb(self) -> None:
        result = run_build(self.config)
        self.assertEqual(result.files, 5)
        self.assertTrue(result.payload_digest)
        self.assertTrue(result.final_manifest.is_file())
        self.assertTrue(result.bundle_dir.is_dir())
        manual = json.loads(
            (result.bundle_dir / "manual-transfer.json").read_text(encoding="utf-8")
        )
        self.assertFalse(manual["transfer"]["performed"])
        self.assertFalse(manual["verification"]["runtime_verified"])
        rows = read_rows(result.final_manifest)
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(row.sha256 for row in rows))
        self.assertTrue(all(row.asset_id for row in rows))
        verify_payload(result.payload_root, rows)
        for stage in (
            "inventory",
            "mobile-config",
            "texture-plan",
            "atlas",
            "textures",
            "assemble",
            "bundle",
        ):
            self.assertIn(stage, result.stages)
            self.assertFalse(result.stages[stage]["resumed"])

    def test_build_only_works_without_adb_or_a_serial(self) -> None:
        config_path = write_config(
            self.root / "adbless.toml",
            self.fixture,
            staging=self.root / "out-adbless",
        )
        with mock.patch.dict(
            os.environ,
            {"PATH": "", "ANDROID_SERIAL": "must-be-ignored"},
            clear=False,
        ):
            result = run_build(load_config(config_path))
        self.assertEqual(result.files, 5)
        self.assertTrue(result.payload_digest)
        manual = json.loads(
            (result.bundle_dir / "manual-transfer.json").read_text(encoding="utf-8")
        )
        self.assertFalse(manual["transfer"]["performed"])

    def test_two_clean_builds_have_the_same_payload_digest(self) -> None:
        first = run_build(self.config)
        second_staging = self.root / "out-second"
        second_config_path = write_config(
            self.root / "config-second.toml", self.fixture, staging=second_staging
        )
        second = run_build(load_config(second_config_path))
        self.assertEqual(first.payload_digest, second.payload_digest)

    def test_resume_skips_every_completed_stage(self) -> None:
        first = run_build(self.config)
        second = run_build(self.config)
        self.assertEqual(first.payload_digest, second.payload_digest)
        self.assertTrue(all(info["resumed"] for info in second.stages.values()))

    def test_interrupted_assembly_resumes_to_the_same_digest(self) -> None:
        clean = run_build(self.config)
        staging = self.root / "out-interrupted"
        config_path = write_config(self.root / "interrupted.toml", self.fixture, staging=staging)
        config = load_config(config_path)
        with self.assertRaises(BuildError) as caught:
            run_build(config, fail_after=1)
        self.assertEqual(caught.exception.code, "assembly_failed")
        resumed = run_build(config)
        self.assertEqual(clean.payload_digest, resumed.payload_digest)
        # The assemble stage reruns because its record was partial, but its
        # own state resumes the already completed files.
        summary = json.loads(
            (Path(resumed.stages["assemble"]["directory"]) / "assembly-summary.json")
            .read_text(encoding="utf-8")
        )
        self.assertGreater(summary["skipped_resumed"], 0)
        self.assertTrue(resumed.stages["textures"]["resumed"])

    def test_changing_the_preset_invalidates_downstream_stage_directories(self) -> None:
        first = run_build(self.config, through="textures")
        first_texture_dir = Path(first.stages["textures"]["directory"])
        first_marker = next((first_texture_dir / "staging").rglob("*.dds"))
        before = sha256_file(first_marker)

        text = self.config_path.read_text(encoding="utf-8").replace(
            'preset = "balanced"', 'preset = "quality"'
        )
        self.config_path.write_text(text, encoding="utf-8")
        second = run_build(load_config(self.config_path), through="textures")
        self.assertNotEqual(
            first.stages["mobile-config"]["key"],
            second.stages["mobile-config"]["key"],
        )
        self.assertNotEqual(
            first.stages["textures"]["key"], second.stages["textures"]["key"]
        )
        self.assertNotEqual(
            first.stages["textures"]["directory"],
            second.stages["textures"]["directory"],
        )
        self.assertEqual(before, sha256_file(first_marker))

    def test_payload_extra_file_fails_exact_verification(self) -> None:
        result = run_build(self.config)
        rows = read_rows(result.final_manifest)
        extra = result.payload_root / "unexpected.bin"
        extra.write_bytes(b"x")
        with self.assertRaises(ManifestError) as caught:
            verify_payload(result.payload_root, rows)
        self.assertEqual(caught.exception.code, "payload_extra_files")

    def test_touching_a_source_after_inventory_blocks(self) -> None:
        run_build(self.config, through="inventory")
        import time

        source = self.fixture["data_files"] / "Textures" / "ground.dds"
        original = source.read_bytes()
        time.sleep(0.02)
        source.write_bytes(original)
        with self.assertRaises(BuildError) as caught:
            run_build(self.config, through="textures")
        self.assertEqual(caught.exception.code, "source_changed_since_inventory")

    def test_missing_compatibility_clearance_fails_clearly(self) -> None:
        text = self.config_path.read_text(encoding="utf-8")
        text = "\n".join(
            line for line in text.splitlines() if "compatibility" not in line
        )
        self.config_path.write_text(text + "\n", encoding="utf-8")
        with self.assertRaises(BuildError) as caught:
            run_build(load_config(self.config_path), through="assemble")
        self.assertEqual(caught.exception.code, "compatibility_clearance_missing")


class AtlasBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = write_oversized_fixture(self.root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_missing_encoder_is_a_clear_dependency_error(self) -> None:
        config_path = write_config(self.root / "config.toml", self.fixture)
        with self.assertRaises(BuildError) as caught:
            run_build(load_config(config_path), through="atlas")
        self.assertEqual(caught.exception.code, "atlas_encoder_missing")

    def test_keep_original_is_explicit_and_records_the_limitation(self) -> None:
        config_path = write_config(
            self.root / "config.toml", self.fixture, atlas_policy="keep-original"
        )
        result = run_build(load_config(config_path))
        self.assertEqual(result.files, 6)
        joined = " ".join(result.limitations)
        self.assertIn("not reference-equivalent", joined)
        atlas_dir = Path(result.stages["atlas"]["directory"])
        atlas = json.loads((atlas_dir / "atlas.json").read_text(encoding="utf-8"))
        self.assertEqual(atlas["status"], "kept_original")
        self.assertFalse(atlas["applied"])
        oversized = self.fixture["oversized"]
        payload_copy = result.payload_root / "mod-0000" / "Textures" / oversized.name
        self.assertEqual(sha256_file(payload_copy), sha256_file(oversized))


if __name__ == "__main__":
    unittest.main()
