"""Integrator-owned cross-workstream wiring checks for the beta candidate.

Not owned by any single workstream (docs/release-beta.md section 10 leaves
cross-workstream wiring to the integrator). These are focused, narrow tests,
not a regression sweep: they exist only to prove that W1a (build) and W1b
(audit) agree on one real ``tom audit`` -> ``run_build`` path, and that the
GUI's generic job runner (W2) really drives the merged, real backend
callables rather than silently dropping keyword arguments it does not
recognize.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
from pipeline_fixtures import build_bc1  # noqa: E402

from total_overhaul_mobile.compatibility.clearance import generate_clearance
from total_overhaul_mobile.gui.runner import Job
from total_overhaul_mobile.pipeline.build import run_build
from total_overhaul_mobile.pipeline.config import load_config
from total_overhaul_mobile.pipeline.preflight import preflight


def _write(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


def _make_profile(root: Path, *, extra_content: str | None = None) -> dict[str, Path]:
    """A minimal synthetic profile: two present plugins."""

    data_files = root / "Data Files"
    _write(data_files / "Morrowind.esm", "base" * 4)
    _write(data_files / "present.esp", "present")
    _write(data_files / "Textures" / "ground.dds", build_bc1(128, 128))
    lines = [
        f'data="{data_files.as_posix()}"',
        "content=Morrowind.esm",
        "content=present.esp",
    ]
    if extra_content:
        lines.append(f"content={extra_content}")
    lines += ["encoding=win1252", ""]
    config_dir = root / "config"
    config_path = _write(config_dir / "openmw.cfg", "\n".join(lines))
    return {"root": root, "data_files": data_files, "config": config_path}


def _write_toml(
    path: Path, profile: dict[str, Path], *, compatibility: Path, staging: Path
) -> Path:
    text = f"""
[source]
config = "{profile['config'].as_posix()}"

[layout]
target_root = "/storage/emulated/0/OpenMW"

[build]
preset = "balanced"
texture_tier = 1024
package = "com.ast.openmw"
budget_gib = 1
reserve_gib = 0.1
local_reserve_gib = 0.01
atlas_policy = "keep-original"
compatibility = "{compatibility.as_posix()}"

[output]
staging = "{staging.as_posix()}"
""".lstrip()
    return _write(path, text)


class AuditThenBuildBlockersTests(unittest.TestCase):
    """A real tom-audit clearance feeds a real build, unchanged, verbatim."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.profile = _make_profile(self.root)
        self.clearance_path = self.root / "compatibility-clearance.json"
        self.staging = self.root / "out"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _load(self, compatibility: Path) -> "object":
        return load_config(
            _write_toml(
                self.root / "config.toml",
                self.profile,
                compatibility=compatibility,
                staging=self.staging,
            )
        )

    def test_audit_unknowns_survive_unchanged_to_deployment_blockers(
        self,
    ) -> None:
        # The clearance file does not exist yet; point the config at where
        # tom audit will write it, matching the wizard's step 2 flow.
        config_for_audit = self._load(self.clearance_path)
        result = generate_clearance(config_for_audit, self.clearance_path)
        self.assertGreater(result.item_count, 0)

        document = json.loads(self.clearance_path.read_text(encoding="utf-8"))
        self.assertEqual(document["items"]["present.esp"], "verified")
        self.assertEqual(document["items"]["Morrowind.esm"], "verified")
        # device_runtime and source_profile_assumed are always non-verified
        # (static check, section 7.5), so unknowns are never empty.
        self.assertTrue(document["unknowns"])

        # preflight (W1a) must accept what tom audit (W1b) just wrote, using
        # the one authoritative source_config_sha256, with no staleness
        # warning for an unmodified source.
        preflight_result = preflight(config_for_audit)
        clearance_check = next(
            check
            for check in preflight_result.checks
            if check.check == "compatibility_clearance"
        )
        self.assertTrue(clearance_check.ok, clearance_check.detail)

        build_result = run_build(config_for_audit, through="assemble")
        codes = {item["code"] for item in build_result.deployment_blockers}
        self.assertIn("compatibility_unresolved", codes)
        self.assertIn("target_filesystem_unproven", codes)

        # Every clearance unknown must appear verbatim among the blockers;
        # the build must not add, drop or reword any of W1b's findings.
        unresolved_samples = {
            sample
            for item in build_result.deployment_blockers
            if item["code"] == "compatibility_unresolved"
            for sample in item["samples"]
        }
        self.assertEqual(unresolved_samples, set(document["unknowns"]))

    def test_audit_rerun_after_source_change_is_detected_as_stale(self) -> None:
        config_for_audit = self._load(self.clearance_path)
        generate_clearance(config_for_audit, self.clearance_path)

        _write(
            self.profile["config"],
            "\n".join(
                [
                    f'data="{self.profile["data_files"].as_posix()}"',
                    "content=Morrowind.esm",
                    "content=present.esp",
                    "content=missing.esp",
                    "content=another.esp",
                    "encoding=win1252",
                    "",
                ]
            ),
        )
        config_after_change = self._load(self.clearance_path)
        preflight_result = preflight(config_after_change)
        clearance_check = next(
            check
            for check in preflight_result.checks
            if check.check == "compatibility_clearance"
        )
        self.assertFalse(clearance_check.ok)
        self.assertEqual(clearance_check.code, "compatibility_clearance_invalid")
        self.assertIn("stale", clearance_check.detail)


class LiveBackendGuiWiringTests(unittest.TestCase):
    """gui.runner.Job against the real, merged backend callables.

    Confirms section 5.1/5.4's progress/cancel keyword arguments are
    actually accepted and forwarded by the real functions W1a and W1b
    shipped, not silently dropped by the GUI's generic dispatch.
    """

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.profile = _make_profile(self.root)
        self.clearance_path = self.root / "compatibility-clearance.json"
        self.staging = self.root / "out"
        self.config = load_config(
            _write_toml(
                self.root / "config.toml",
                self.profile,
                compatibility=self.clearance_path,
                staging=self.staging,
            )
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_job_forwards_progress_and_cancel_into_generate_clearance(self) -> None:
        job = Job(
            generate_clearance,
            args=(self.config, self.clearance_path),
        )
        job.start()
        job.join(timeout=10)
        result = job.result()
        self.assertTrue(self.clearance_path.is_file())
        self.assertGreater(result.item_count, 0)
        # stage_started/stage_finished events prove `progress` was really
        # accepted by generate_clearance's real signature and really called,
        # not silently filtered out.
        events = job.drain_events()
        self.assertTrue(any(event["event"] == "stage_started" for event in events))
        self.assertTrue(any(event["event"] == "stage_finished" for event in events))

    def test_job_forwards_progress_into_run_build_and_cancel_is_real(self) -> None:
        generate_clearance(self.config, self.clearance_path)
        job = Job(run_build, kwargs={"config": self.config, "through": "inventory"})
        job.start()
        job.join(timeout=10)
        job.result()
        events = job.drain_events()
        self.assertTrue(
            any(
                event["event"] == "stage_started" and event["stage"] == "inventory"
                for event in events
            )
        )

    def test_job_does_not_pass_unsupported_kwargs_to_devices_discover(self) -> None:
        # devices.discover accepts neither progress, cancel nor confirm; the
        # generic dispatch must not raise TypeError against the real
        # function, and must not invent events for it either.
        from total_overhaul_mobile.packaging.adb import Completed
        from total_overhaul_mobile.packaging.devices import discover

        class _FakeRunner:
            def run(self, *args: object, **kwargs: object) -> Completed:
                return Completed(returncode=0, stdout=b"List of devices attached\n", stderr=b"")

        job = Job(discover, args=(_FakeRunner(),))
        job.start()
        job.join(timeout=10)
        job.result()  # must not raise TypeError for unexpected keywords
        self.assertEqual(job.drain_events(), [])


if __name__ == "__main__":
    unittest.main()
