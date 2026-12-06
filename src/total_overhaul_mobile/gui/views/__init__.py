"""One ttk Frame subclass per wizard step (docs/release-beta.md section 3).

Views read and write a shared ``model.WizardState`` and are built from the
shared widgets in ``gui.widgets``. Each view's job is state + validation +
display, matching the table in section 3 and the detail in 3.1. The three
top-level ``PhaseView`` subclasses near the bottom of this file (Setup/
Build/Transfer) are the real, visually polished wizard; the per-step views
above them stay byte-for-byte reachable underneath each phase's "Advanced"
expander so every value and raw diagnostic is still there. The integration
gate (section 9 AC10) still owns the real-hardware evidence (real 150%
Windows scaling, high contrast) this worktree's screenshots cannot produce.
"""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Callable

from .. import backend as backend_mod
from .. import discovery as discovery_mod
from .. import model as model_mod
from .. import validate
from ..widgets import (
    AcknowledgmentCheck,
    CollapsiblePane,
    DetailsPane,
    OptionCard,
    PathPicker,
    ProgressPanel,
    RadioRow,
    StepHeader,
)

WizardState = model_mod.WizardState


def _join_messages(errors: list[str]) -> str:
    """One line for a single message; a plain bulleted list for several, so
    the label never reads as a semicolon-spliced run-on sentence."""

    if not errors:
        return ""
    if len(errors) == 1:
        return errors[0]
    return "\n".join(f"• {message}" for message in errors)


def _elide_middle(text: str, limit: int = 56) -> str:
    """Section 3.1: a long path elides in the middle rather than wrapping
    the raw value across several lines in the default flow."""

    if len(text) <= limit:
        return text
    half = (limit - 1) // 2
    return f"{text[:half]}...{text[-half:]}"


def _format_bytes(num_bytes: int) -> str:
    """Binary-prefixed, human-scaled size -- avoids "0.00 GiB" for the small
    builds a synthetic fixture (or a tiny real profile) produces."""

    value = float(num_bytes)
    for unit in ("bytes", "KiB", "MiB"):
        if value < 1024:
            return f"{int(value)} {unit}" if unit == "bytes" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} GiB"


class BaseStepView(ttk.Frame):
    step_id: str = ""

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self.state = state
        self.on_change = on_change

    def refresh(self) -> None:
        """Called whenever the wizard re-renders this step; re-reads state."""


class WorkspaceView(BaseStepView):
    step_id = model_mod.STEP_WORKSPACE

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(
            self,
            "Workspace",
            "Create or open a folder for the generated TOML, workspace.json, logs and staging.",
        ).pack(anchor="w")
        self.picker = PathPicker(self, "Workspace folder", directory=True, on_change=self._changed)
        self.picker.pack(fill="x", pady=4)
        self.resume_label = ttk.Label(self, text="")
        self.resume_label.pack(anchor="w")
        self.error_label = ttk.Label(
            self, text="", style="Hint.TLabel", wraplength=560, justify="left"
        )
        self.error_label.pack(anchor="w")

    def _changed(self, value: str) -> None:
        from pathlib import Path

        self.state.workspace = Path(value) if value else None
        self._show_errors()
        self.on_change()

    def _show_errors(self) -> None:
        errors = self.state.validation_errors(self.step_id)
        self.error_label.configure(text=_join_messages(errors))

    def refresh(self) -> None:
        self.picker.value = str(self.state.workspace) if self.state.workspace else ""
        self._show_errors()


class SourcesView(BaseStepView):
    step_id = model_mod.STEP_SOURCES

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Sources", "Select openmw.cfg (or its folder).").pack(anchor="w")
        self.config_picker = PathPicker(self, "openmw.cfg or folder", on_change=self._config_changed)
        self.config_picker.pack(fill="x", pady=4)
        self.base_picker = PathPicker(self, "Base config (optional)", on_change=self._base_changed)
        self.base_picker.pack(fill="x", pady=4)
        self.error_label = ttk.Label(self, text="")
        self.error_label.pack(anchor="w")

    def _config_changed(self, value: str) -> None:
        from pathlib import Path

        self.state.sources_config = Path(value) if value else None
        self._show_errors()
        self.on_change()

    def _base_changed(self, value: str) -> None:
        from pathlib import Path

        self.state.sources_base_config = Path(value) if value else None
        self._show_errors()
        self.on_change()

    def _show_errors(self) -> None:
        errors = self.state.validation_errors(self.step_id)
        self.error_label.configure(text=_join_messages(errors))

    def refresh(self) -> None:
        self.config_picker.value = str(self.state.sources_config) if self.state.sources_config else ""
        self.base_picker.value = (
            str(self.state.sources_base_config) if self.state.sources_base_config else ""
        )
        self._show_errors()


class InputsView(BaseStepView):
    """Step 2: clearance display and atlas policy (section 3.1)."""

    step_id = model_mod.STEP_INPUTS

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Inputs", "Compatibility clearance and atlas policy.").pack(anchor="w")
        self.clearance_picker = PathPicker(self, "Clearance JSON", on_change=self._clearance_changed)
        self.clearance_picker.pack(fill="x", pady=4)

        self.basis_label = ttk.Label(self, text="basis: (none loaded)")
        self.basis_label.pack(anchor="w")
        self.counts_label = ttk.Label(self, text="")
        self.counts_label.pack(anchor="w")
        self.staleness_label = ttk.Label(self, text="")
        self.staleness_label.pack(anchor="w")
        self.unknowns = tk.Listbox(self, height=5)
        self.unknowns.pack(fill="x", pady=4)

        self.atlas_var = tk.StringVar(self, value="")
        policy_frame = ttk.Frame(self)
        policy_frame.pack(fill="x", pady=4)
        ttk.Radiobutton(
            policy_frame,
            text="pinned-required (reference-equivalent, needs pinned texconv)",
            variable=self.atlas_var,
            value=model_mod.ATLAS_PINNED_REQUIRED,
            command=self._atlas_changed,
        ).pack(anchor="w")
        ttk.Radiobutton(
            policy_frame,
            text="keep-original (not reference-equivalent, no texconv needed)",
            variable=self.atlas_var,
            value=model_mod.ATLAS_KEEP_ORIGINAL,
            command=self._atlas_changed,
        ).pack(anchor="w")
        self.pinned_hash_label = ttk.Label(self, text=f"pinned texconv sha256: {validate.PINNED_TEXCONV_SHA256}")
        self.pinned_hash_label.pack(anchor="w")

        self.error_label = ttk.Label(self, text="")
        self.error_label.pack(anchor="w")

    def _clearance_changed(self, value: str) -> None:
        from pathlib import Path

        self.state.clearance_path = Path(value) if value else None
        self._reload_clearance()
        self.on_change()

    def _atlas_changed(self) -> None:
        self.state.atlas_policy = self.atlas_var.get() or None
        self._show_errors()
        self.on_change()

    def _reload_clearance(self) -> None:
        self.unknowns.delete(0, "end")
        if self.state.clearance_path is None or not self.state.clearance_path.is_file():
            self.basis_label.configure(text="basis: (none loaded)")
            self.counts_label.configure(text="")
            self.staleness_label.configure(text="")
            self._show_errors()
            return
        try:
            info = validate.parse_clearance(self.state.clearance_path)
        except (OSError, ValueError) as exc:
            self.basis_label.configure(text=f"invalid clearance: {exc}")
            self._show_errors()
            return
        basis = info.basis or "static check, not runtime verification"
        if info.provenance_unknown:
            basis = f"{basis} (external clearance, provenance unknown; static or runtime status unknown)"
        self.basis_label.configure(text=f"basis: {basis}")
        self.counts_label.configure(text=f"counts by verdict: {info.verdict_counts}")
        for item in info.unknowns:
            self.unknowns.insert("end", item)
        for item in info.warnings:
            self.unknowns.insert("end", f"warning: {item}")
        stale = None
        if self.state.sources_config is not None:
            stale = validate.clearance_staleness(
                info,
                config=self.state.sources_config,
                base_config=self.state.sources_base_config,
            )
        if stale is None:
            self.staleness_label.configure(text="")
        elif stale:
            self.staleness_label.configure(
                text="stale: config changed since this clearance was generated. Re-run audit."
            )
        else:
            self.staleness_label.configure(text="up to date with the current config.")
        self._show_errors()

    def _show_errors(self) -> None:
        errors = self.state.validation_errors(self.step_id)
        self.error_label.configure(text=_join_messages(errors))

    def refresh(self) -> None:
        self.clearance_picker.value = str(self.state.clearance_path) if self.state.clearance_path else ""
        self.atlas_var.set(self.state.atlas_policy or "")
        self._reload_clearance()


class OutputView(BaseStepView):
    step_id = model_mod.STEP_OUTPUT

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Output", "Staging folder and target root on the device.").pack(anchor="w")
        self.staging_picker = PathPicker(self, "Staging folder", directory=True, on_change=self._staging_changed)
        self.staging_picker.pack(fill="x", pady=4)
        self.target_var = tk.StringVar(self, value="")
        target_frame = ttk.Frame(self)
        target_frame.pack(fill="x", pady=4)
        ttk.Label(target_frame, text="Target root on device").pack(side="left")
        ttk.Entry(target_frame, textvariable=self.target_var).pack(side="left", fill="x", expand=True)
        self.target_var.trace_add("write", lambda *_: self._target_changed())
        self.error_label = ttk.Label(self, text="")
        self.error_label.pack(anchor="w")

    def _staging_changed(self, value: str) -> None:
        from pathlib import Path

        self.state.output_staging = Path(value) if value else None
        self._show_errors()
        self.on_change()

    def _target_changed(self) -> None:
        self.state.output_target_root = self.target_var.get() or None
        self._show_errors()
        self.on_change()

    def _show_errors(self) -> None:
        errors = self.state.validation_errors(self.step_id)
        self.error_label.configure(text=_join_messages(errors))

    def refresh(self) -> None:
        self.staging_picker.value = str(self.state.output_staging) if self.state.output_staging else ""
        # ``target_var`` is write-traced (_target_changed), so only assign it
        # when it would actually change -- otherwise the trace's on_change()
        # re-enters refresh() on every call, once per unrelated state update.
        current = self.state.output_target_root or ""
        if self.target_var.get() != current:
            self.target_var.set(current)
        self._show_errors()


class WorkflowView(BaseStepView):
    """Step 4: four equal-weight options, none preselected (section 3)."""

    step_id = model_mod.STEP_WORKFLOW

    _LABELS = {
        model_mod.WORKFLOW_BUILD_ONLY: "Build only",
        model_mod.WORKFLOW_MANUAL: "Build + manual transfer",
        model_mod.WORKFLOW_USB: "Build + USB ADB",
        model_mod.WORKFLOW_WIRELESS: "Build + wireless ADB",
    }

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Workflow", "Choose one. None is preselected.").pack(anchor="w")
        self.var = tk.StringVar(self, value="")
        row = ttk.Frame(self)
        row.pack(fill="x", pady=4)
        for workflow in model_mod.WORKFLOWS:
            ttk.Radiobutton(
                row,
                text=self._LABELS[workflow],
                variable=self.var,
                value=workflow,
                command=self._changed,
            ).pack(side="left", padx=6)
        self.error_label = ttk.Label(self, text="")
        self.error_label.pack(anchor="w")

    def _changed(self) -> None:
        self.state.workflow = self.var.get() or None
        self._show_errors()
        self.on_change()

    def _show_errors(self) -> None:
        errors = self.state.validation_errors(self.step_id)
        self.error_label.configure(text=_join_messages(errors))

    def refresh(self) -> None:
        self.var.set(self.state.workflow or "")
        self._show_errors()


class ReviewView(BaseStepView):
    step_id = model_mod.STEP_REVIEW

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Review", "Summary of every value and its source.").pack(anchor="w")
        self.details = DetailsPane(self)
        self.details.pack(fill="both", expand=True)

    def refresh(self) -> None:
        lines = [
            f"workspace: {self.state.workspace}",
            f"source.config: {self.state.sources_config}",
            f"build.compatibility: {self.state.clearance_path}",
            f"build.atlas_policy: {self.state.atlas_policy}",
            f"output.staging: {self.state.output_staging}",
            f"layout.target_root: {self.state.output_target_root}",
            f"workflow: {self.state.workflow}",
        ]
        if self.state.workspace is not None:
            config_path = backend_mod.workspace_config_path(self.state)
            lines.append(f"generated TOML (written when Build starts): {config_path}")
            lines.append(f'equivalent CLI: tom.exe build --config "{config_path}"')
        self.details.set_text("\n".join(lines))


class BuildView(BaseStepView):
    step_id = model_mod.STEP_BUILD
    STAGES = (
        "inventory", "mobile-config", "texture-plan", "atlas", "textures", "assemble", "bundle",
    )

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Build", "Progress, cancel.").pack(anchor="w")
        self.progress = ProgressPanel(self, self.STAGES)
        self.progress.pack(fill="both", expand=True)
        self.cancel_button = ttk.Button(self, text="Cancel")
        self.cancel_button.pack(anchor="e")

    def apply_event(self, event: dict) -> None:
        kind = event.get("event")
        stage = event.get("stage", "")
        if kind == "stage_started":
            self.progress.set_stage_state(stage, "resumed" if event.get("resumed") else "running")
        elif kind == "stage_finished":
            self.progress.set_stage_state(stage, "done")
        elif kind == "items":
            self.progress.set_items(stage, event.get("done", 0), event.get("total", 0))


class ResultView(BaseStepView):
    """Step 7: renders deployment_blockers verbatim (section 3, 3.1)."""

    step_id = model_mod.STEP_RESULT

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Result", "Bundle, warnings, limitations, deployment blockers.").pack(anchor="w")
        self.summary_label = ttk.Label(self, text="")
        self.summary_label.pack(anchor="w")
        self.blockers_label = ttk.Label(self, text="", style="Disabled.TLabel")
        self.blockers_label.pack(anchor="w")
        self.details = DetailsPane(self)
        self.details.pack(fill="both", expand=True)

    def refresh(self) -> None:
        result = self.state.last_build_result or {}
        self.summary_label.configure(
            text=(
                f"files: {result.get('files', 0)}  bytes: {result.get('bytes', 0)}  "
                f"digest: {result.get('payload_digest', '')}  "
                "transfer performed: no  runtime verified: no"
            )
        )
        blockers = result.get("deployment_blockers") or []
        if blockers:
            self.blockers_label.configure(
                text="Deployment blockers present; this bundle is not deployable to a device until resolved."
            )
        else:
            self.blockers_label.configure(text="No deployment blockers.")
        lines = []
        for item in blockers:
            lines.append(f"{item.get('code')}: {item.get('detail')}")
            for sample in item.get("samples", [])[:5]:
                lines.append(f"  - {sample}")
        self.details.set_text("\n".join(lines))


class DeviceView(BaseStepView):
    """Step 8: explicit selection; unauthorized/offline shown but disabled."""

    step_id = model_mod.STEP_DEVICE

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Device", "Explicit selection. Nothing is preselected.").pack(anchor="w")
        self.rows_frame = ttk.Frame(self)
        self.rows_frame.pack(fill="both", expand=True)
        self.connect_var = tk.StringVar(self, value="")
        connect_row = ttk.Frame(self)
        connect_row.pack(fill="x", pady=4)
        ttk.Label(connect_row, text="Connect host:port").pack(side="left")
        ttk.Entry(connect_row, textvariable=self.connect_var).pack(side="left", fill="x", expand=True)
        ttk.Button(connect_row, text="Connect").pack(side="left")
        ttk.Button(connect_row, text="Refresh").pack(side="left")
        self.confirm_var = tk.BooleanVar(self, value=False)
        self.confirm_check = ttk.Checkbutton(
            self, text="I confirm this is the correct device", variable=self.confirm_var,
            command=self._confirm_changed,
        )
        self.confirm_check.pack(anchor="w")
        self.baseline_ack_var = tk.BooleanVar(self, value=False)
        self.baseline_ack_check = ttk.Checkbutton(
            self, text="", variable=self.baseline_ack_var,
            command=self._baseline_ack_changed,
        )
        self.baseline_note = ttk.Label(
            self, text="", style="Disabled.TLabel", wraplength=560, justify="left"
        )
        self._rows: list = []

    def refresh(self) -> None:
        result = self.state.last_build_result or {}
        blockers = result.get("deployment_blockers") or []
        self.baseline_ack_check.pack_forget()
        self.baseline_note.pack_forget()
        if not blockers:
            self.baseline_ack_var.set(False)
            return
        lines = [f"{item.get('code')}: {item.get('detail')}" for item in blockers]
        if not model_mod.baseline_deployment_blockers(blockers):
            # A real finding is not an acknowledgment item: show it, but do
            # not offer the baseline checkbox that would imply it can be
            # overridden.
            self.baseline_ack_var.set(False)
            self.baseline_note.configure(
                text=(
                    "This build has deployment blockers that no acknowledgment "
                    "can override. Fix the profile and rebuild before selecting "
                    "a device:\n" + "\n".join(lines)
                )
            )
            self.baseline_note.pack(anchor="w", fill="x")
            return
        self.baseline_ack_check.configure(
            text=(
                "I acknowledge these static-audit limitations, which no "
                "preflight check can resolve, before deploying to a device:\n"
                + "\n".join(lines)
            )
        )
        self.baseline_ack_var.set(self.state.baseline_limitations_acknowledged())
        self.baseline_ack_check.pack(anchor="w", fill="x")

    def set_rows(self, rows) -> None:
        for widget in self.rows_frame.winfo_children():
            widget.destroy()
        self._rows = list(rows)
        self.var = tk.StringVar(self, value="")
        for index, row in enumerate(self._rows):
            selectable, reason = validate.device_selectable(row)
            text = f"{row.adb_serial}  {row.route}  {row.state}  {row.model}"
            if not selectable:
                text += f"  (not selectable: {reason})"
            ttk.Radiobutton(
                self.rows_frame,
                text=text,
                variable=self.var,
                value=row.adb_serial,
                state="normal" if selectable else "disabled",
                command=self._selected,
            ).grid(row=index, column=0, sticky="w")

    def _selected(self) -> None:
        serial = self.var.get() or None
        if serial is not None and self.state.device_transport is not None:
            row = next((r for r in self._rows if r.adb_serial == serial), None)
            if row is not None:
                mismatch = validate.transport_mismatch_errors(row, self.state.device_transport)
                if mismatch:
                    self.state.warnings = mismatch
                    self.var.set("")
                    self.state.device_serial = None
                    self.state.device_identity_confirmed = False
                    self.state.set_baseline_limitations_acknowledged(False)
                    self.confirm_var.set(False)
                    self.baseline_ack_var.set(False)
                    self.on_change()
                    return
        self.state.device_serial = serial
        self.state.device_identity_confirmed = False
        self.state.set_baseline_limitations_acknowledged(False)
        self.confirm_var.set(False)
        self.baseline_ack_var.set(False)
        self.on_change()

    def _confirm_changed(self) -> None:
        self.state.device_identity_confirmed = bool(self.confirm_var.get())
        self.on_change()

    def _baseline_ack_changed(self) -> None:
        self.state.set_baseline_limitations_acknowledged(bool(self.baseline_ack_var.get()))
        self.on_change()


class TransferView(BaseStepView):
    """Step 9: replacement confirmation defaults to Cancel (section 3)."""

    step_id = model_mod.STEP_TRANSFER

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Transfer", "Verification choice, then apply.").pack(anchor="w")
        self.verification_var = tk.StringVar(self, value=state.transfer_verification)
        row = ttk.Frame(self)
        row.pack(fill="x", pady=4)
        ttk.Radiobutton(row, text="sizes", variable=self.verification_var, value="sizes", command=self._changed).pack(side="left")
        ttk.Radiobutton(row, text="full (opt-in)", variable=self.verification_var, value="full", command=self._changed).pack(side="left")
        self.progress_label = ttk.Label(self, text="")
        self.progress_label.pack(anchor="w")

    def _changed(self) -> None:
        self.state.transfer_verification = self.verification_var.get()
        self.on_change()

    def show_replacement_confirmation(self, prompt: str) -> bool:
        """Modal; default button is Cancel (section 3)."""

        dialog = tk.Toplevel(self)
        dialog.title("Confirm replacement")
        ttk.Label(dialog, text=prompt, wraplength=400).pack(padx=12, pady=12)
        result = {"value": False}

        def accept() -> None:
            result["value"] = True
            dialog.destroy()

        def cancel() -> None:
            result["value"] = False
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.pack(pady=8)
        cancel_button = ttk.Button(buttons, text="Cancel", command=cancel)
        cancel_button.pack(side="right", padx=4)
        ttk.Button(buttons, text="Replace", command=accept).pack(side="right")
        cancel_button.focus_set()
        dialog.grab_set()
        dialog.wait_window()
        return result["value"]


class DoneView(BaseStepView):
    step_id = model_mod.STEP_DONE

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent, state, on_change)
        StepHeader(self, "Done", "Route, target, verification achieved.").pack(anchor="w")
        self.details = DetailsPane(self)
        self.details.pack(fill="both", expand=True)

    def refresh(self) -> None:
        report = self.state.last_deploy_report or {}
        lines = [
            f"route: {report.get('route', '')}",
            f"target: {report.get('target', '')}",
            f"game_root: {report.get('game_root', '')}",
            f"config_root: {report.get('config_root', '')}",
            f"verification_achieved: {report.get('verification_achieved', '')}",
            "runtime verified: no",
        ]
        self.details.set_text("\n".join(lines))


STAGE_LABELS: dict[str, str] = {
    "inventory": "Scanning your files",
    "mobile-config": "Writing phone settings",
    "texture-plan": "Planning image sizes",
    "atlas": "Preparing shared textures",
    "textures": "Optimizing textures",
    "assemble": "Assembling the package",
    "bundle": "Finishing the package",
}


class PhaseView(ttk.Frame):
    """A top-level phase (Setup / Build / Transfer & Finish).

    Each phase shows plain-language controls by default and keeps the
    existing, unchanged per-step views (``WorkspaceView``, ``SourcesView``,
    ...) alive underneath an "Advanced" expander, so every value they can set
    stays reachable and every validation rule stays exactly as it was.
    """

    phase: str = ""

    def __init__(self, parent: tk.Misc, state: WizardState, on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self.state = state
        self.on_change = on_change

    def refresh(self) -> None:
        """Called whenever the wizard re-renders this phase."""

    def is_complete(self) -> bool:
        return all(self.state.is_valid(step) for step in model_mod.phase_steps(self.phase))


class SetupPhaseView(PhaseView):
    """Locate -> Workflow -> Review & start, in plain language.

    Writes the exact same ``WizardState`` fields the Advanced panel's
    ``WorkspaceView``/``SourcesView``/``InputsView``/``OutputView``/
    ``WorkflowView``/``ReviewView`` read, so nothing here is a parallel
    source of truth.
    """

    phase = model_mod.PHASE_SETUP
    _MICRO_LOCATE, _MICRO_WORKFLOW, _MICRO_CONFIRM = range(3)

    def __init__(
        self,
        parent: tk.Misc,
        state: WizardState,
        on_change: Callable[[], None],
        *,
        run_audit: Callable[[], None],
        on_continue: Callable[[], None],
    ) -> None:
        super().__init__(parent, state, on_change)
        self._run_audit_cb = run_audit
        self._on_continue = on_continue
        self._micro = self._MICRO_LOCATE
        self._audit_started_for: tuple[object, object] | None = None

        nav = ttk.Frame(self, padding=(0, 12))
        nav.pack(side="bottom", fill="x")
        self.micro_back = ttk.Button(nav, text="Back", command=self._micro_step_back)
        self.micro_back.pack(side="left")
        self.micro_next = ttk.Button(
            nav, text="Continue", style="Primary.TButton", command=self._micro_step_next
        )
        self.micro_next.pack(side="right")
        self.advanced = CollapsiblePane(self, "Advanced settings")
        self.advanced.pack(side="bottom", fill="x", pady=(10, 4))
        self._build_advanced(self.advanced.body)
        self.body = ttk.Frame(self)
        self.body.pack(fill="both", expand=True)
        self._build_locate(self.body)
        self._build_workflow(self.body)
        self._build_confirm(self.body)

        self._show_micro(self._MICRO_LOCATE)

    # -- locate ------------------------------------------------------------
    def _build_locate(self, parent: tk.Misc) -> None:
        self.locate_frame = ttk.Frame(parent)
        StepHeader(self.locate_frame, "Find your installation",
                   "Choose your files and where to save the mobile build.", level="page").pack(fill="x", pady=(0, 16))

        game = ttk.Frame(self.locate_frame, style="Card.TFrame", padding=16)
        game.pack(fill="x", pady=(0, 12))
        ttk.Label(game, text="Game and mods", style="CardHeading.TLabel").pack(anchor="w")
        ttk.Label(game, text="Find the installed OpenMW profile and Total Overhaul.",
                  style="CardHint.TLabel", wraplength=450, justify="left").pack(anchor="w", pady=(2, 8))
        game_actions = ttk.Frame(game, style="CardRow.TFrame")
        game_actions.pack(fill="x")
        self.find_automatically_button = ttk.Button(
            game_actions, text="Find automatically", command=self._find_automatically,
        )
        self.find_automatically_button.pack(side="left")
        ttk.Button(game_actions, text="Browse...", command=self._browse_profile).pack(side="left", padx=(8, 0))
        self.sources_label = ttk.Label(game, text="", style="CardText.TLabel", wraplength=450, justify="left")
        self.sources_label.pack(anchor="w", pady=(8, 0))
        self.candidates_frame = ttk.Frame(game)
        self.candidates_frame.pack(fill="x", pady=(4, 0))

        workspace = ttk.Frame(self.locate_frame, style="Card.TFrame", padding=16)
        workspace.pack(fill="x")
        ttk.Label(workspace, text="Save location", style="CardHeading.TLabel").pack(anchor="w")
        ttk.Label(workspace, text="The finished files and temporary build files go here.",
                  style="CardHint.TLabel", wraplength=450, justify="left").pack(anchor="w", pady=(2, 8))
        self.workspace_label = ttk.Label(workspace, text="", style="CardText.TLabel", wraplength=450, justify="left")
        self.workspace_label.pack(anchor="w")
        ws_row = ttk.Frame(workspace, style="CardRow.TFrame")
        ws_row.pack(fill="x", pady=(8, 0))
        self.use_suggested_workspace_button = ttk.Button(
            ws_row, text="Use recommended location", command=self._use_suggested_workspace
        )
        self.use_suggested_workspace_button.pack(side="left")
        self.browse_workspace_button = ttk.Button(
            ws_row, text="Browse...", command=self._browse_workspace
        )
        self.browse_workspace_button.pack(side="left", padx=(8, 0))
        self.locate_error = ttk.Label(self.locate_frame, text="", style="Hint.TLabel", wraplength=450, justify="left")
        self.locate_error.pack(anchor="w", pady=(8, 0))
        self.resume_hint = ttk.Label(
            self.locate_frame, text="", style="Hint.TLabel", wraplength=450, justify="left"
        )
        self.resume_hint.pack(anchor="w", pady=(4, 0))

    def _browse_profile(self) -> None:
        from tkinter import filedialog
        value = filedialog.askopenfilename(title="Choose your OpenMW configuration",
                                           filetypes=[("OpenMW configuration", "openmw.cfg"), ("All files", "*.*")])
        if value:
            self.state.sources_config = Path(value)
            self._refresh_locate()
            self._find_total_overhaul()
            self.on_change()

    def _use_suggested_workspace(self) -> None:
        self.state.workspace = Path.home() / "Documents" / "TOM Workspace"
        self._refresh_locate()
        self.on_change()

    def _browse_workspace(self) -> None:
        from tkinter import filedialog

        value = filedialog.askdirectory()
        if value:
            self.state.workspace = Path(value)
            self._refresh_locate()
            self.on_change()

    def _find_automatically(self) -> None:
        for widget in self.candidates_frame.winfo_children():
            widget.destroy()
        candidates = discovery_mod.find_morrowind_candidates()
        if not candidates:
            ttk.Label(
                self.candidates_frame,
                text="Nothing found in the usual places. Use Advanced below to browse manually.",
                wraplength=520,
                justify="left",
            ).pack(anchor="w")
            return
        ttk.Label(self.candidates_frame, text="Found:", style="Subtitle.TLabel").pack(anchor="w")
        for candidate in candidates:
            row = ttk.Frame(self.candidates_frame)
            row.pack(fill="x", pady=3)
            # The button is packed *before* the label: pack() allocates cavity
            # space in packing order regardless of "side", so packing the
            # wrapping, expanding label first let it claim space the fixed
            # -width button then had to shrink into below its own requested
            # width (confirmed at the 760px minimum window: the button
            # rendered as the single clipped word "This").
            ttk.Button(
                row,
                text="This looks right",
                style="Primary.TButton",
                command=lambda c=candidate: self._confirm_morrowind(c),
            ).pack(side="right")
            ttk.Label(row, text=_elide_middle(candidate.evidence, 90), wraplength=420, justify="left").pack(
                side="left", fill="x", expand=True
            )

    def _confirm_morrowind(self, candidate: discovery_mod.Candidate) -> None:
        cfg = candidate.path / "openmw.cfg"
        self.state.sources_config = cfg if cfg.is_file() else candidate.path
        self._refresh_locate()
        self._find_total_overhaul()
        self.on_change()

    def _find_total_overhaul(self) -> None:
        if self.state.sources_config is None:
            return
        roots = discovery_mod.search_roots_from_config(self.state.sources_config)
        matches = discovery_mod.find_total_overhaul_candidates(roots)
        for widget in self.candidates_frame.winfo_children():
            widget.destroy()
        if not matches:
            ttk.Label(
                self.candidates_frame,
                text='Morrowind confirmed. No folder named "Total Overhaul" was found among '
                "its configured data folders; use Advanced to set the mod folder manually "
                "if you have one.",
                wraplength=520,
                justify="left",
            ).pack(anchor="w")
            return
        ttk.Label(
            self.candidates_frame, text="Likely Total Overhaul mod folder:", style="Subtitle.TLabel"
        ).pack(anchor="w")
        for candidate in matches:
            row = ttk.Frame(self.candidates_frame)
            row.pack(fill="x", pady=3)
            ttk.Button(
                row,
                text="This looks right",
                style="Primary.TButton",
                command=lambda c=candidate: self._confirm_total_overhaul(c),
            ).pack(side="right")
            ttk.Label(row, text=_elide_middle(candidate.evidence, 90), wraplength=420, justify="left").pack(
                side="left", fill="x", expand=True
            )

    def _confirm_total_overhaul(self, candidate: discovery_mod.Candidate) -> None:
        self.state.sources_mod_root = candidate.path
        self._refresh_locate()
        self.on_change()

    def _refresh_locate(self) -> None:
        workspace_text = str(self.state.workspace) if self.state.workspace else "No location selected"
        self.workspace_label.configure(text=_elide_middle(workspace_text))
        config_text = str(self.state.sources_config) if self.state.sources_config else "Not selected"
        mod_text = str(self.state.sources_mod_root) if self.state.sources_mod_root else "Not selected"
        self.sources_label.configure(
            text=(
                f"OpenMW profile: {_elide_middle(config_text)}\n"
                f"Total Overhaul: {_elide_middle(mod_text)}"
            )
        )
        errors: list[str] = []
        if self.state.workspace is not None:
            errors += validate.workspace_errors(self.state.workspace)
        else:
            errors.append("Choose where to save the build.")
        if self.state.sources_config is not None:
            errors += validate.source_config_errors(
                self.state.sources_config,
                base_config=self.state.sources_base_config,
                settings=self.state.sources_settings,
            )
        else:
            errors.append("Find or browse for your OpenMW profile.")
        self.locate_error.configure(text=_join_messages(errors))
        if self.state.last_build_result is not None:
            self.resume_hint.configure(
                text="A previous build already exists for this workspace. Nothing restarts "
                "automatically -- go to Build and click Build again to resume where it left off."
            )
        else:
            self.resume_hint.configure(text="")

    # -- workflow ------------------------------------------------------------
    _WORKFLOW_CARDS = (
        (model_mod.WORKFLOW_BUILD_ONLY, "Build only",
         "Create the optimized files on this PC. Nothing is sent anywhere."),
        (model_mod.WORKFLOW_MANUAL, "Build, then I'll copy it myself",
         "Create the files; you copy them to your phone however you like."),
        (model_mod.WORKFLOW_USB, "Build, then send over USB",
         "Create the files, then send them to your phone over a USB cable."),
        (model_mod.WORKFLOW_WIRELESS, "Build, then send over Wi-Fi",
         "Create the files, then send them to your phone wirelessly."),
    )

    def _build_workflow(self, parent: tk.Misc) -> None:
        self.workflow_frame = ttk.Frame(parent)
        StepHeader(self.workflow_frame, "Choose a transfer method",
                   "Decide how you want to use the finished files.", level="page").pack(fill="x", pady=(0, 12))
        self.workflow_var = tk.StringVar(self, value=self.state.workflow or "")
        for value, title, desc in self._WORKFLOW_CARDS:
            card = OptionCard(
                self.workflow_frame,
                self.workflow_var,
                value,
                title,
                desc,
                command=self._workflow_changed,
            )
            card.pack(anchor="w", fill="x", pady=4)
        self.workflow_error = ttk.Label(
            self.workflow_frame, text="", style="Hint.TLabel", wraplength=560, justify="left"
        )
        self.workflow_error.pack(anchor="w", pady=(6, 0))

    def _workflow_changed(self) -> None:
        self.state.workflow = self.workflow_var.get() or None
        self.workflow_error.configure(
            text=_join_messages(self.state.validation_errors(model_mod.STEP_WORKFLOW))
        )
        self.on_change()

    # -- confirm / review ------------------------------------------------------------
    def _build_confirm(self, parent: tk.Misc) -> None:
        self.confirm_frame = ttk.Frame(parent)
        StepHeader(self.confirm_frame, "Review your setup",
                   "Check compatibility and choose the texture options.", level="page").pack(fill="x", pady=(0, 12))

        self.audit_status = ttk.Label(self.confirm_frame, text="", wraplength=560, justify="left")
        self.audit_status.pack(anchor="w", pady=(2, 8))

        ttk.Label(self.confirm_frame, text="Textures:", style="Subtitle.TLabel").pack(anchor="w")
        self.atlas_var = tk.StringVar(self, value=self.state.atlas_policy or "")
        ttk.Radiobutton(
            self.confirm_frame,
            text="Keep original textures (recommended — no extra tools needed)",
            variable=self.atlas_var,
            value=model_mod.ATLAS_KEEP_ORIGINAL,
            command=self._atlas_changed,
        ).pack(anchor="w")
        ttk.Radiobutton(
            self.confirm_frame,
            text="Advanced: byte-identical shared textures (needs a specific texconv tool)",
            variable=self.atlas_var,
            value=model_mod.ATLAS_PINNED_REQUIRED,
            command=self._atlas_changed,
        ).pack(anchor="w")
        self.texconv_row = ttk.Frame(self.confirm_frame)
        self.texconv_picker = PathPicker(self.texconv_row, "texconv.exe", on_change=self._texconv_changed)
        self.texconv_picker.pack(fill="x")
        self.texconv_help = ttk.Label(
            self.texconv_row,
            text=(
                f"Must match the pinned build exactly "
                f"(sha256 {validate.PINNED_TEXCONV_SHA256[:16]}...). Get it from the project's "
                "release page and point this at the .exe; a mismatch is refused, nothing is built "
                "with the wrong encoder."
            ),
            style="Disabled.TLabel",
            wraplength=520,
            justify="left",
        )
        self.texconv_help.pack(anchor="w")

        self.target_note = ttk.Label(
            self.confirm_frame,
            text="Files will go into a Total Overhaul folder on your phone. "
            "Change the folder in Advanced if you need to.",
            style="Hint.TLabel",
            wraplength=560,
            justify="left",
        )
        self.target_note.pack(anchor="w", pady=(6, 0))

        self.confirm_error = ttk.Label(
            self.confirm_frame, text="", style="Hint.TLabel", wraplength=560, justify="left"
        )
        self.confirm_error.pack(anchor="w", pady=(4, 0))
        self.start_button = ttk.Button(
            self.confirm_frame,
            text="Continue to Build",
            style="Primary.TButton",
            command=self._continue,
        )
        # The persistent footer provides the one primary action.

    def _atlas_changed(self) -> None:
        self.state.atlas_policy = self.atlas_var.get() or None
        self.texconv_row.pack(fill="x") if self.state.atlas_policy == model_mod.ATLAS_PINNED_REQUIRED else self.texconv_row.pack_forget()
        self._refresh_confirm_errors()
        self.on_change()

    def _texconv_changed(self, value: str) -> None:
        self.state.texconv_path = Path(value) if value else None
        self._refresh_confirm_errors()
        self.on_change()

    def _continue(self) -> None:
        if self.is_complete():
            self._on_continue()

    def _refresh_confirm_errors(self) -> None:
        errors: list[str] = []
        errors += self.state.validation_errors(model_mod.STEP_INPUTS)
        errors += self.state.validation_errors(model_mod.STEP_OUTPUT)
        self.confirm_error.configure(text=_join_messages(errors))
        self.start_button.configure(state="normal" if self.is_complete() else "disabled")
        self._refresh_navigation()

    def _maybe_run_audit(self) -> None:
        key = (self.state.sources_config, self.state.workspace)
        if self.state.sources_config is None or self.state.workspace is None:
            return
        if self.state.clearance_path is not None and self.state.clearance_path.is_file():
            return
        if self._audit_started_for == key:
            return
        self._audit_started_for = key
        self.audit_status.configure(style="TLabel", text="Checking compatibility automatically...")
        self._run_audit_cb()

    def on_audit_started(self) -> None:
        self.audit_status.configure(style="TLabel", text="Checking compatibility automatically...")

    def on_audit_done(self, result: object = None, error: BaseException | None = None) -> None:
        if error is not None:
            self.audit_status.configure(
                style="Error.TLabel",
                text=f"The automatic compatibility check could not finish: {error}. "
                "See Advanced for details, or fix the game configuration and try again.",
            )
            self._audit_started_for = None
            return
        verified = getattr(result, "verified_count", None)
        blocked = getattr(result, "blocked_count", None)
        unknown = getattr(result, "unknown_count", None)
        if blocked:
            self.audit_status.configure(
                style="Error.TLabel",
                text=f"Compatibility check finished: {blocked} item(s) are blocked. "
                "See Advanced for the details before continuing.",
            )
        elif unknown:
            self.audit_status.configure(
                style="TLabel",
                text=f"Compatibility check finished: {verified} verified, {unknown} unresolved. "
                "See Advanced for details.",
            )
        else:
            self.audit_status.configure(
                style="Success.TLabel",
                text=f"Compatibility check finished: {verified} item(s) verified, no blockers.",
            )
        self._refresh_confirm_errors()

    # -- advanced ------------------------------------------------------------
    def _build_advanced(self, parent: tk.Misc) -> None:
        self.adv_workspace = WorkspaceView(parent, self.state, self.on_change)
        self.adv_workspace.pack(fill="x", pady=4)
        self.adv_sources = SourcesView(parent, self.state, self.on_change)
        self.adv_sources.pack(fill="x", pady=4)
        self.adv_inputs = InputsView(parent, self.state, self.on_change)
        self.adv_inputs.pack(fill="x", pady=4)
        self.adv_output = OutputView(parent, self.state, self.on_change)
        self.adv_output.pack(fill="x", pady=4)
        self.adv_workflow = WorkflowView(parent, self.state, self.on_change)
        self.adv_workflow.pack(fill="x", pady=4)
        self.adv_review = ReviewView(parent, self.state, self.on_change)
        self.adv_review.pack(fill="both", expand=True, pady=4)

    def _refresh_advanced(self) -> None:
        for view in (
            self.adv_workspace, self.adv_sources, self.adv_inputs,
            self.adv_output, self.adv_workflow, self.adv_review,
        ):
            view.refresh()

    # -- micro-step nav ------------------------------------------------------------
    def _show_micro(self, index: int) -> None:
        self._micro = index
        for frame in (self.locate_frame, self.workflow_frame, self.confirm_frame):
            frame.pack_forget()
        frame = (self.locate_frame, self.workflow_frame, self.confirm_frame)[index]
        frame.pack(fill="both", expand=True)
        self.micro_back.configure(state="normal" if index > 0 else "disabled")
        self._refresh_navigation()
        if index == self._MICRO_CONFIRM:
            if self.state.output_staging is None and self.state.workspace is not None:
                self.state.output_staging = self.state.workspace / "build"
            if not self.state.output_target_root:
                self.state.output_target_root = "/storage/emulated/0/TOM/OpenMW"
            if self.state.atlas_policy:
                self.atlas_var.set(self.state.atlas_policy)
            self._refresh_confirm_errors()
            self._maybe_run_audit()

    def _refresh_navigation(self) -> None:
        if self._micro == self._MICRO_LOCATE:
            valid = self.state.is_valid(model_mod.STEP_WORKSPACE) and self.state.is_valid(model_mod.STEP_SOURCES)
            label = "Continue"
        elif self._micro == self._MICRO_WORKFLOW:
            valid = self.state.is_valid(model_mod.STEP_WORKFLOW)
            label = "Continue"
        else:
            valid = self.is_complete()
            label = "Continue to build"
        self.micro_next.configure(text=label, state="normal" if valid else "disabled")

    def _micro_step_next(self) -> None:
        if self.micro_next.instate(["disabled"]):
            return
        if self._micro == self._MICRO_CONFIRM:
            self._continue()
        else:
            self._show_micro(self._micro + 1)

    def _micro_step_back(self) -> None:
        if self._micro > 0:
            self._show_micro(self._micro - 1)

    def refresh(self) -> None:
        self._refresh_locate()
        self._refresh_advanced()
        if self._micro == self._MICRO_CONFIRM:
            self._refresh_confirm_errors()
        self._refresh_navigation()


class BuildPhaseView(PhaseView):
    """Plain progress + an Advanced pane with the raw stage list."""

    phase = model_mod.PHASE_BUILD
    STAGES = BuildView.STAGES

    def __init__(
        self,
        parent: tk.Misc,
        state: WizardState,
        on_change: Callable[[], None],
        *,
        on_build: Callable[[], None],
        on_cancel: Callable[[], None],
    ) -> None:
        super().__init__(parent, state, on_change)
        self._on_build = on_build
        self._on_cancel = on_cancel
        self._build_started_at: float | None = None
        self._elapsed_after_id: str | None = None

        StepHeader(
            self, "Build", "Create the optimized files for your phone.", level="page"
        ).pack(anchor="w", fill="x")

        self.summary_label = ttk.Label(self, text="", wraplength=560, justify="left")
        self.summary_label.pack(anchor="w", pady=(0, 6))

        self.plain_status = ttk.Label(self, text="Ready to build.", wraplength=560, justify="left")
        self.plain_status.pack(anchor="w")

        # A real progress indicator visible without opening Advanced: the
        # full per-stage breakdown stays in Advanced, but *some* visible
        # motion belongs in the default view while a build runs.
        self.progress_bar = ttk.Progressbar(self, mode="indeterminate", style="Accent.Horizontal.TProgressbar")

        row = ttk.Frame(self)
        row.pack(fill="x", pady=6)
        self.build_button = ttk.Button(
            row, text="Build", style="Primary.TButton", command=self._on_build
        )
        self.build_button.pack(side="left")
        self.cancel_button = ttk.Button(row, text="Cancel", command=self._on_cancel, state="disabled")
        self.cancel_button.pack(side="left", padx=4)

        self.result_label = ttk.Label(self, text="", wraplength=560, justify="left")
        self.result_label.pack(anchor="w", pady=(6, 0))

        self.advanced = CollapsiblePane(self, "Advanced: stage list and raw diagnostics")
        self.advanced.pack(fill="both", expand=True, pady=(8, 0))
        self.progress = ProgressPanel(self.advanced.body, self.STAGES, labels=STAGE_LABELS)
        self.progress.pack(fill="both", expand=True)
        self.details = DetailsPane(self.advanced.body)
        self.details.pack(fill="both", expand=True, pady=(6, 0))

    def set_building(self, building: bool) -> None:
        self.build_button.configure(state="disabled" if building else "normal")
        self.cancel_button.configure(state="normal" if building else "disabled")
        if building:
            self.plain_status.configure(
                style="TLabel", text="Building... this can take a while for a large profile."
            )
            self.result_label.configure(text="")
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.pack(fill="x", pady=(0, 6), before=self.plain_status)
            self.progress_bar.start(12)
            self._build_started_at = time.monotonic()
            self.progress.set_elapsed(0.0)
            self._tick_elapsed()
        else:
            self.progress_bar.stop()
            self.progress_bar.pack_forget()
            self._build_started_at = None
            if self._elapsed_after_id is not None:
                self.after_cancel(self._elapsed_after_id)
                self._elapsed_after_id = None

    def _tick_elapsed(self) -> None:
        if self._build_started_at is None:
            return
        self.progress.set_elapsed(time.monotonic() - self._build_started_at)
        self._elapsed_after_id = self.after(500, self._tick_elapsed)

    def apply_event(self, event: dict) -> None:
        kind = event.get("event")
        stage = event.get("stage", "")
        if kind == "stage_started":
            self.progress.set_stage_state(stage, "resumed" if event.get("resumed") else "running")
            label = STAGE_LABELS.get(stage, stage)
            self.plain_status.configure(text=f"Building... {label.lower()}.")
            self.progress_bar.stop()
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.start(12)
        elif kind == "stage_finished":
            self.progress.set_stage_state(stage, "done")
        elif kind == "items":
            self.progress.set_items(stage, event.get("done", 0), event.get("total", 0))
            total = event.get("total", 0)
            if total > 0:
                self.progress_bar.stop()
                self.progress_bar.configure(mode="determinate", maximum=total, value=event.get("done", 0))

    def show_result(self, result: dict) -> None:
        self.state.last_build_result = result
        files = result.get("files", 0)
        blockers = result.get("deployment_blockers") or []
        self.summary_label.configure(
            text=f"Build finished: {files} files, {_format_bytes(result.get('bytes', 0))}."
        )
        if blockers and not model_mod.baseline_deployment_blockers(blockers):
            self.plain_status.configure(
                style="Error.TLabel",
                text="The build finished, but it found problems that must be fixed before this can "
                "go to a phone. See Advanced for details.",
            )
        elif blockers:
            self.plain_status.configure(
                style="TLabel",
                text="The build finished with known limitations that cannot be checked without a "
                "device. You will be asked to acknowledge them before sending to a phone.",
            )
        else:
            self.plain_status.configure(style="Success.TLabel", text="Build finished with no problems found.")
        lines = [f"files: {result.get('files', 0)}", f"bytes: {result.get('bytes', 0)}",
                  f"digest: {result.get('payload_digest', '')}"]
        for item in blockers:
            lines.append(f"{item.get('code')}: {item.get('detail')}")
            for sample in item.get("samples", [])[:5]:
                lines.append(f"  - {sample}")
        self.details.set_text("\n".join(lines))
        self.result_label.configure(
            style="Hint.TLabel",
            text="This build is ready. Choose Transfer & Finish above to continue, or Build again.",
        )

    def show_error(self, exc: BaseException) -> None:
        from .. import messages

        entry = messages.lookup(exc)
        self.plain_status.configure(
            style="Error.TLabel", text=f"{entry.title}: {entry.happened} {entry.next_action}"
        )
        self.details.set_text(messages.format_details(exc))
        # The failed/cancelled stage otherwise keeps showing "running"
        # forever (section 5.1: a failing stage emits no stage_finished),
        # which reads as a hung build rather than a stopped one.
        stage = getattr(exc, "stage", None)
        if stage:
            state = "cancelled" if getattr(exc, "code", None) == "cancelled" else "failed"
            self.progress.set_stage_state(stage, state)

    def refresh(self) -> None:
        pass


class TransferPhaseView(PhaseView):
    """Device selection, baseline acknowledgment, transfer and finish."""

    phase = model_mod.PHASE_TRANSFER

    def __init__(
        self,
        parent: tk.Misc,
        state: WizardState,
        on_change: Callable[[], None],
        *,
        on_refresh_devices: Callable[[], None],
        on_connect: Callable[[str], None],
        on_transfer: Callable[[], None],
    ) -> None:
        super().__init__(parent, state, on_change)
        self._on_refresh_devices = on_refresh_devices
        self._on_connect = on_connect
        self._on_transfer = on_transfer
        self._transferring = False

        StepHeader(
            self, "Transfer & Finish", "Pick your phone, then send the build.", level="page"
        ).pack(anchor="w", fill="x")

        self.plain_status = ttk.Label(self, text="", wraplength=560, justify="left")
        self.plain_status.pack(anchor="w", pady=(0, 6))

        # A real progress indicator visible without opening Advanced, same
        # pattern as BuildPhaseView.set_building: packed only while a
        # transfer is in flight.
        self.progress_bar = ttk.Progressbar(self, mode="determinate", style="Accent.Horizontal.TProgressbar")

        self.device_rows_frame = ttk.Frame(self)
        self.device_rows_frame.pack(fill="both", expand=True)
        self.device_var = tk.StringVar(self, value="")
        self._device_rows: list = []
        self._device_row_radios: list[tuple[ttk.Radiobutton, str]] = []

        connect_row = ttk.Frame(self)
        connect_row.pack(fill="x", pady=4)
        self.connect_var = tk.StringVar(self, value="")
        # pack() allocates cavity space in packing order, so the two fixed
        # -width buttons are packed first (from the right edge) to guarantee
        # their own requested width; at a narrow window, an Entry packed
        # ahead of them would otherwise claim its request first and squeeze
        # "Refresh devices" down below its own text's width (confirmed at
        # the 760px minimum: it rendered as a single clipped letter).
        self.refresh_button = ttk.Button(connect_row, text="Refresh devices", command=self._on_refresh_devices)
        self.refresh_button.pack(side="right", padx=4)
        self.connect_button = ttk.Button(
            connect_row, text="Connect", command=lambda: self._on_connect(self.connect_var.get())
        )
        self.connect_button.pack(side="right")
        ttk.Label(connect_row, text="Or connect wirelessly (host:port):").pack(side="left")
        self.connect_entry = ttk.Entry(connect_row, textvariable=self.connect_var)
        self.connect_entry.pack(side="left", fill="x", expand=True, padx=4)

        self.confirm_var = tk.BooleanVar(self, value=False)
        self.confirm_check = ttk.Checkbutton(
            self, text="I confirm this is the correct phone", variable=self.confirm_var, command=self._confirm_changed
        )
        self.confirm_check.pack(anchor="w")

        self.baseline_ack_var = tk.BooleanVar(self, value=False)
        self.baseline_ack_check = AcknowledgmentCheck(
            self, self.baseline_ack_var, command=self._baseline_ack_changed
        )

        self.transfer_error = ttk.Label(
            self, text="", style="Hint.TLabel", wraplength=560, justify="left"
        )
        self.transfer_error.pack(anchor="w", pady=(4, 0))
        self.transfer_button = ttk.Button(
            self, text="Send to phone", style="Primary.TButton", command=self._on_transfer
        )
        self.transfer_button.pack(anchor="e", pady=(8, 0))

        self.advanced = CollapsiblePane(self, "Advanced: verification level and raw diagnostics")
        self.advanced.pack(fill="both", expand=True, pady=(8, 0))
        self.verification_var = tk.StringVar(self, value=state.transfer_verification)
        ver_row = ttk.Frame(self.advanced.body)
        ver_row.pack(fill="x")
        ttk.Radiobutton(
            ver_row, text="sizes", variable=self.verification_var, value="sizes", command=self._verification_changed
        ).pack(side="left")
        ttk.Radiobutton(
            ver_row, text="full (opt-in, slower)", variable=self.verification_var, value="full",
            command=self._verification_changed,
        ).pack(side="left")
        self.details = DetailsPane(self.advanced.body)
        self.details.pack(fill="both", expand=True, pady=(6, 0))

    def _verification_changed(self) -> None:
        self.state.transfer_verification = self.verification_var.get()
        self.on_change()

    def set_rows(self, rows) -> None:
        for widget in self.device_rows_frame.winfo_children():
            widget.destroy()
        self._device_rows = list(rows)
        self._device_row_radios = []
        self.device_var = tk.StringVar(self, value="")
        if not rows:
            ttk.Label(
                self.device_rows_frame,
                text="No phone detected yet. Plug it in or connect wirelessly above, "
                "then Refresh devices.",
                style="Hint.TLabel",
                wraplength=560,
                justify="left",
            ).pack(anchor="w")
            return
        for index, row in enumerate(self._device_rows):
            selectable, reason = validate.device_selectable(row)
            text = f"{row.model or row.adb_serial}  ({row.route})"
            if not selectable:
                text += f"  -- not usable: {reason}"
            original_state = "normal" if selectable else "disabled"
            radio_row = RadioRow(
                self.device_rows_frame,
                self.device_var,
                row.adb_serial,
                text,
                state=original_state,
                command=self._selected,
            )
            radio_row.grid(row=index, column=0, sticky="w", pady=2)
            self._device_row_radios.append((radio_row.radio, original_state))
        if self._transferring:
            for radio, _ in self._device_row_radios:
                radio.configure(state="disabled")

    def _selected(self) -> None:
        serial = self.device_var.get() or None
        if serial is not None and self.state.device_transport is not None:
            row = next((r for r in self._device_rows if r.adb_serial == serial), None)
            if row is not None:
                mismatch = validate.transport_mismatch_errors(row, self.state.device_transport)
                if mismatch:
                    self.state.warnings = mismatch
                    self.device_var.set("")
                    self.state.device_serial = None
                    self._reset_confirmations()
                    self.on_change()
                    return
        self.state.device_serial = serial
        self._reset_confirmations()
        self.on_change()

    def _reset_confirmations(self) -> None:
        self.state.device_identity_confirmed = False
        self.state.set_baseline_limitations_acknowledged(False)
        self.confirm_var.set(False)
        self.baseline_ack_var.set(False)

    def _confirm_changed(self) -> None:
        self.state.device_identity_confirmed = bool(self.confirm_var.get())
        self.on_change()

    def _baseline_ack_changed(self) -> None:
        self.state.set_baseline_limitations_acknowledged(bool(self.baseline_ack_var.get()))
        self.on_change()

    def show_replacement_confirmation(self, prompt: str) -> bool:
        """Modal; default button is Cancel."""

        dialog = tk.Toplevel(self)
        dialog.title("Confirm replacement")
        ttk.Label(dialog, text=prompt, wraplength=400, justify="left").pack(padx=12, pady=12)
        result = {"value": False}

        def accept() -> None:
            result["value"] = True
            dialog.destroy()

        def cancel() -> None:
            result["value"] = False
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.pack(pady=8)
        cancel_button = ttk.Button(buttons, text="Cancel", command=cancel)
        cancel_button.pack(side="right", padx=4)
        ttk.Button(buttons, text="Replace", command=accept).pack(side="right")
        cancel_button.focus_set()
        dialog.grab_set()
        dialog.wait_window()
        return result["value"]

    def set_transferring(self, transferring: bool) -> None:
        self._transferring = transferring
        if transferring:
            self.transfer_button.configure(state="disabled")
            self.refresh_button.configure(state="disabled")
            self.connect_button.configure(state="disabled")
            self.connect_entry.configure(state="disabled")
            self.confirm_check.configure(state="disabled")
            self.baseline_ack_check.checkbutton.configure(state="disabled")
            for radio, _ in self._device_row_radios:
                radio.configure(state="disabled")
            self.plain_status.configure(
                style="TLabel", text="Sending to phone... this can take a while for a large build."
            )
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.pack(fill="x", pady=(0, 6), before=self.plain_status)
            self.progress_bar.start(12)
        else:
            self.progress_bar.stop()
            self.progress_bar.pack_forget()
            self.refresh_button.configure(state="normal")
            self.connect_button.configure(state="normal")
            self.connect_entry.configure(state="normal")
            self.confirm_check.configure(state="normal")
            self.baseline_ack_check.checkbutton.configure(state="normal")
            for radio, original_state in self._device_row_radios:
                radio.configure(state=original_state)
            # Recomputes transfer_button's enabled state and the baseline-ack
            # text/visibility from current validation, rather than guessing.
            self.refresh()

    def apply_event(self, event) -> None:
        if isinstance(event, dict):
            if event.get("event") == "transfer_progress":
                self.plain_status.configure(style="TLabel", text=str(event.get("detail", "Sending...")))
            return
        # packaging.deploy.Progress: files_done/files_total, bytes_done/bytes_total.
        files_done = getattr(event, "files_done", None)
        files_total = getattr(event, "files_total", None)
        bytes_done = getattr(event, "bytes_done", 0)
        bytes_total = getattr(event, "bytes_total", 0)
        if files_done is None or files_total is None:
            return
        if bytes_total > 0:
            self.progress_bar.stop()
            self.progress_bar.configure(mode="determinate", maximum=bytes_total, value=bytes_done)
        self.plain_status.configure(
            style="TLabel",
            text=f"Sending to phone... {files_done} of {files_total} files "
            f"({_format_bytes(bytes_done)} of {_format_bytes(bytes_total)}).",
        )

    def show_result(self, report: dict) -> None:
        self.state.last_deploy_report = report
        if report.get("transfer_complete"):
            self.plain_status.configure(
                style="Success.TLabel",
                text="Transfer finished. Verify the game on your phone before deleting anything.",
            )
        else:
            self.plain_status.configure(
                style="Error.TLabel", text="The transfer did not complete. See Advanced for details."
            )
        lines = [
            f"route: {report.get('route', '')}",
            f"target: {report.get('target', '')}",
            f"game_root: {report.get('game_root', '')}",
            f"verification_achieved: {report.get('verification_achieved', '')}",
        ]
        self.details.set_text("\n".join(lines))

    def show_error(self, exc: BaseException) -> None:
        from .. import messages

        entry = messages.lookup(exc)
        self.plain_status.configure(
            style="Error.TLabel", text=f"{entry.title}: {entry.happened} {entry.next_action}"
        )
        self.details.set_text(messages.format_details(exc))

    def refresh(self) -> None:
        result = self.state.last_build_result or {}
        blockers = result.get("deployment_blockers") or []
        self.baseline_ack_check.pack_forget()
        if not blockers:
            self.baseline_ack_var.set(False)
        elif not model_mod.baseline_deployment_blockers(blockers):
            self.baseline_ack_var.set(False)
            self.plain_status.configure(
                style="Error.TLabel",
                text="This build has problems that cannot be sent to a phone until fixed. "
                "Go back to Build and see Advanced there for details.",
            )
        else:
            lines = [f"{item.get('code')}: {item.get('detail')}" for item in blockers]
            self.baseline_ack_check.set_text(
                "I acknowledge these known, device-untestable limitations before sending "
                "to a phone:\n" + "\n".join(lines)
            )
            self.baseline_ack_var.set(self.state.baseline_limitations_acknowledged())
            self.baseline_ack_check.pack(anchor="w", fill="x", pady=(4, 0))
        errors = self.state.validation_errors(model_mod.STEP_DEVICE)
        self.transfer_error.configure(text=_join_messages(errors))
        self.transfer_button.configure(state="disabled" if errors or self._transferring else "normal")


STEP_VIEW_CLASSES: dict[str, type[BaseStepView]] = {
    model_mod.STEP_WORKSPACE: WorkspaceView,
    model_mod.STEP_SOURCES: SourcesView,
    model_mod.STEP_INPUTS: InputsView,
    model_mod.STEP_OUTPUT: OutputView,
    model_mod.STEP_WORKFLOW: WorkflowView,
    model_mod.STEP_REVIEW: ReviewView,
    model_mod.STEP_BUILD: BuildView,
    model_mod.STEP_RESULT: ResultView,
    model_mod.STEP_DEVICE: DeviceView,
    model_mod.STEP_TRANSFER: TransferView,
    model_mod.STEP_DONE: DoneView,
}
