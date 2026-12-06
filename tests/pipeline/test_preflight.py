from __future__ import annotations

import json
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import total_overhaul_mobile.pipeline.preflight as preflight_module
from pipeline_fixtures import make_fixture, write_config

from total_overhaul_mobile.pipeline.build import BuildError
from total_overhaul_mobile.pipeline.config import load_config
from total_overhaul_mobile.pipeline.preflight import preflight


class PreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        self.config_path = write_config(
            self.root / "config.toml",
            self.fixture,
            atlas_policy="keep-original",
        )
        self.config = load_config(
            self.config_path,
            {"build.budget_gib": 0.001, "build.local_reserve_gib": 0.001},
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _codes(self, result) -> dict[str, str]:
        return {check.check: check.code for check in result.checks}

    def test_ok_path_reports_every_check_and_writes_nothing(self) -> None:
        staging = Path(str(self.config.get("output.staging")))
        self.assertFalse(staging.exists())
        result = preflight(self.config)
        self.assertTrue(result.ok, result)
        self.assertEqual(
            [check.check for check in result.checks],
            [
                "source_config",
                "compatibility_clearance",
                "output_staging",
                "free_space",
                "atlas_encoder",
            ],
        )
        self.assertTrue(all(check.ok for check in result.checks))
        self.assertFalse(staging.exists())

    def test_missing_source_config(self) -> None:
        config = load_config(
            self.config_path,
            {
                "source.config": str(self.root / "missing" / "openmw.cfg"),
                "build.budget_gib": 0.001,
                "build.local_reserve_gib": 0.001,
            },
        )
        result = preflight(config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["source_config"], "source_config_missing"
        )

    def test_unparseable_source_config(self) -> None:
        bad = self.root / "bad"
        bad.mkdir()
        (bad / "openmw.cfg").write_text("garbage without an equals sign\n", encoding="utf-8")
        config = load_config(
            self.config_path,
            {
                "source.config": str(bad),
                "build.budget_gib": 0.001,
                "build.local_reserve_gib": 0.001,
            },
        )
        result = preflight(config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["source_config"], "source_config_invalid"
        )

    def test_staging_inside_the_repository(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        config = load_config(
            self.config_path,
            {
                "output.staging": str(repo_root / "preflight-staging"),
                "build.budget_gib": 0.001,
                "build.local_reserve_gib": 0.001,
            },
        )
        result = preflight(config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["output_staging"], "output_inside_repository"
        )

    def test_staging_inside_the_source_tree(self) -> None:
        config = load_config(
            self.config_path,
            {
                "output.staging": str(self.fixture["data_files"] / "stage"),
                "build.budget_gib": 0.001,
                "build.local_reserve_gib": 0.001,
            },
        )
        result = preflight(config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["output_staging"], "output_unwritable"
        )
        detail = next(
            check.detail
            for check in result.checks
            if check.check == "output_staging"
        )
        self.assertIn("source tree", detail)

    def test_insufficient_free_space(self) -> None:
        with mock.patch.object(
            preflight_module.shutil,
            "disk_usage",
            return_value=types.SimpleNamespace(free=1),
        ):
            result = preflight(self.config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["free_space"], "insufficient_free_space"
        )

    def test_missing_encoder_when_pinned(self) -> None:
        config = load_config(
            self.config_path,
            {
                "build.atlas_policy": "pinned-required",
                "build.budget_gib": 0.001,
                "build.local_reserve_gib": 0.001,
            },
        )
        result = preflight(config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["atlas_encoder"], "atlas_encoder_missing"
        )

    def test_wrong_encoder_hash(self) -> None:
        encoder = self.root / "texconv.exe"
        encoder.write_bytes(b"not the pinned binary")
        config = load_config(
            self.config_path,
            {
                "build.atlas_policy": "pinned-required",
                "build.encoder": str(encoder),
                "build.budget_gib": 0.001,
                "build.local_reserve_gib": 0.001,
            },
        )
        result = preflight(config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["atlas_encoder"], "atlas_encoder_mismatch"
        )

    def test_stale_clearance_digest(self) -> None:
        document = json.loads(
            self.fixture["compatibility"].read_text(encoding="utf-8")
        )
        document["source_config_sha256"] = "0" * 64
        self.fixture["compatibility"].write_text(
            json.dumps(document), encoding="utf-8"
        )
        result = preflight(self.config)
        self.assertFalse(result.ok)
        self.assertEqual(
            self._codes(result)["compatibility_clearance"],
            "compatibility_clearance_invalid",
        )

    def test_clearance_without_a_digest_is_accepted_with_a_warning(self) -> None:
        result = preflight(self.config)
        self.assertTrue(result.ok, result)
        self.assertTrue(
            any("source_config_sha256" in warning for warning in result.warnings)
        )

    def test_cancel_raises_cancelled(self) -> None:
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(BuildError) as caught:
            preflight(self.config, cancel=cancel)
        self.assertEqual(caught.exception.code, "cancelled")


if __name__ == "__main__":
    unittest.main()
