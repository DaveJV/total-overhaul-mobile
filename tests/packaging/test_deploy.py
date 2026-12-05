from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from transfer_fixtures import (
    CONFIG_ROOT,
    GAME_ROOT,
    TARGET_ROOT,
    WIRELESS_ROW,
    USB_ROW,
    FakeDevice,
    aux_config,
    identity_for,
    sample_files,
    write_final_manifest,
    write_payload,
)

from total_overhaul_mobile.packaging.adb import host_argv_length
from total_overhaul_mobile.packaging.deploy import DeployReport, DeploySettings, journal_path, run_deploy
from total_overhaul_mobile.packaging.transferplan import load_transfer_plan
from total_overhaul_mobile.packaging.transport import TransportError, TransferRefused


class Harness:
    def __init__(
        self,
        root: Path,
        files: dict[str, bytes],
        *,
        rows=(USB_ROW, WIRELESS_ROW),
        free_bytes: int = 1024 * 1024 * 1024,
        dirs=(GAME_ROOT, TARGET_ROOT, CONFIG_ROOT),
        props=None,
    ) -> None:
        self.root = root
        self.files = dict(files)
        self.payload = root / "payload"
        write_payload(self.payload, files)
        self.manifest = write_final_manifest(root / "final-manifest.jsonl", files)
        self.plan = load_transfer_plan(self.manifest, self.payload)
        self.device = FakeDevice.create(
            root / "device",
            rows=rows,
            dirs=dirs,
            free_bytes=free_bytes,
            props=props,
        )
        self.artifacts = root / "artifacts"

    def deploy(
        self,
        *,
        serial: str = "R5CT1234ABC",
        verification: str = "sizes",
        reserve_bytes: int = 0,
        replace_recognized: bool = False,
        confirm=None,
        config_files=(),
        config_root: str | None = None,
        dry_run: bool = False,
        verify_only: bool = False,
        cancel: threading.Event | None = None,
        progress=None,
        files_per_batch: int = 256,
        bytes_per_batch: int = 64 * 1024 * 1024,
        env: dict[str, str] | None = None,
    ) -> DeployReport:
        settings = DeploySettings(
            final_manifest=self.manifest,
            payload_root=self.payload,
            game_root=GAME_ROOT,
            target_root=TARGET_ROOT,
            serial=serial,
            artifact_root=self.artifacts,
            adb_command=self.device.command,
            verification=verification,
            reserve_bytes=reserve_bytes,
            replace_recognized=replace_recognized,
            config_root=config_root,
            config_files=config_files,
            dry_run=dry_run,
            verify_only=verify_only,
            files_per_batch=files_per_batch,
            bytes_per_batch=bytes_per_batch,
            cancel=cancel,
            progress=progress,
            confirm=confirm,
            env=self.device.environment(),
        )
        return run_deploy(settings)

    def device_files(self) -> dict[str, bytes]:
        return self.device.files()

    def tamper(self, remote: str, data: bytes) -> None:
        state = self.device.load()
        state["files"][remote] = {"data": data.hex(), "size": len(data)}
        self.device.save(state)

    def remove(self, remote: str) -> None:
        state = self.device.load()
        state["files"].pop(remote, None)
        self.device.save(state)

    def marker(self) -> dict:
        return json.loads(
            self.device_files()[f"{TARGET_ROOT}/.tom-install.json"].decode("utf-8")
        )


class DeployTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def harness(self, files=None, **kwargs) -> Harness:
        return Harness(
            self.root, sample_files(3) if files is None else files, **kwargs
        )

    def test_sizes_deploy_completes_without_full_hash(self) -> None:
        harness = self.harness()
        report = harness.deploy()
        self.assertTrue(report.transfer_complete)
        self.assertEqual(report.verification_achieved, "sizes")
        self.assertFalse(report.runtime_verified)
        self.assertEqual(report.files_pushed, len(harness.files))
        self.assertGreater(report.batches_verified, 0)
        marker = harness.marker()
        self.assertEqual(marker["schema"], "tom-install-1")
        self.assertEqual(marker["state"], "complete")
        self.assertEqual(marker["payload_digest"], harness.plan.payload_digest)
        self.assertEqual(marker["identity_digest"], identity_for().digest)
        device_files = harness.device_files()
        for relative, data in harness.files.items():
            self.assertEqual(device_files[f"{TARGET_ROOT}/{relative}"], data)
        scripts = [call.get("script", "") for call in harness.device.calls()]
        hash_calls = [
            script
            for script in scripts
            if "sha256sum" in script and script != "sha256sum"
        ]
        self.assertEqual(hash_calls, [])
        journal = json.loads(Path(report.journal).read_text(encoding="utf-8"))
        self.assertEqual(journal["schema"], "transfer-journal-1")
        self.assertTrue(all(batch["state"] == "verified" for batch in journal["batches"].values()))

    def test_full_verification_uses_device_hashes_only(self) -> None:
        harness = self.harness()
        report = harness.deploy(verification="full")
        self.assertTrue(report.transfer_complete)
        self.assertEqual(report.verification_achieved, "full")
        calls = [call for call in harness.device.calls() if call.get("script")]
        hash_calls = [
            call
            for call in calls
            if "sha256sum" in call["script"] and call["script"] != "sha256sum"
        ]
        self.assertTrue(hash_calls)
        for call in hash_calls:
            self.assertTrue(call["script"].startswith("xargs -0"))
            self.assertGreater(call["stdin_bytes"], 0)

    def test_critical_config_is_hashed_and_pulled_at_sizes_level(self) -> None:
        files = {
            "Data Files/openmw.cfg": b"content=Morrowind.esm\n",
            "Data Files/data.bin": b"payload",
        }
        harness = self.harness(files)
        config = aux_config(self.root, "openmw.cfg")
        report = harness.deploy(config_files=[config], config_root=CONFIG_ROOT)
        self.assertTrue(report.transfer_complete)
        scripts = [call.get("script", "") for call in harness.device.calls()]
        self.assertTrue(
            any(
                "sha256sum" in script and script != "sha256sum" for script in scripts
            )
        )
        self.assertIn(
            f"{CONFIG_ROOT}/openmw.cfg", harness.device_files()
        )
        pulled = harness.artifacts / "verify" / "config" / "openmw.cfg"
        self.assertTrue(pulled.is_file())
        self.assertEqual(pulled.read_bytes(), config.local_path.read_bytes())
        critical = {item["target_relative"]: item for item in report.critical_files}
        self.assertIn("Data Files/openmw.cfg", critical)
        self.assertIn(f"{CONFIG_ROOT}/openmw.cfg", critical)
        self.assertTrue(all(item["verified"] for item in critical.values()))

    def test_verify_only_detects_missing_extra_and_size(self) -> None:
        harness = self.harness()
        harness.deploy()
        harness.remove(f"{TARGET_ROOT}/Data Files/file000.bin")
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(verify_only=True)
        self.assertEqual(context.exception.code, "verification_missing")

        harness = self.harness()
        harness.deploy()
        harness.tamper(f"{TARGET_ROOT}/unplanned.bin", b"x")
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(verify_only=True)
        self.assertEqual(context.exception.code, "verification_extra")

        harness = self.harness()
        harness.deploy()
        harness.tamper(f"{TARGET_ROOT}/Data Files/file000.bin", b"short")
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(verify_only=True)
        self.assertEqual(context.exception.code, "verification_size")

    def test_same_size_corruption_passes_sizes_and_fails_full(self) -> None:
        harness = self.harness()
        harness.deploy()
        original = harness.device_files()[f"{TARGET_ROOT}/Data Files/file000.bin"]
        harness.tamper(f"{TARGET_ROOT}/Data Files/file000.bin", b"\x00" * len(original))
        sizes = harness.deploy(verify_only=True)
        self.assertTrue(sizes.transfer_complete)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(verify_only=True, verification="full")
        self.assertEqual(context.exception.code, "verification_hash")

    def test_disconnect_mid_batch_resumes_only_unverified_batches(self) -> None:
        files = {
            "Data Files/a.bin": b"a" * 100,
            "Data Files/b.bin": b"b" * 100,
            "mod-0001/c.bin": b"c" * 100,
            "mod-0001/d.bin": b"d" * 100,
            "mod-0001/e.bin": b"e" * 100,
        }
        harness = self.harness(files)
        harness.device.update(file_write_budget=3)
        with self.assertRaises(TransportError):
            harness.deploy()
        journal = json.loads(
            Path(
                journal_path(
                    harness.artifacts,
                    payload_digest=harness.plan.payload_digest,
                    target=TARGET_ROOT,
                    identity_digest=identity_for().digest,
                )
            ).read_text(encoding="utf-8")
        )
        states = sorted(batch["state"] for batch in journal["batches"].values())
        self.assertEqual(states, ["planned", "verified"])
        partial = harness.device_files()
        self.assertIn(f"{TARGET_ROOT}/mod-0001/c.bin", partial)

        harness.device.update(file_write_budget=None)
        harness.device.reset_log()
        report = harness.deploy()
        self.assertTrue(report.transfer_complete)
        self.assertGreater(report.files_skipped, 0)
        pushes = [
            call
            for call in harness.device.calls()
            if call["argv"][2:3] == ["push"]
        ]
        self.assertTrue(pushes)
        for call in pushes:
            joined = " ".join(call["argv"])
            self.assertIn("mod-0001", joined)
            self.assertNotIn("Data Files", joined)
        self.assertIn(f"{TARGET_ROOT}/mod-0001/c.bin", harness.device_files())

    def test_wireless_reconnect_with_new_port_resumes(self) -> None:
        harness = self.harness(
            {
                "Data Files/a.bin": b"a" * 100,
                "mod-0001/b.bin": b"b" * 100,
                "mod-0001/c.bin": b"c" * 100,
            }
        )
        harness.device.update(file_write_budget=1)
        with self.assertRaises(TransportError):
            harness.deploy(serial="192.0.2.10:5555")
        harness.device.update(file_write_budget=None)
        state = harness.device.load()
        for row in state["rows"]:
            if row["serial"] == "192.0.2.10:5555":
                row["serial"] = "192.0.2.99:5555"
                row["transport_id"] = "9"
        harness.device.save(state)
        report = harness.deploy(serial="192.0.2.99:5555")
        self.assertTrue(report.transfer_complete)
        self.assertNotIn("journal_ignored_stale", report.warnings)
        self.assertGreater(report.files_skipped, 0)

    def test_different_identity_at_same_route_is_refused(self) -> None:
        harness = self.harness()
        harness.deploy(serial="192.0.2.10:5555")
        state = harness.device.load()
        state["props"]["ro.serialno"] = "DIFFERENT-SERIAL"
        harness.device.save(state)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(serial="192.0.2.10:5555")
        self.assertEqual(context.exception.code, "identity_mismatch")

    def test_stale_journal_is_not_used(self) -> None:
        harness = self.harness()
        harness.deploy()
        path = journal_path(
            harness.artifacts,
            payload_digest=harness.plan.payload_digest,
            target=TARGET_ROOT,
            identity_digest=identity_for().digest,
        )
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["payload_digest"] = "0" * 64
        path.write_text(json.dumps(payload), encoding="utf-8")
        harness.device.reset_log()
        report = harness.deploy()
        self.assertTrue(report.transfer_complete)
        self.assertIn("journal_ignored_stale", report.warnings)
        self.assertEqual(report.files_pushed, len(harness.files))

    def test_insufficient_space_blocks_preflight_and_resume(self) -> None:
        harness = self.harness(free_bytes=10)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "insufficient_device_space")
        self.assertNotIn(f"{TARGET_ROOT}/.tom-install.json", harness.device_files())

        harness = self.harness(
            {
                "Data Files/a.bin": b"a" * 100,
                "mod-0001/b.bin": b"b" * 100,
                "mod-0001/c.bin": b"c" * 100,
            }
        )
        harness.device.update(file_write_budget=1)
        with self.assertRaises(TransportError):
            harness.deploy()
        harness.device.update(file_write_budget=None, free_bytes=10)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "insufficient_device_space")

    def test_unmarked_target_is_refused_and_untouched(self) -> None:
        harness = self.harness()
        harness.tamper(f"{TARGET_ROOT}/existing.bin", b"user data")
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "target_not_owned")
        self.assertEqual(
            harness.device_files()[f"{TARGET_ROOT}/existing.bin"], b"user data"
        )

    def test_recognized_installation_requires_replace_and_confirmation(self) -> None:
        harness = self.harness()
        harness.deploy()
        changed = dict(harness.files)
        changed["Data Files/new.bin"] = b"new"
        harness.files = changed
        write_payload(harness.payload, changed)
        write_final_manifest(harness.manifest, changed)
        harness.plan = load_transfer_plan(harness.manifest, harness.payload)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "recognized_installation")
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(replace_recognized=True, confirm=lambda _: False)
        self.assertEqual(context.exception.code, "replace_not_confirmed")
        report = harness.deploy(replace_recognized=True, confirm=lambda _: True)
        self.assertTrue(report.transfer_complete)
        self.assertEqual(report.install_marker, "complete")
        self.assertIn(f"{TARGET_ROOT}/Data Files/new.bin", harness.device_files())

    def test_saves_directory_is_never_touched(self) -> None:
        harness = self.harness()
        harness.deploy()
        harness.tamper(f"{TARGET_ROOT}/saves/save.ess", b"precious")
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "saves_inside_target")
        self.assertEqual(
            harness.device_files()[f"{TARGET_ROOT}/saves/save.ess"], b"precious"
        )

    def test_files_outside_target_survive(self) -> None:
        harness = self.harness()
        harness.tamper(f"{GAME_ROOT}/other-mod/file.bin", b"keep")
        harness.deploy()
        self.assertEqual(
            harness.device_files()[f"{GAME_ROOT}/other-mod/file.bin"], b"keep"
        )

    def test_dry_run_writes_nothing(self) -> None:
        harness = self.harness(dirs=(GAME_ROOT,))
        report = harness.deploy(dry_run=True)
        self.assertTrue(report.dry_run)
        self.assertFalse(report.transfer_complete)
        self.assertNotIn(TARGET_ROOT, harness.device.load()["dirs"])
        self.assertFalse(harness.device_files())

    def test_cancellation_leaves_a_consistent_journal(self) -> None:
        files = {
            "Data Files/a.bin": b"a" * 100,
            "mod-0001/b.bin": b"b" * 100,
            "mod-0002/c.bin": b"c" * 100,
        }
        harness = self.harness(files)
        cancel = threading.Event()

        def progress(event) -> None:
            if event.batch_index == 0:
                cancel.set()

        report = harness.deploy(cancel=cancel, progress=progress)
        self.assertTrue(report.cancelled)
        self.assertFalse(report.transfer_complete)
        journal = json.loads(Path(report.journal).read_text(encoding="utf-8"))
        self.assertTrue(any(batch["state"] == "verified" for batch in journal["batches"].values()))
        final = harness.deploy()
        self.assertTrue(final.transfer_complete)

    def test_usb_and_wireless_parity(self) -> None:
        files = {
            "Data Files/a.bin": b"a" * 101,
            "mod-0001/b.bin": b"b" * 202,
        }
        usb_harness = Harness(self.root / "usb", files, rows=[USB_ROW])
        usb = usb_harness.deploy(serial="R5CT1234ABC")
        wireless_harness = Harness(self.root / "wireless", files, rows=[WIRELESS_ROW])
        wireless = wireless_harness.deploy(serial="192.0.2.10:5555")
        self.assertEqual(usb.route, "usb")
        self.assertEqual(wireless.route, "wireless")
        fields = (
            "transfer_complete",
            "verification_achieved",
            "files_planned",
            "bytes_planned",
            "files_pushed",
            "bytes_pushed",
            "batches",
            "batches_verified",
            "payload_digest",
            "plan_digest",
        )
        for field in fields:
            self.assertEqual(getattr(usb, field), getattr(wireless, field), field)
        self.assertEqual(usb.identity["digest"], wireless.identity["digest"])

    def test_unicode_and_argv_budgets_hold(self) -> None:
        files = {
            f"Data Files/{'ü' * 120} folder/fïle {index}.bin": bytes([index]) * 32
            for index in range(5)
        }
        harness = self.harness(files)
        report = harness.deploy()
        self.assertTrue(report.transfer_complete)
        for relative, data in files.items():
            self.assertEqual(harness.device_files()[f"{TARGET_ROOT}/{relative}"], data)
        calls = harness.device.calls()
        for call in calls:
            self.assertLessEqual(host_argv_length(call["argv"]), 30_000)
            script = call.get("script")
            if script:
                self.assertLessEqual(len(script.encode("utf-8")), 4_096)
        text = json.dumps(calls, ensure_ascii=False)
        for secret in ("pairing_code", "password", "token"):
            self.assertNotIn(secret, text)

    def test_android_serial_env_is_not_forwarded(self) -> None:
        harness = self.harness()
        env = dict(harness.device.environment())
        import os

        previous = os.environ.get("ANDROID_SERIAL")
        os.environ["ANDROID_SERIAL"] = "implicit-device"
        try:
            settings = DeploySettings(
                final_manifest=harness.manifest,
                payload_root=harness.payload,
                game_root=GAME_ROOT,
                target_root=TARGET_ROOT,
                serial="R5CT1234ABC",
                artifact_root=harness.artifacts,
                adb_command=harness.device.command,
                env=env,
            )
            report = run_deploy(settings)
        finally:
            if previous is None:
                os.environ.pop("ANDROID_SERIAL", None)
            else:
                os.environ["ANDROID_SERIAL"] = previous
        self.assertTrue(report.transfer_complete)
        for call in harness.device.calls():
            self.assertIsNone(call["android_serial_env"])

    def test_verify_only_without_journal_is_refused(self) -> None:
        harness = self.harness()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(verify_only=True)
        self.assertIn(context.exception.code, {"journal_missing"})


if __name__ == "__main__":
    unittest.main()
