from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pipeline_fixtures import make_fixture, write_config

from packaging.transport import MockAdbTransport
from total_overhaul_mobile.pipeline.build import run_build
from total_overhaul_mobile.pipeline.config import load_config
from total_overhaul_mobile.pipeline.deploy import DeployError, deploy_bundle, plan_deploy


class DeployInterfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        config_path = write_config(self.root / "config.toml", self.fixture)
        self.build = run_build(load_config(config_path))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_plan_reads_the_final_manifest(self) -> None:
        plan = plan_deploy(self.build.bundle_dir)
        self.assertEqual(len(plan.files), self.build.files)
        self.assertEqual(plan.target_root, "/storage/emulated/0/OpenMW")
        self.assertEqual(plan.bytes, self.build.bytes)

    def test_missing_backend_fails_closed(self) -> None:
        with self.assertRaises(DeployError) as caught:
            deploy_bundle(self.build.bundle_dir, serial="EXPLICIT-SERIAL")
        self.assertEqual(caught.exception.code, "transfer_backend_unavailable")

    def test_explicit_mock_transport_receives_exact_files(self) -> None:
        mock_root = self.root / "mock-device"
        transport = MockAdbTransport(
            "EXPLICIT-SERIAL", mock_root, capacity_bytes=64 * 1024 * 1024
        )
        result = deploy_bundle(self.build.bundle_dir, transport=transport)
        self.assertEqual(result["completed"], self.build.files)
        self.assertFalse(result["transfer_verified"])
        self.assertFalse(result["runtime_verified"])
        copied = mock_root / "storage" / "emulated" / "0" / "OpenMW"
        files = [item for item in copied.rglob("*") if item.is_file()]
        self.assertEqual(len(files), self.build.files)


if __name__ == "__main__":
    unittest.main()
