"""INT-B1-R1: assumed save format is informational, real blockers still stop.

Focused end-to-end check of the real path the wizard uses: a synthetic
ordinary profile with one configured fallback archive goes through
``generate_clearance``, ``CompatibilityClearance.load``,
``compatibility_blockers`` and ``target_filesystem_blockers`` into a
``WizardState``. The assumed PC 0.52 source save format must not become a
detected incompatibility, device selection must be enterable before the
acknowledgment (the acknowledgment lives on the device step, so step 7 must
stay passable), Next must stay disabled until acknowledgment, and a real
missing plugin must keep refusing even after it.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.compatibility.clearance import generate_clearance
from total_overhaul_mobile.gui import model
from total_overhaul_mobile.packaging.gates import (
    CompatibilityClearance,
    TargetFilesystem,
    compatibility_blockers,
    target_filesystem_blockers,
)
from total_overhaul_mobile.pipeline.config import load_config


def _write_profile(
    root: Path, *, extra_content: str | None = None, fallback: str | None = "Ordinary.bsa"
) -> Path:
    data_files = root / "Data Files"
    data_files.mkdir(parents=True, exist_ok=True)
    (data_files / "Morrowind.esm").write_bytes(b"base")
    (data_files / "present.esp").write_bytes(b"present")
    lines = [
        f'data="{data_files.as_posix()}"',
        'content="Morrowind.esm"',
        'content="present.esp"',
    ]
    if fallback:
        (data_files / fallback).write_bytes(b"bsa")
        lines.append(f'fallback-archive="{fallback}"')
    if extra_content:
        lines.append(f'content="{extra_content}"')
    config = root / "config" / "openmw.cfg"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return config


def _clearance_and_blockers(root: Path, config: Path):
    clearance_path = root / "compatibility-clearance.json"
    generate_clearance(
        load_config(None, {"source.config": str(config)}), clearance_path
    )
    clearance = CompatibilityClearance.load(clearance_path)
    blockers = compatibility_blockers(
        clearance, required_plugin_names=sorted(clearance.items)
    )
    blockers += target_filesystem_blockers(
        TargetFilesystem.unknown(), expected_serial="SERIAL1"
    )
    state = model.WizardState(
        workflow=model.WORKFLOW_USB,
        device_serial="SERIAL1",
        device_identity_confirmed=True,
    )
    state.last_build_result = {"payload_digest": "digest-1", "deployment_blockers": blockers}
    return clearance_path, clearance, blockers, state


class OrdinaryArchiveProfileTests(unittest.TestCase):
    def test_assumed_save_format_is_informational_and_ack_gates_transfer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _write_profile(root)
            clearance_path, clearance, blockers, state = _clearance_and_blockers(root, config)

            document = clearance_path.read_text(encoding="utf-8")
            self.assertIn("save_format_assumed: source 0.52", document)
            self.assertIn("not a detected incompatibility", document)
            self.assertNotIn("saves: blocked", document)
            self.assertNotIn("Save downgrade is not supported", document)
            self.assertIn(
                "archive_members_not_scanned: 1 configured archive(s)", clearance.unknowns
            )

            self.assertTrue(model.baseline_deployment_blockers(blockers))
            samples = [sample for entry in blockers for sample in entry["samples"]]
            self.assertTrue(any(sample.startswith("save_format_assumed:") for sample in samples))

            # Step 7 is passable before acknowledgment, so device selection is
            # reachable; the device step itself is not until acknowledgment.
            self.assertTrue(state.is_valid(model.STEP_RESULT))
            self.assertFalse(state.is_valid(model.STEP_DEVICE))
            self.assertFalse(state.device_steps_reachable())

            state.set_baseline_limitations_acknowledged(True)
            self.assertTrue(state.is_valid(model.STEP_DEVICE))
            self.assertTrue(state.device_steps_reachable())


class MissingPluginTests(unittest.TestCase):
    def test_real_missing_plugin_refuses_after_acknowledgment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _write_profile(root, extra_content="Missing.esp")
            _, clearance, blockers, state = _clearance_and_blockers(root, config)

            self.assertEqual(clearance.items["Missing.esp"], "blocked")
            self.assertTrue(any(entry["code"] == "compatibility_not_verified" for entry in blockers))
            self.assertTrue(
                any(
                    "1 content and 0 groundcover entries have no loose file." in sample
                    for entry in blockers
                    for sample in entry["samples"]
                )
            )
            self.assertFalse(model.baseline_deployment_blockers(blockers))

            # The device step is still enterable to show the refusal, but no
            # acknowledgment can enable Next.
            self.assertTrue(state.is_valid(model.STEP_RESULT))
            state.set_baseline_limitations_acknowledged(True)
            self.assertFalse(state.device_steps_reachable())
            errors = state.validation_errors(model.STEP_DEVICE)
            self.assertTrue(any("not static-audit limitations" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
