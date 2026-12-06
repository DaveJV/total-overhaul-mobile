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
from transfer_fixtures import (
    FAKE_ADB,
    WIRELESS_ROW,
    WSA_ANDROID_ID,
    WSA_ENDPOINT,
    WSA_KERNEL,
    WSA_PROPS,
    WSA_ROW,
    FakeDevice,
    USB_ROW,
)

from total_overhaul_mobile.cli import main
from total_overhaul_mobile.packaging.deploy import DeployReport
from total_overhaul_mobile.pipeline.build import run_build
from total_overhaul_mobile.pipeline.config import load_config
from total_overhaul_mobile.pipeline.deploy import DeployError, plan_deploy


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

    def device(self, root: Path, *, free_bytes: int = 2 * 1024 * 1024 * 1024, extra=None) -> FakeDevice:
        return FakeDevice.create(
            root,
            rows=(USB_ROW, WIRELESS_ROW),
            dirs=(
                self.plan.game_root,
                self.plan.target_root,
                self.plan.config_root or self.plan.game_root,
            ),
            free_bytes=free_bytes,
            extra=extra,
        )

    def wsa_device(self, root: Path, *, free_bytes: int = 2 * 1024 * 1024 * 1024) -> FakeDevice:
        return FakeDevice.create(
            root,
            rows=(WSA_ROW,),
            dirs=(
                self.plan.game_root,
                self.plan.target_root,
                self.plan.config_root or self.plan.game_root,
            ),
            props=dict(WSA_PROPS),
            free_bytes=free_bytes,
            extra={"android_id": WSA_ANDROID_ID, "uname": WSA_KERNEL},
        )

    def run_cli(
        self, device: FakeDevice, *extra: str, bundle: Path | None = None
    ) -> tuple[int, dict, str]:
        stream = io.StringIO()
        errors = io.StringIO()
        with mock.patch.dict(os.environ, device.environment(), clear=False):
            with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(errors):
                code = main(
                    [
                        "deploy",
                        "--bundle",
                        str(bundle or self.build.bundle_dir),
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

    def test_default_layout_writes_a_sibling_config_and_preserves_launcher_config(self) -> None:
        launcher_config = (
            "/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW/config"
        )
        user_override = b"# user's existing launcher override\ndata=/old\n"
        user_settings = b"[Video]\nresolution x = 3120\n"
        self.assertFalse(
            (self.plan.config_root or "").startswith(self.plan.target_root + "/")
        )
        bundle_config = Path(self.build.bundle_dir) / "config"
        for label, row in (("usb", USB_ROW), ("wireless", WIRELESS_ROW)):
            with self.subTest(route=label):
                device = FakeDevice.create(
                    self.root / f"device-launcher-{label}",
                    rows=(USB_ROW, WIRELESS_ROW),
                    dirs=(self.plan.game_root, launcher_config),
                    files={
                        f"{launcher_config}/openmw.cfg": user_override,
                        f"{launcher_config}/settings.cfg": user_settings,
                    },
                    free_bytes=2 * 1024 * 1024 * 1024,
                )
                code, payload, errors = self.run_cli(
                    device, "--serial", row["serial"], "--apply"
                )
                self.assertEqual(code, 0, errors)
                self.assertTrue(payload["transfer_complete"])
                self.assertEqual(payload["route"], label)
                files = device.files()
                self.assertEqual(
                    files[f"{launcher_config}/openmw.cfg"], user_override
                )
                self.assertEqual(
                    files[f"{launcher_config}/settings.cfg"], user_settings
                )
                self.assertEqual(
                    files[f"{self.plan.config_root}/openmw.cfg"],
                    (bundle_config / "openmw-user-override.cfg").read_bytes(),
                )
                marker = json.loads(
                    files[f"{self.plan.config_root}/.tom-config.json"].decode(
                        "utf-8"
                    )
                )
                self.assertEqual(marker["schema"], "tom-config-1")
                self.assertEqual(marker["state"], "complete")

    def test_repeated_apply_leaves_identical_config_bytes_untouched(self) -> None:
        device = self.device(self.root / "device-repeat")
        first_code, first, first_errors = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(first_code, 0, first_errors)
        config_paths = {
            f"{self.plan.config_root}/openmw.cfg",
            f"{self.plan.config_root}/settings.cfg",
        }
        before = {
            path: data
            for path, data in device.files().items()
            if path in config_paths
        }
        second_code, second, second_errors = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(second_code, 0, second_errors)
        self.assertTrue(second["transfer_complete"])
        after = {
            path: data
            for path, data in device.files().items()
            if path in config_paths
        }
        self.assertEqual(before, after)

    def test_unowned_config_dir_is_refused_before_any_mutation(self) -> None:
        config_root = self.plan.config_root
        self.assertIsNotNone(config_root)
        user_config = b"# unrelated user config\ncontent=Other.esp\n"
        device = FakeDevice.create(
            self.root / "device-unowned",
            rows=(USB_ROW, WIRELESS_ROW),
            dirs=(self.plan.game_root, config_root),
            files={f"{config_root}/openmw.cfg": user_config},
            free_bytes=2 * 1024 * 1024 * 1024,
        )
        code, payload, _ = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["code"], "config_not_owned")
        files = device.files()
        self.assertEqual(files[f"{config_root}/openmw.cfg"], user_config)
        self.assertNotIn(f"{config_root}/.tom-config.json", files)
        self.assertNotIn(f"{self.plan.target_root}/.tom-install.json", files)

    def test_nested_config_root_is_rejected_at_plan_time(self) -> None:
        plan_file = Path(self.build.bundle_dir) / "config" / "config-plan.json"
        document = json.loads(plan_file.read_text(encoding="utf-8"))
        document["override"]["config_dir"] = f"{self.plan.target_root}/config"
        plan_file.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(DeployError) as context:
            plan_deploy(self.build.bundle_dir)
        self.assertEqual(context.exception.code, "config_target_overlap")

    def test_launcher_user_config_root_is_rejected_at_plan_time(self) -> None:
        plan_file = Path(self.build.bundle_dir) / "config" / "config-plan.json"
        document = json.loads(plan_file.read_text(encoding="utf-8"))
        document["override"]["config_dir"] = (
            "/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW/config"
        )
        plan_file.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(DeployError) as context:
            plan_deploy(self.build.bundle_dir)
        self.assertEqual(context.exception.code, "config_root_launcher_owned")

    def test_verify_only_checks_the_tool_owned_config(self) -> None:
        device = self.device(self.root / "device-verify-config")
        code, payload, errors = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(code, 0, errors)
        code, payload, errors = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--verify-only"
        )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["transfer_complete"])
        state = device.load()
        path = f"{self.plan.config_root}/settings.cfg"
        tampered = b"[Video]\nresolution x = 1\n"
        state["files"][path] = {"data": tampered.hex(), "size": len(tampered)}
        device.save(state)
        code, payload, _ = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--verify-only"
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["code"], "critical_hash_mismatch")

    def test_modified_owned_config_fails_closed_then_backs_up_and_replaces(self) -> None:
        device = self.device(self.root / "device-modified-config")
        code, _, errors = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(code, 0, errors)
        state = device.load()
        path = f"{self.plan.config_root}/settings.cfg"
        tampered = b"[Video]\nresolution x = 999\n"
        state["files"][path] = {"data": tampered.hex(), "size": len(tampered)}
        device.save(state)
        code, payload, _ = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["code"], "config_modified")
        self.assertEqual(device.files()[path], tampered)
        with mock.patch("builtins.input", return_value="yes"):
            code, payload, errors = self.run_cli(
                device,
                "--serial",
                USB_ROW["serial"],
                "--apply",
                "--replace-recognized",
            )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["transfer_complete"])
        bundle_config = Path(self.build.bundle_dir) / "config" / "settings.cfg"
        self.assertEqual(device.files()[path], bundle_config.read_bytes())
        backups = [
            candidate
            for candidate in (Path(self.build.bundle_dir) / "backup").rglob(
                "settings.cfg"
            )
            if candidate.parent.name == "settings"
        ]
        self.assertTrue(backups)
        self.assertTrue(any(candidate.read_bytes() == tampered for candidate in backups))

    def test_transport_error_is_reported_as_json_without_a_traceback(self) -> None:
        device = FakeDevice.create(
            self.root / "device-transport-failure",
            rows=(USB_ROW, WIRELESS_ROW),
            dirs=(self.plan.game_root,),
            free_bytes=2 * 1024 * 1024 * 1024,
            extra={"shell_fail_after": 18},
        )
        code, payload, errors = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["code"], "transfer_refused")
        self.assertIn("device offline", payload["error"])
        self.assertNotIn("Traceback", errors)
        self.assertNotIn("UNCAUGHT", errors)

    def test_deploy_bundle_wraps_transport_errors(self) -> None:
        from total_overhaul_mobile.packaging.transport import TransportError
        from total_overhaul_mobile.pipeline import deploy as deploy_module

        with mock.patch.object(
            deploy_module, "run_deploy", side_effect=TransportError("push failed")
        ):
            with self.assertRaises(DeployError) as context:
                deploy_module.deploy_bundle(
                    self.build.bundle_dir,
                    serial=USB_ROW["serial"],
                    adb_command=(sys.executable, str(FAKE_ADB)),
                )
        self.assertEqual(context.exception.code, "transfer_refused")

    def test_cancelled_deploy_exits_nonzero(self) -> None:
        device = self.device(self.root / "device-cancelled")
        report = DeployReport(
            transfer_complete=False,
            cancelled=True,
            target=self.plan.target_root,
            game_root=self.plan.game_root,
            config_root=self.plan.config_root or "",
        )
        with mock.patch(
            "total_overhaul_mobile.cli.deploy_bundle", return_value=report
        ):
            code, payload, _ = self.run_cli(
                device,
                "--serial",
                USB_ROW["serial"],
                "--apply",
            )
        self.assertEqual(code, 1)
        self.assertTrue(payload["cancelled"])

    def test_configured_transport_is_enforced_against_the_selected_route(self) -> None:
        config_path = write_config(
            self.root / "wireless.toml", self.fixture, transport="wireless"
        )
        device = self.device(self.root / "device-transport-policy")
        code, payload, _ = self.run_cli(
            device,
            "--config",
            str(config_path),
            "--serial",
            USB_ROW["serial"],
            "--apply",
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["code"], "transport_mismatch")
        self.assertEqual(device.files(), {})

    def test_replace_recognized_confirms_through_the_root_cli(self) -> None:
        device = self.device(self.root / "device-replace")
        code, _, errors = self.run_cli(
            device, "--serial", USB_ROW["serial"], "--apply"
        )
        self.assertEqual(code, 0, errors)

        second = make_fixture(self.root / "second")
        (second["mod"] / "mod.esp").write_text("changed" * 5, encoding="utf-8")
        second_build = run_build(
            load_config(
                write_config(
                    second["root"] / "config.toml",
                    second,
                    target_root=self.plan.target_root,
                )
            )
        )
        code, payload, _ = self.run_cli(
            device,
            "--serial",
            USB_ROW["serial"],
            "--apply",
            bundle=second_build.bundle_dir,
        )
        self.assertEqual(code, 2)
        self.assertIn(
            payload["code"], {"config_recognized", "recognized_installation"}
        )
        with mock.patch("builtins.input", return_value="yes"):
            code, payload, errors = self.run_cli(
                device,
                "--serial",
                USB_ROW["serial"],
                "--apply",
                "--replace-recognized",
                bundle=second_build.bundle_dir,
            )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["transfer_complete"])
        self.assertEqual(
            json.loads(
                device.files()[f"{self.plan.target_root}/.tom-install.json"]
            )["payload_digest"],
            second_build.payload_digest,
        )

    def test_wsa_flag_refuses_a_non_loopback_selection(self) -> None:
        device = self.device(self.root / "device-wsa-endpoint")
        for serial in (USB_ROW["serial"], WIRELESS_ROW["serial"]):
            with self.subTest(serial=serial):
                code, payload, _ = self.run_cli(
                    device,
                    "--serial",
                    serial,
                    "--wsa-test-identity",
                    "--dry-run",
                )
                self.assertEqual(code, 2)
                self.assertEqual(payload["code"], "wsa_endpoint_required")
        self.assertEqual(device.files(), {})

    def test_wsa_flag_applies_and_verifies_through_the_public_cli(self) -> None:
        device = self.wsa_device(self.root / "device-wsa")
        code, payload, _ = self.run_cli(
            device, "--serial", WSA_ENDPOINT, "--dry-run"
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["code"], "identity_serialno_unreadable")

        code, payload, errors = self.run_cli(
            device,
            "--serial",
            WSA_ENDPOINT,
            "--wsa-test-identity",
            "--apply",
        )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["transfer_complete"])
        self.assertTrue(payload["identity"]["serialno"].startswith("wsa-test:"))
        self.assertNotIn(WSA_ANDROID_ID, json.dumps(payload))

        code, payload, errors = self.run_cli(
            device,
            "--serial",
            WSA_ENDPOINT,
            "--wsa-test-identity",
            "--verify-only",
        )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["transfer_complete"])
        self.assertEqual(payload["files_pushed"], 0)

        state = device.load()
        state["rows"][0]["transport_id"] = "8"
        device.save(state)
        code, payload, errors = self.run_cli(
            device,
            "--serial",
            WSA_ENDPOINT,
            "--wsa-test-identity",
            "--verify-only",
        )
        self.assertEqual(code, 0, errors)
        self.assertTrue(payload["transfer_complete"])

        device.update(android_id="0123456789abcdef")
        before = dict(device.files())
        code, payload, _ = self.run_cli(
            device,
            "--serial",
            WSA_ENDPOINT,
            "--wsa-test-identity",
            "--verify-only",
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["code"], "identity_mismatch")
        self.assertEqual(device.files(), before)


if __name__ == "__main__":
    unittest.main()
