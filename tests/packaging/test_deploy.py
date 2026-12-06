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
from total_overhaul_mobile.packaging.deploy import (
    CONFIG_MARKER_NAME,
    MARKER_NAME,
    ConfigMarker,
    DeployReport,
    DeploySettings,
    InstallMarker,
    journal_path,
    run_deploy,
)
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


class RecoveryTests(unittest.TestCase):
    """Fault-injection regressions for marker writes and replacement (F1/F2)."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def harness(self, files=None) -> Harness:
        return Harness(self.root, sample_files(3) if files is None else files)

    def configs(self):
        return [
            aux_config(self.root / "config", "openmw.cfg"),
            aux_config(self.root / "config", "settings.cfg"),
        ]

    def install_with_config(self):
        files = {
            "Data Files/a.bin": b"a" * 100,
            "mod-0001/b.bin": b"b" * 100,
        }
        harness = self.harness(files)
        configs = self.configs()
        report = harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertTrue(report.transfer_complete)
        return harness, configs

    def advance(
        self, harness: Harness, relative: str, data: bytes, *, drop: tuple[str, ...] = ()
    ) -> None:
        changed = dict(harness.files)
        changed[relative] = data
        for removed in drop:
            changed.pop(removed, None)
        harness.files = changed
        write_payload(harness.payload, changed)
        write_final_manifest(harness.manifest, changed)
        harness.plan = load_transfer_plan(harness.manifest, harness.payload)

    def backups(self, harness: Harness, name: str) -> list[Path]:
        root = harness.artifacts / "backup"
        return sorted(root.rglob(name)) if root.is_dir() else []

    def test_interrupted_first_install_marker_temp_resumes(self) -> None:
        harness = self.harness()
        temp = f"{TARGET_ROOT}/{MARKER_NAME}.tom-part"
        real = f"{TARGET_ROOT}/{MARKER_NAME}"
        harness.device.update(shell_fail_on=f"mv {temp} {real}")
        with self.assertRaises(TransportError):
            harness.deploy()
        files = harness.device_files()
        self.assertIn(temp, files)
        self.assertNotIn(real, files)
        harness.device.update(shell_fail_on=None)
        report = harness.deploy()
        self.assertTrue(report.transfer_complete)
        files = harness.device_files()
        self.assertNotIn(temp, files)
        self.assertEqual(harness.marker()["state"], "complete")
        self.assertTrue(harness.deploy(verify_only=True).transfer_complete)

    def test_interrupted_first_config_marker_temp_resumes(self) -> None:
        harness = self.harness({"Data Files/data.bin": b"payload"})
        configs = self.configs()
        temp = f"{CONFIG_ROOT}/{CONFIG_MARKER_NAME}.tom-part"
        real = f"{CONFIG_ROOT}/{CONFIG_MARKER_NAME}"
        harness.device.update(shell_fail_on=f"mv {temp} {real}")
        with self.assertRaises(TransportError):
            harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        files = harness.device_files()
        self.assertEqual(sorted(path for path in files if path.startswith(CONFIG_ROOT)), [temp])
        self.assertEqual(harness.marker()["state"], "incomplete")
        harness.device.update(shell_fail_on=None)
        report = harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertTrue(report.transfer_complete)
        files = harness.device_files()
        self.assertNotIn(temp, files)
        self.assertIn(f"{CONFIG_ROOT}/settings.cfg", files)
        self.assertTrue(
            harness.deploy(
                config_files=configs, config_root=CONFIG_ROOT, verify_only=True
            ).transfer_complete
        )

    def test_foreign_temp_markers_and_extra_files_fail_closed(self) -> None:
        harness = self.harness()
        temp = f"{TARGET_ROOT}/{MARKER_NAME}.tom-part"
        real = f"{TARGET_ROOT}/{MARKER_NAME}"
        harness.tamper(temp, b"not a marker")
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "target_not_owned")
        self.assertEqual(harness.device_files(), before)

        # A schema-valid marker with no local journal claim is not ownership.
        marker = InstallMarker(
            install_id="0" * 32,
            payload_digest=harness.plan.payload_digest,
            identity_digest=identity_for().digest,
            state="incomplete",
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )
        harness.tamper(temp, marker.to_bytes())
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "target_not_owned")
        self.assertEqual(harness.device_files(), before)

        # Extra files next to a temp marker are always unowned.
        harness.tamper(f"{TARGET_ROOT}/other.bin", b"x")
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "target_not_owned")
        self.assertEqual(harness.device_files(), before)

        # Config: malformed, unclaimed and extra-entry temp markers.
        config_harness = self.harness({"Data Files/data.bin": b"payload"})
        configs = self.configs()
        config_temp = f"{CONFIG_ROOT}/{CONFIG_MARKER_NAME}.tom-part"
        config_harness.tamper(config_temp, b"{}")
        before = config_harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            config_harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "config_not_owned")
        self.assertEqual(config_harness.device_files(), before)

        config_marker = ConfigMarker(
            payload_digest=config_harness.plan.payload_digest,
            identity_digest=identity_for().digest,
            state="incomplete",
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )
        config_harness.tamper(config_temp, config_marker.to_bytes())
        before = config_harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            config_harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "config_not_owned")
        self.assertEqual(config_harness.device_files(), before)

        config_harness.tamper(f"{CONFIG_ROOT}/user.cfg", b"user")
        before = config_harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            config_harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "config_not_owned")
        self.assertEqual(config_harness.device_files(), before)

    def test_temp_marker_must_match_the_local_journal_claim(self) -> None:
        harness = self.harness()
        temp = f"{TARGET_ROOT}/{MARKER_NAME}.tom-part"
        real = f"{TARGET_ROOT}/{MARKER_NAME}"
        harness.device.update(shell_fail_on=f"mv {temp} {real}")
        with self.assertRaises(TransportError):
            harness.deploy()
        original = harness.device_files()[temp]
        harness.device.update(shell_fail_on=None)
        harness.tamper(temp, b"{not json")
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "target_marker_invalid")
        self.assertEqual(harness.device_files(), before)
        forged = json.loads(original)
        forged["payload_digest"] = "0" * 64
        harness.tamper(temp, json.dumps(forged).encode("utf-8"))
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "target_not_owned")
        self.assertEqual(harness.device_files(), before)

        config_harness = self.harness({"Data Files/data.bin": b"payload"})
        configs = self.configs()
        config_temp = f"{CONFIG_ROOT}/{CONFIG_MARKER_NAME}.tom-part"
        config_real = f"{CONFIG_ROOT}/{CONFIG_MARKER_NAME}"
        config_harness.device.update(shell_fail_on=f"mv {config_temp} {config_real}")
        with self.assertRaises(TransportError):
            config_harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        original = config_harness.device_files()[config_temp]
        config_harness.device.update(shell_fail_on=None)
        config_harness.tamper(config_temp, b"{not json")
        before = config_harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            config_harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "config_marker_invalid")
        self.assertEqual(config_harness.device_files(), before)
        forged = json.loads(original)
        forged["created_at"] = "2026-01-01T00:00:00+00:00"
        config_harness.tamper(config_temp, json.dumps(forged).encode("utf-8"))
        before = config_harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            config_harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "config_not_owned")
        self.assertEqual(config_harness.device_files(), before)

    def test_replacing_marker_without_journal_needs_explicit_confirmation(self) -> None:
        harness = self.harness()
        marker = InstallMarker(
            install_id="a" * 32,
            payload_digest=harness.plan.payload_digest,
            identity_digest=identity_for().digest,
            state="replacing",
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )
        harness.tamper(f"{TARGET_ROOT}/{MARKER_NAME}", marker.to_bytes())
        harness.tamper(f"{TARGET_ROOT}/old.bin", b"old")
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy()
        self.assertEqual(context.exception.code, "replacement_incomplete")
        self.assertEqual(harness.device_files(), before)
        report = harness.deploy(replace_recognized=True, confirm=lambda _: True)
        self.assertTrue(report.transfer_complete)
        self.assertNotIn(f"{TARGET_ROOT}/old.bin", harness.device_files())
        self.assertEqual(harness.marker()["state"], "complete")

    def test_interrupted_confirmed_replacement_resumes_without_new_prompt(self) -> None:
        harness, configs = self.install_with_config()
        launcher = {
            f"{GAME_ROOT}/Android/data/com.ast.openmw/files/OpenMW/config/openmw.cfg": b"user-cfg",
            f"{GAME_ROOT}/saves/save.ess": b"save-data",
            f"{GAME_ROOT}/other-mod/file.bin": b"unrelated",
        }
        for path, data in launcher.items():
            harness.tamper(path, data)
        runtime = b"[Video]\nresolution x = 999\n"
        harness.tamper(f"{CONFIG_ROOT}/settings.cfg", runtime)
        self.advance(
            harness, "Data Files/new.bin", b"new", drop=("mod-0001/b.bin",)
        )
        harness.device.update(shell_fail_on="rm -rf ")
        with self.assertRaises(TransportError):
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=lambda _: True,
            )
        files = harness.device_files()
        marker = json.loads(files[f"{TARGET_ROOT}/{MARKER_NAME}"])
        self.assertEqual(marker["state"], "replacing")
        self.assertEqual(marker["payload_digest"], harness.plan.payload_digest)
        self.assertIn(f"{TARGET_ROOT}/mod-0001/b.bin", files)

        harness.device.update(shell_fail_on=None)
        prompts: list[str] = []
        report = harness.deploy(
            config_files=configs,
            config_root=CONFIG_ROOT,
            confirm=lambda message: prompts.append(message) or False,
        )
        self.assertTrue(report.transfer_complete)
        self.assertEqual(prompts, [])
        files = harness.device_files()
        self.assertEqual(harness.marker()["state"], "complete")
        self.assertIn(f"{TARGET_ROOT}/Data Files/new.bin", files)
        self.assertNotIn(f"{TARGET_ROOT}/mod-0001/b.bin", files)
        self.assertNotIn(f"{TARGET_ROOT}/{MARKER_NAME}.tom-part", files)
        self.assertNotIn(f"{CONFIG_ROOT}/{CONFIG_MARKER_NAME}.tom-part", files)
        backed_up = self.backups(harness, "settings.cfg")
        self.assertTrue(any(path.read_bytes() == runtime for path in backed_up))
        for path, data in launcher.items():
            self.assertEqual(files[path], data)
        self.assertTrue(
            harness.deploy(
                config_files=configs, config_root=CONFIG_ROOT, verify_only=True
            ).transfer_complete
        )

    def test_interrupted_replacement_marker_write_resumes(self) -> None:
        harness, configs = self.install_with_config()
        self.tamper_runtime(harness)
        self.advance(harness, "Data Files/new.bin", b"new")
        temp = f"{TARGET_ROOT}/{MARKER_NAME}.tom-part"
        real = f"{TARGET_ROOT}/{MARKER_NAME}"
        harness.device.update(shell_fail_on=f"mv {temp} {real}")
        with self.assertRaises(TransportError):
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=lambda _: True,
            )
        files = harness.device_files()
        self.assertEqual(json.loads(files[real])["state"], "complete")
        harness.device.update(shell_fail_on=None)
        prompts: list[str] = []
        report = harness.deploy(
            config_files=configs,
            config_root=CONFIG_ROOT,
            confirm=lambda message: prompts.append(message) or False,
        )
        self.assertTrue(report.transfer_complete)
        self.assertEqual(prompts, [])
        self.assertEqual(harness.marker()["state"], "complete")
        self.assertIn(f"{TARGET_ROOT}/Data Files/new.bin", harness.device_files())
        self.assertTrue(
            harness.deploy(
                config_files=configs, config_root=CONFIG_ROOT, verify_only=True
            ).transfer_complete
        )

    def tamper_runtime(self, harness: Harness) -> None:
        harness.tamper(f"{CONFIG_ROOT}/settings.cfg", b"[Video]\nresolution x = 999\n")

    def test_declined_replacement_is_byte_identical(self) -> None:
        harness, configs = self.install_with_config()
        self.tamper_runtime(harness)
        self.advance(harness, "Data Files/new.bin", b"new")
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=lambda _: False,
            )
        self.assertEqual(context.exception.code, "replace_not_confirmed")
        self.assertEqual(harness.device_files(), before)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "recognized_installation")
        self.assertEqual(harness.device_files(), before)

    def test_config_accepted_but_target_declined_leaves_no_intent(self) -> None:
        harness, configs = self.install_with_config()
        self.tamper_runtime(harness)
        self.advance(harness, "Data Files/new.bin", b"new")
        before = harness.device_files()
        prompts: list[str] = []

        def confirm(message: str) -> bool:
            prompts.append(message)
            return len(prompts) == 1  # accept config, decline the target

        with self.assertRaises(TransferRefused) as context:
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=confirm,
            )
        self.assertEqual(context.exception.code, "replace_not_confirmed")
        self.assertEqual(len(prompts), 2)
        self.assertEqual(harness.device_files(), before)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "recognized_installation")
        self.assertEqual(harness.device_files(), before)

    def test_every_config_backup_is_preserved(self) -> None:
        harness, configs = self.install_with_config()
        first = b"[Video]\nresolution x = 111\n"
        harness.tamper(f"{CONFIG_ROOT}/settings.cfg", first)
        self.advance(harness, "Data Files/new.bin", b"new")
        replacement = harness.deploy(
            config_files=configs,
            config_root=CONFIG_ROOT,
            replace_recognized=True,
            confirm=lambda _: True,
        )
        self.assertTrue(replacement.transfer_complete)
        backups_one = self.backups(harness, "settings.cfg")
        self.assertTrue(any(path.read_bytes() == first for path in backups_one))

        second = b"[Video]\nresolution x = 222\n"
        harness.tamper(f"{CONFIG_ROOT}/settings.cfg", second)
        reapply = harness.deploy(
            config_files=configs,
            config_root=CONFIG_ROOT,
            replace_recognized=True,
            confirm=lambda _: True,
        )
        self.assertTrue(reapply.transfer_complete)
        backups_two = self.backups(harness, "settings.cfg")
        self.assertGreater(len(backups_two), len(backups_one))
        self.assertTrue(any(path.read_bytes() == first for path in backups_two))
        self.assertTrue(any(path.read_bytes() == second for path in backups_two))
        self.assertNotEqual(
            next(path for path in backups_two if path.read_bytes() == first),
            next(path for path in backups_two if path.read_bytes() == second),
        )

    def test_completed_replacement_does_not_authorize_a_later_one(self) -> None:
        harness, configs = self.install_with_config()
        self.tamper_runtime(harness)
        self.advance(harness, "Data Files/new.bin", b"new")
        first = harness.deploy(
            config_files=configs,
            config_root=CONFIG_ROOT,
            replace_recognized=True,
            confirm=lambda _: True,
        )
        self.assertTrue(first.transfer_complete)
        self.advance(harness, "Data Files/newer.bin", b"newer")
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "recognized_installation")
        self.assertEqual(harness.device_files(), before)

    def test_stale_replacement_claim_does_not_authorize_reverted_install(self) -> None:
        """A->B replacement interrupted, reverted to A, then a plain B rerun.

        The interrupted B journal still records a confirmed replacement of the
        first A marker.  Reverting rewrites that installation and the game then
        writes newer runtime settings.  The stale B claim must not authorize a
        silent delete of the newer A installation, and the newer settings must
        never be overwritten without a backup.
        """

        harness, configs = self.install_with_config()
        original = dict(harness.files)
        self.tamper_runtime(harness)
        self.advance(
            harness, "Data Files/new.bin", b"new", drop=("mod-0001/b.bin",)
        )
        interrupted = dict(harness.files)
        harness.device.update(shell_fail_on="rm -rf ")
        with self.assertRaises(TransportError):
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=lambda _: True,
            )
        harness.device.update(shell_fail_on=None)
        self.assertEqual(harness.marker()["state"], "replacing")
        self.assertEqual(harness.marker()["payload_digest"], harness.plan.payload_digest)

        # The user explicitly reverts to A.
        harness.files = dict(original)
        write_payload(harness.payload, harness.files)
        write_final_manifest(harness.manifest, harness.files)
        harness.plan = load_transfer_plan(harness.manifest, harness.payload)
        reverted = harness.deploy(
            config_files=configs,
            config_root=CONFIG_ROOT,
            replace_recognized=True,
            confirm=lambda _: True,
        )
        self.assertTrue(reverted.transfer_complete)
        self.assertEqual(harness.marker()["payload_digest"], harness.plan.payload_digest)

        # Game runtime writes newer settings after the revert.
        settings = f"{CONFIG_ROOT}/settings.cfg"
        newer = b"[Video]\nresolution x = 222\n"
        harness.tamper(settings, newer)

        # Later, a plain B run without --replace-recognized or confirmation.
        harness.files = dict(interrupted)
        write_payload(harness.payload, harness.files)
        write_final_manifest(harness.manifest, harness.files)
        harness.plan = load_transfer_plan(harness.manifest, harness.payload)
        before = harness.device_files()
        prompts: list[str] = []
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                confirm=lambda message: prompts.append(message) or True,
            )
        self.assertEqual(context.exception.code, "recognized_installation")
        self.assertEqual(prompts, [])
        self.assertEqual(harness.device_files(), before)
        self.assertEqual(harness.device_files()[settings], newer)
        self.assertFalse(
            any(path.read_bytes() == newer for path in self.backups(harness, "settings.cfg"))
        )

    def test_foreign_replacing_marker_is_not_resumed(self) -> None:
        harness, configs = self.install_with_config()
        self.tamper_runtime(harness)
        self.advance(harness, "Data Files/new.bin", b"new")
        harness.device.update(shell_fail_on="rm -rf ")
        with self.assertRaises(TransportError):
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=lambda _: True,
            )
        harness.device.update(shell_fail_on=None)
        marker_path = f"{TARGET_ROOT}/{MARKER_NAME}"
        foreign = harness.marker()
        foreign["payload_digest"] = "f" * 64
        harness.tamper(marker_path, json.dumps(foreign).encode("utf-8"))
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "replacement_incomplete")
        self.assertEqual(harness.device_files(), before)

    def test_newer_runtime_settings_get_their_own_backup_on_resume(self) -> None:
        harness, configs = self.install_with_config()
        first = b"[Video]\nresolution x = 111\n"
        harness.tamper(f"{CONFIG_ROOT}/settings.cfg", first)
        self.advance(harness, "Data Files/new.bin", b"new")
        harness.device.update(shell_fail_on="rm -rf ")
        with self.assertRaises(TransportError):
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=lambda _: True,
            )
        harness.device.update(shell_fail_on=None)
        second = b"[Video]\nresolution x = 222\n"
        harness.tamper(f"{CONFIG_ROOT}/settings.cfg", second)
        prompts: list[str] = []
        report = harness.deploy(
            config_files=configs,
            config_root=CONFIG_ROOT,
            confirm=lambda message: prompts.append(message) or False,
        )
        self.assertTrue(report.transfer_complete)
        self.assertEqual(prompts, [])
        backups = self.backups(harness, "settings.cfg")
        self.assertTrue(any(path.read_bytes() == first for path in backups))
        self.assertTrue(any(path.read_bytes() == second for path in backups))
        self.assertEqual(harness.marker()["state"], "complete")

    def test_runtime_config_change_after_completion_requires_confirmation(self) -> None:
        harness, configs = self.install_with_config()
        self.tamper_runtime(harness)
        before = harness.device_files()
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(config_files=configs, config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "config_modified")
        self.assertEqual(harness.device_files(), before)
        with self.assertRaises(TransferRefused) as context:
            harness.deploy(
                config_files=configs,
                config_root=CONFIG_ROOT,
                replace_recognized=True,
                confirm=lambda _: False,
            )
        self.assertEqual(context.exception.code, "replace_not_confirmed")
        self.assertEqual(harness.device_files(), before)


if __name__ == "__main__":
    unittest.main()
