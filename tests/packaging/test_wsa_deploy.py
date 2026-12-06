"""Fake-adb coverage for the opt-in WSA test identity.

These tests never contact a real device.  They prove that the WSA path is only
reachable through the exact loopback endpoint with verified guest evidence, and
that a changed guest id cannot resume or replace an earlier install.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from transfer_fixtures import (
    CONFIG_ROOT,
    GAME_ROOT,
    PROPS,
    TARGET_ROOT,
    USB_ROW,
    WIRELESS_ROW,
    FakeDevice,
    WSA_ANDROID_ID,
    WSA_ENDPOINT,
    WSA_KERNEL,
    WSA_PROPS,
    WSA_ROW,
    sample_files,
    write_final_manifest,
    write_payload,
)

from total_overhaul_mobile.packaging.deploy import DeploySettings, run_deploy
from total_overhaul_mobile.packaging.devices import DeviceError
from total_overhaul_mobile.packaging.transferplan import load_transfer_plan
from total_overhaul_mobile.packaging.transport import TransferRefused


class WsaDeployHarness:
    def __init__(
        self,
        root: Path,
        *,
        rows=(WSA_ROW,),
        props=None,
        android_id: str = WSA_ANDROID_ID,
        uname: str = WSA_KERNEL,
    ) -> None:
        self.root = root
        self.files = sample_files(2)
        self.payload = root / "payload"
        write_payload(self.payload, self.files)
        self.manifest = write_final_manifest(root / "final-manifest.jsonl", self.files)
        self.plan = load_transfer_plan(self.manifest, self.payload)
        self.device = FakeDevice.create(
            root / "device",
            rows=rows,
            dirs=(GAME_ROOT, TARGET_ROOT, CONFIG_ROOT),
            props=dict(WSA_PROPS if props is None else props),
            extra={"android_id": android_id, "uname": uname},
        )

    def settings(self, *, serial: str = WSA_ENDPOINT, wsa: bool = True) -> DeploySettings:
        return DeploySettings(
            final_manifest=self.manifest,
            payload_root=self.payload,
            game_root=GAME_ROOT,
            target_root=TARGET_ROOT,
            serial=serial,
            artifact_root=self.root / "artifacts",
            adb_command=self.device.command,
            env=self.device.environment(),
            wsa_test_identity=wsa,
        )


class WsaDeployTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_apply_and_reconnect_verify_use_the_same_scoped_identity(self) -> None:
        harness = WsaDeployHarness(self.root / "case")
        report = run_deploy(harness.settings())
        self.assertTrue(report.transfer_complete)
        self.assertEqual(report.files_pushed, len(harness.files))
        self.assertTrue(report.identity["serialno"].startswith("wsa-test:"))
        self.assertNotIn(WSA_ANDROID_ID, json.dumps(report.to_json()))

        state = harness.device.load()
        state["rows"][0]["transport_id"] = "8"
        harness.device.save(state)
        verified = run_deploy(
            DeploySettings(
                **{
                    **harness.settings().__dict__,
                    "verify_only": True,
                }
            )
        )
        self.assertTrue(verified.transfer_complete)
        self.assertEqual(verified.files_pushed, 0)
        self.assertEqual(verified.identity["digest"], report.identity["digest"])

    def test_changed_guest_id_cannot_resume_the_previous_install(self) -> None:
        harness = WsaDeployHarness(self.root / "changed")
        run_deploy(harness.settings())
        before = dict(harness.device.files())

        harness.device.update(android_id="0123456789abcdef")
        for verify_only in (False, True):
            with self.subTest(verify_only=verify_only):
                with self.assertRaises(TransferRefused) as context:
                    run_deploy(
                        DeploySettings(
                            **{
                                **harness.settings().__dict__,
                                "verify_only": verify_only,
                            }
                        )
                    )
                self.assertEqual(context.exception.code, "identity_mismatch")
                self.assertEqual(harness.device.files(), before)
        self.assertEqual(before, harness.device.files())

    def test_opt_in_is_required_for_an_empty_serialno(self) -> None:
        harness = WsaDeployHarness(self.root / "opt-in")
        with self.assertRaises(DeviceError) as context:
            run_deploy(harness.settings(wsa=False))
        self.assertEqual(context.exception.code, "identity_serialno_unreadable")
        self.assertEqual(harness.device.files(), {})

    def test_remote_and_usb_endpoints_are_refused(self) -> None:
        harness = WsaDeployHarness(
            self.root / "endpoints", rows=(WSA_ROW, WIRELESS_ROW, USB_ROW)
        )
        for serial in (WIRELESS_ROW["serial"], USB_ROW["serial"]):
            with self.subTest(serial=serial):
                with self.assertRaises(TransferRefused) as context:
                    run_deploy(harness.settings(serial=serial))
                self.assertEqual(context.exception.code, "wsa_endpoint_required")
        self.assertEqual(harness.device.files(), {})

    def test_non_wsa_guest_on_the_loopback_endpoint_is_refused(self) -> None:
        harness = WsaDeployHarness(
            self.root / "non-wsa", props=PROPS
        )
        with self.assertRaises(DeviceError) as context:
            run_deploy(harness.settings())
        self.assertEqual(context.exception.code, "wsa_identity_host_mismatch")
        self.assertEqual(harness.device.files(), {})

    def test_blank_guest_id_is_refused(self) -> None:
        harness = WsaDeployHarness(self.root / "blank", android_id="")
        with self.assertRaises(DeviceError) as context:
            run_deploy(harness.settings())
        self.assertEqual(context.exception.code, "wsa_identity_id_unreadable")
        self.assertEqual(harness.device.files(), {})

    def test_non_wsa_kernel_is_refused(self) -> None:
        harness = WsaDeployHarness(
            self.root / "kernel", uname="6.1.0-synthetic"
        )
        with self.assertRaises(DeviceError) as context:
            run_deploy(harness.settings())
        self.assertEqual(context.exception.code, "wsa_identity_kernel_mismatch")
        self.assertEqual(harness.device.files(), {})


if __name__ == "__main__":
    unittest.main()
