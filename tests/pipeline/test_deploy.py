from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PACKAGING_TESTS = Path(__file__).resolve().parents[1] / "packaging"
sys.path.insert(0, str(PACKAGING_TESTS))

from pipeline_fixtures import make_fixture, write_config
from transfer_fixtures import FAKE_ADB, WIRELESS_ROW, USB_ROW, FakeDevice

from total_overhaul_mobile.cli import main
from total_overhaul_mobile.pipeline.build import run_build
from total_overhaul_mobile.pipeline.config import load_config
from total_overhaul_mobile.pipeline.deploy import plan_deploy


class DeployInterfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        config_path = write_config(self.root / "config.toml", self.fixture)
        self.build = run_build(load_config(config_path))
        self.plan = plan_deploy(self.build.bundle_dir)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def device(self, root: Path, *, free_bytes: int = 2 * 1024 * 1024 * 1024) -> FakeDevice:
        return FakeDevice.create(
            root,
            rows=(USB_ROW, WIRELESS_ROW),
            dirs=(
                self.plan.game_root,
                self.plan.target_root,
                self.plan.config_root or self.plan.game_root,
            ),
            free_bytes=free_bytes,
        )

    def run_cli(self, device: FakeDevice, *extra: str) -> tuple[int, dict, str]:
        stream = io.StringIO()
        errors = io.StringIO()
        with mock.patch.dict(os.environ, device.environment(), clear=False):
            with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(errors):
                code = main(
                    [
                        "deploy",
                        "--bundle",
                        str(self.build.bundle_dir),
                        "--adb",
                        sys.executable,
                        str(FAKE_ADB),
                        "--json",
                        *extra,
                    ]
                )
        payload = json.loads(stream.getvalue())
        return code, payload, errors.getvalue()

    def test_plan_reads_the_final_manifest_and_config_paths(self) -> None:
        self.assertEqual(len(self.plan.files), self.build.files)
        self.assertEqual(self.plan.target_root, "/storage/emulated/0/OpenMW")
        self.assertEqual(self.plan.game_root, "/storage/emulated/0")
        self.assertEqual(self.plan.bytes, self.build.bytes)
        self.assertEqual(self.plan.final_manifest.name, "final-manifest.jsonl")
        self.assertIsNotNone(self.plan.config_root)
        self.assertTrue(
            any(
                item.remote_path.endswith("/openmw.cfg")
                for item in self.plan.config_files
            )
        )

    def test_local_plan_does_not_contact_a_device(self) -> None:
        device = self.device(self.root / "device")
        code, payload, _ = self.run_cli(device)
        self.assertEqual(code, 0)
        self.assertFalse(payload["transfer_performed"])
        self.assertEqual(device.calls(), [])

    def test_usb_and_wireless_use_the_same_backend(self) -> None:
        for label, row in (("usb", USB_ROW), ("wireless", WIRELESS_ROW)):
            with self.subTest(route=label):
                device = self.device(self.root / f"device-{label}")
                code, payload, errors = self.run_cli(
                    device,
                    "--serial",
                    row["serial"],
                    "--apply",
                )
                self.assertEqual(code, 0, errors)
                self.assertTrue(payload["transfer_complete"])
                self.assertEqual(payload["verification_achieved"], "sizes")
                self.assertFalse(payload["runtime_verified"])
                self.assertEqual(payload["route"], label)
                self.assertEqual(payload["files_pushed"], self.build.files)
                marker = f"{self.plan.target_root}/.tom-install.json"
                self.assertIn(marker, device.files())
                for item in self.plan.config_files:
                    self.assertIn(item.remote_path, device.files())
                    self.assertEqual(
                        device.files()[item.remote_path], item.local_path.read_bytes()
                    )
                self.assertEqual(json.loads(device.files()[marker])["state"], "complete")
                self.assertEqual(
                    len(
                        [
                            path
                            for path in device.files()
                            if path.startswith(self.plan.target_root + "/")
                            and not path.endswith(".tom-install.json")
                        ]
                    ),
                    self.build.files,
                )

    def test_dry_run_contacts_the_device_but_writes_nothing(self) -> None:
        device = self.device(self.root / "device-dry")
        code, payload, errors = self.run_cli(
            device,
            "--serial",
            USB_ROW["serial"],
            "--dry-run",
        )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["dry_run"])
        self.assertFalse(payload["transfer_complete"])
        self.assertEqual(device.files(), {})

    def test_full_verification_is_opt_in_and_uses_device_hashes(self) -> None:
        device = self.device(self.root / "device-full")
        code, payload, errors = self.run_cli(
            device,
            "--serial",
            USB_ROW["serial"],
            "--verification",
            "full",
            "--apply",
        )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["transfer_complete"])
        self.assertEqual(payload["verification_achieved"], "full")
        hashes = [
            call
            for call in device.calls()
            if "sha256sum" in json.dumps(call)
        ]
        self.assertTrue(hashes)

    def test_missing_serial_fails_closed(self) -> None:
        device = self.device(self.root / "device-noserial")
        code, payload, _ = self.run_cli(device, "--apply")
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "error")
        self.assertEqual(device.files(), {})


if __name__ == "__main__":
    unittest.main()
