from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.gui import model


class ModelDefaultsTests(unittest.TestCase):
    def test_nothing_preselected(self) -> None:
        state = model.WizardState()
        self.assertIsNone(state.workflow)
        self.assertIsNone(state.atlas_policy)
        self.assertIsNone(state.device_serial)
        self.assertIsNone(state.workspace)

    def test_workflow_step_requires_explicit_choice(self) -> None:
        state = model.WizardState()
        self.assertFalse(state.is_valid(model.STEP_WORKFLOW))
        state.workflow = model.WORKFLOW_USB
        self.assertTrue(state.is_valid(model.STEP_WORKFLOW))

    def test_workspace_step_requires_a_writable_outside_repo_folder(self) -> None:
        state = model.WizardState()
        self.assertFalse(state.is_valid(model.STEP_WORKSPACE))
        with tempfile.TemporaryDirectory() as tmp:
            state.workspace = Path(tmp) / "workspace"
            self.assertTrue(state.is_valid(model.STEP_WORKSPACE))

    def test_output_step_requires_staging_and_target_root(self) -> None:
        state = model.WizardState()
        self.assertFalse(state.is_valid(model.STEP_OUTPUT))
        with tempfile.TemporaryDirectory() as tmp:
            state.output_staging = Path(tmp) / "staging"
            self.assertFalse(state.is_valid(model.STEP_OUTPUT))
            state.output_target_root = "/storage/emulated/0/TOM/OpenMW"
            self.assertTrue(state.is_valid(model.STEP_OUTPUT))

    def test_device_steps_not_reachable_with_blockers(self) -> None:
        state = model.WizardState(workflow=model.WORKFLOW_USB)
        state.last_build_result = {
            "deployment_blockers": [{"code": "compatibility_unresolved", "detail": "x"}]
        }
        self.assertFalse(state.device_steps_reachable())
        state.last_build_result = {"deployment_blockers": []}
        self.assertTrue(state.device_steps_reachable())

    def test_device_steps_not_reachable_for_non_device_workflows(self) -> None:
        state = model.WizardState(workflow=model.WORKFLOW_BUILD_ONLY)
        state.last_build_result = {"deployment_blockers": []}
        self.assertFalse(state.device_steps_reachable())


if __name__ == "__main__":
    unittest.main()
