"""Wizard state and step validity.

No tkinter import here (docs/release-beta.md section 7.1): this module is
pure data plus validation-gating logic so it can be unit tested headlessly
and reused by both the real app and ``--self-test``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import validate

STEP_WORKSPACE = "workspace"
STEP_SOURCES = "sources"
STEP_INPUTS = "inputs"
STEP_OUTPUT = "output"
STEP_WORKFLOW = "workflow"
STEP_REVIEW = "review"
STEP_BUILD = "build"
STEP_RESULT = "result"
STEP_DEVICE = "device"
STEP_TRANSFER = "transfer"
STEP_DONE = "done"

STEPS: tuple[str, ...] = (
    STEP_WORKSPACE,
    STEP_SOURCES,
    STEP_INPUTS,
    STEP_OUTPUT,
    STEP_WORKFLOW,
    STEP_REVIEW,
    STEP_BUILD,
    STEP_RESULT,
    STEP_DEVICE,
    STEP_TRANSFER,
    STEP_DONE,
)

WORKFLOW_BUILD_ONLY = "build_only"
WORKFLOW_MANUAL = "manual"
WORKFLOW_USB = "usb"
WORKFLOW_WIRELESS = "wireless"

WORKFLOWS: tuple[str, ...] = (
    WORKFLOW_BUILD_ONLY,
    WORKFLOW_MANUAL,
    WORKFLOW_USB,
    WORKFLOW_WIRELESS,
)

ATLAS_PINNED_REQUIRED = "pinned-required"
ATLAS_KEEP_ORIGINAL = "keep-original"

ATLAS_POLICIES: tuple[str, ...] = (ATLAS_PINNED_REQUIRED, ATLAS_KEEP_ORIGINAL)


@dataclass
class WizardState:
    """Every value a wizard session can hold. Nothing here is preselected."""

    # Step 0: Workspace
    workspace: Path | None = None

    # Step 1: Sources
    sources_config: Path | None = None
    sources_base_config: Path | None = None
    sources_mod_root: Path | None = None
    sources_settings: Path | None = None

    # Step 2: Inputs
    clearance_path: Path | None = None
    atlas_policy: str | None = None
    texconv_path: Path | None = None

    # Step 3: Output
    output_staging: Path | None = None
    output_target_root: str | None = None
    output_preset: str | None = None

    # Step 4: Workflow
    workflow: str | None = None

    # Step 8: Device
    adb_path: Path | None = None
    device_serial: str | None = None
    device_transport: str | None = None
    device_identity_confirmed: bool = False

    # Step 9: Transfer
    transfer_verification: str = "sizes"

    # Results carried across steps/resume (section 5.6)
    last_build_result: dict[str, Any] | None = None
    last_deploy_report: dict[str, Any] | None = None

    warnings: list[str] = field(default_factory=list)

    def validation_errors(self, step: str) -> list[str]:
        if step == STEP_WORKSPACE:
            if self.workspace is None:
                return ["A workspace folder is required."]
            return validate.workspace_errors(self.workspace)

        if step == STEP_SOURCES:
            if self.sources_config is None:
                return ["Select an openmw.cfg file or its folder."]
            return validate.source_config_errors(
                self.sources_config,
                base_config=self.sources_base_config,
                settings=self.sources_settings,
            )

        if step == STEP_INPUTS:
            errors: list[str] = []
            if self.clearance_path is None:
                errors.append("A compatibility clearance file is required.")
            else:
                errors.extend(validate.clearance_errors(self.clearance_path))
            if self.atlas_policy is None:
                errors.append("Choose an atlas policy.")
            elif self.atlas_policy not in ATLAS_POLICIES:
                errors.append(f"Unknown atlas policy: {self.atlas_policy!r}")
            elif self.atlas_policy == ATLAS_PINNED_REQUIRED:
                if self.texconv_path is None:
                    errors.append("texconv is required for the pinned-required policy.")
                else:
                    errors.extend(validate.texconv_errors(self.texconv_path))
            return errors

        if step == STEP_OUTPUT:
            errors = []
            if self.output_staging is None:
                errors.append("Select a staging folder.")
            else:
                errors.extend(
                    validate.staging_errors(
                        self.output_staging,
                        source_roots=self._source_roots(),
                    )
                )
            if not self.output_target_root:
                errors.append("A target root on the device is required.")
            return errors

        if step == STEP_WORKFLOW:
            if self.workflow is None:
                return ["Choose a workflow: build only, manual transfer, USB or wireless."]
            if self.workflow not in WORKFLOWS:
                return [f"Unknown workflow: {self.workflow!r}"]
            return []

        if step == STEP_DEVICE:
            if self.device_serial is None:
                return ["Select a device."]
            if not self.device_identity_confirmed:
                return ["Confirm the device identity before preflight."]
            return []

        # Review, Build, Result, Transfer, Done are display/process steps;
        # their own panels gate their own actions (e.g. the transfer
        # confirmation modal), not step-level Next validity.
        return []

    def is_valid(self, step: str) -> bool:
        return not self.validation_errors(step)

    def device_steps_reachable(self) -> bool:
        """Section 3.1 deployment policy: no blockers, no device steps."""

        if self.workflow not in (WORKFLOW_USB, WORKFLOW_WIRELESS):
            return False
        result = self.last_build_result or {}
        blockers = result.get("deployment_blockers") or []
        return not blockers

    def _source_roots(self) -> list[Path]:
        roots = []
        for value in (self.sources_config, self.sources_mod_root):
            if value is not None:
                roots.append(Path(value))
        return roots
