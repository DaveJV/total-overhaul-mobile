"""Wizard state and step validity.

No tkinter import here (docs/release-beta.md section 7.1): this module is
pure data plus validation-gating logic so it can be unit tested headlessly
and reused by both the real app and ``--self-test``.
"""

from __future__ import annotations

import re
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

PHASE_SETUP = "setup"
PHASE_BUILD = "build"
PHASE_TRANSFER = "transfer"

PHASES: tuple[str, ...] = (PHASE_SETUP, PHASE_BUILD, PHASE_TRANSFER)

PHASE_LABELS: dict[str, str] = {
    PHASE_SETUP: "1. Setup",
    PHASE_BUILD: "2. Build",
    PHASE_TRANSFER: "3. Transfer & Finish",
}

STEP_PHASE: dict[str, str] = {
    STEP_WORKSPACE: PHASE_SETUP,
    STEP_SOURCES: PHASE_SETUP,
    STEP_INPUTS: PHASE_SETUP,
    STEP_OUTPUT: PHASE_SETUP,
    STEP_WORKFLOW: PHASE_SETUP,
    STEP_REVIEW: PHASE_SETUP,
    STEP_BUILD: PHASE_BUILD,
    STEP_RESULT: PHASE_BUILD,
    STEP_DEVICE: PHASE_TRANSFER,
    STEP_TRANSFER: PHASE_TRANSFER,
    STEP_DONE: PHASE_TRANSFER,
}


def phase_steps(phase: str) -> tuple[str, ...]:
    return tuple(step for step in STEPS if STEP_PHASE[step] == phase)


def phase_of(step: str) -> str:
    return STEP_PHASE[step]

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

# Section 3.1 deployment policy: a deployment_blockers entry is a *baseline*
# (static-audit-inherent, never resolvable by any preflight check) limitation
# only when it matches one of these exact, typed shapes. Anything else --
# an unrecognized sample, an actual missing file, a blocked Lua/engine
# capability, an unsafe target/device finding -- stays a hard stop.
_BASELINE_UNKNOWN_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Runtime not tested: any capability the static audit can only ever mark
    # needs_device_test (device_runtime, textures, media, postprocessing,
    # storage_launcher, ...), never a proof of incompatibility by itself.
    re.compile(r"^[a-z_]+: needs_device_test - .+$"),
    # Source engine assumed: the audit always derives against a fixed PC
    # profile, never a detected one.
    re.compile(r"^source_profile_assumed: .+$"),
    # Assumed-source save format: the static clearance never detects a PC save
    # format, so a 0.52 -> 0.51 comparison is an out-of-scope limitation for
    # the mod-only beta, not a finding. A *detected* mismatch is still emitted
    # by compatibility.audit as "<capability>: blocked - ..." and remains a
    # hard stop under the patterns below (nothing here matches "blocked").
    re.compile(r"^save_format_assumed: .+$"),
    # Unscanned fallback archives: presence alone is not a scan of their
    # members, so it is not proof of a broken profile (see
    # compatibility.audit.check_content_paths). Only informational when no
    # content/groundcover entry was actually found missing (see
    # _ARCHIVE_FAILURE_PATTERN below) -- that case stays a hard stop.
    re.compile(r"^archive_members_not_scanned: \d+ configured archive\(s\)$"),
)

# A genuine "these entries have no loose file" finding: real evidence of a
# missing plugin, not resolved just because fallback archives are configured.
_ARCHIVE_FAILURE_PATTERN = re.compile(
    r"^\d+ content and \d+ groundcover entries have no loose file\.$"
)


def _blocker_is_baseline(blocker: dict[str, Any], *, archive_failure_present: bool) -> bool:
    code = blocker.get("code")
    if code == "target_filesystem_unproven":
        return True
    if code != "compatibility_unresolved":
        return False
    samples = blocker.get("samples") or []
    if not samples:
        return False
    for sample in samples:
        text = str(sample)
        if _ARCHIVE_FAILURE_PATTERN.match(text):
            return False
        if text.startswith("archive_members_not_scanned:") and archive_failure_present:
            return False
        if not any(pattern.match(text) for pattern in _BASELINE_UNKNOWN_PATTERNS):
            return False
    return True


def baseline_deployment_blockers(blockers: list[dict[str, Any]]) -> bool:
    """True when every blocker is a known, static-audit-inherent limitation.

    Precise typed matching only: an unknown or unrecognized finding, an
    actual missing file, a blocked Lua/engine capability, or any other
    unresolved blocker makes this False, keeping device steps unreachable
    exactly as section 3.1 required before this amendment.
    """

    if not blockers:
        return True
    archive_failure_present = any(
        _ARCHIVE_FAILURE_PATTERN.match(str(sample))
        for blocker in blockers
        for sample in (blocker.get("samples") or [])
    )
    return all(
        _blocker_is_baseline(blocker, archive_failure_present=archive_failure_present)
        for blocker in blockers
    )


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

    # Acknowledgment of baseline (static-audit-inherent) deployment_blockers,
    # required before step 8 when such blockers are present (section 3.1).
    # Stored as the (build digest, device serial) it was given for, so it is
    # never read as valid for a different build or a different device.
    _baseline_ack_key: tuple[Any, Any] | None = field(default=None, repr=False)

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
            result = self.last_build_result or {}
            blockers = result.get("deployment_blockers") or []
            if blockers and not baseline_deployment_blockers(blockers):
                return [
                    "This build reports deployment blockers that are not "
                    "static-audit limitations; resolve them and rebuild before "
                    "continuing (section 3.1)."
                ]
            if blockers and not self.baseline_limitations_acknowledged():
                return [
                    "Acknowledge the static-audit limitations listed for this "
                    "build before continuing (section 3.1)."
                ]
            return []

        # Review, Build, Result, Transfer, Done are display/process steps;
        # their own panels gate their own actions (e.g. the transfer
        # confirmation modal), not step-level Next validity.
        return []

    def is_valid(self, step: str) -> bool:
        return not self.validation_errors(step)

    def device_steps_reachable(self) -> bool:
        """Section 3.1 deployment policy.

        Device steps stay unreachable for any blocker outside the fixed,
        typed set of static-audit-inherent limitations (baseline_deployment_
        blockers), and even then only once that baseline has been explicitly
        acknowledged for this exact build and device. Any other blocker --
        an actual missing file, a blocked Lua/engine capability, an
        unresolved target-filesystem finding, an unrecognized sample --
        keeps this False exactly as before the amendment.
        """

        if self.workflow not in (WORKFLOW_USB, WORKFLOW_WIRELESS):
            return False
        result = self.last_build_result or {}
        blockers = result.get("deployment_blockers") or []
        if not blockers:
            return True
        if not baseline_deployment_blockers(blockers):
            return False
        return self.baseline_limitations_acknowledged()

    def baseline_limitations_acknowledged(self) -> bool:
        if self._baseline_ack_key is None:
            return False
        result = self.last_build_result or {}
        return self._baseline_ack_key == (result.get("payload_digest"), self.device_serial)

    def set_baseline_limitations_acknowledged(self, value: bool) -> None:
        if value:
            result = self.last_build_result or {}
            self._baseline_ack_key = (result.get("payload_digest"), self.device_serial)
        else:
            self._baseline_ack_key = None

    def _source_roots(self) -> list[Path]:
        roots = []
        for value in (self.sources_config, self.sources_mod_root):
            if value is not None:
                roots.append(Path(value))
        return roots
