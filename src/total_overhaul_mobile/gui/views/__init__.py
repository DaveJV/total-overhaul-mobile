"""One ttk Frame subclass per wizard step (docs/release-beta.md section 3).

Views read and write a shared ``model.WizardState`` and are built from the
shared widgets in ``gui.widgets``. Each view's job is state + validation +
display, matching the table in section 3 and the detail in 3.1; polished
layout passes happen once real screenshots are available at integration
(section 9 AC10), which this worktree cannot produce (no real Windows
display/scaling/high-contrast hardware here).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .. import model as model_mod
from .. import validate
from ..widgets import DetailsPane, PathPicker, ProgressPanel, StepHeader

WizardState = model_mod.WizardState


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
        self.error_label = ttk.Label(self, text="", style="Disabled.TLabel")
        self.error_label.pack(anchor="w")

    def _changed(self, value: str) -> None:
        from pathlib import Path

        self.state.workspace = Path(value) if value else None
        self._show_errors()
        self.on_change()

    def _show_errors(self) -> None:
        errors = self.state.validation_errors(self.step_id)
        self.error_label.configure(text="; ".join(errors))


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
        self.error_label.configure(text="; ".join(errors))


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
        self.error_label.configure(text="; ".join(errors))

    def refresh(self) -> None:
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
        self.error_label.configure(text="; ".join(errors))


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
        self.error_label.configure(text="; ".join(errors))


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
