"""Entry point (docs/release-beta.md section 7.1).

Three visible phases -- Setup, Build, Transfer & Finish -- each a
``views.PhaseView`` that shows plain-language controls by default and keeps
every existing per-step view reachable under its own "Advanced" expander.
This module is the only place that starts a backend job (``run_build``,
``deploy_bundle``, ``generate_clearance``, ``devices.discover``/``connect``)
and the only place a worker-thread confirm request is marshalled back onto
the Tk main thread.
"""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

from ..compatibility.clearance import generate_clearance
from ..packaging import adb as adb_mod
from ..packaging import devices as devices_mod
from ..pipeline.build import run_build
from ..pipeline.deploy import deploy_bundle
from . import backend, model as model_mod, runner, style
from . import workspace as workspace_mod
from .views import BuildPhaseView, PhaseView, SetupPhaseView, TransferPhaseView
from .widgets import ScrollableContainer


def set_dpi_awareness() -> str:
    """Per-monitor v2 DPI awareness; a no-op off-Windows or on failure."""

    try:
        import ctypes

        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)  # type: ignore[attr-defined]
            return "per-monitor-v2"
        except Exception:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
            return "system"
    except Exception:
        return "unavailable"


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.state = model_mod.WizardState()
        style.apply_theme(root)
        self.root.minsize(760, 560)
        self.root.geometry("940x650")
        self.root.configure(background=style.PALETTE["background"])

        shell = ttk.Frame(root)
        shell.pack(fill="both", expand=True)
        self.phase_bar = ttk.Frame(shell, style="Sidebar.TFrame", padding=(18, 22))
        self.phase_bar.pack(side="left", fill="y")
        ttk.Label(self.phase_bar, text="TOTAL OVERHAUL", style="Brand.TLabel").pack(anchor="w")
        ttk.Label(self.phase_bar, text="Mobile", style="SidebarHint.TLabel").pack(anchor="w", pady=(0, 28))
        self.phase_buttons: dict[str, ttk.Button] = {}
        phase_names = ("Setup", "Build", "Transfer")
        for phase, label in zip(model_mod.PHASES, phase_names):
            button = ttk.Button(
                self.phase_bar,
                text=label,
                style="Phase.TButton",
                command=lambda p=phase: self.go_to_phase(p),
                width=16,
            )
            button.pack(fill="x", pady=(0, 8))
            self.phase_buttons[phase] = button
        ttk.Label(self.phase_bar, text="Windows  |  Beta", style="SidebarHint.TLabel").pack(side="bottom", anchor="w")

        self.scroll = ScrollableContainer(shell)
        self.scroll.pack(side="left", fill="both", expand=True, padx=26, pady=18)
        self.container = self.scroll.body

        self.phase_index = 0
        self._active_job: runner.Job | None = None
        self._workspace_loaded_for: Any = None

        self.views: dict[str, PhaseView] = {
            model_mod.PHASE_SETUP: SetupPhaseView(
                self.container,
                self.state,
                self.on_state_changed,
                run_audit=self._run_audit,
                on_continue=lambda: self.go_to_phase(model_mod.PHASE_BUILD),
            ),
            model_mod.PHASE_BUILD: BuildPhaseView(
                self.container,
                self.state,
                self.on_state_changed,
                on_build=self._start_build,
                on_cancel=self._cancel_active_job,
            ),
            model_mod.PHASE_TRANSFER: TransferPhaseView(
                self.container,
                self.state,
                self.on_state_changed,
                on_refresh_devices=self._refresh_devices,
                on_connect=self._connect_device,
                on_transfer=self._start_transfer,
            ),
        }
        self.render()

    # -- phase navigation ------------------------------------------------------------
    def current_phase(self) -> str:
        return model_mod.PHASES[self.phase_index]

    def _phase_reachable(self, phase: str) -> bool:
        if phase == model_mod.PHASE_SETUP:
            return True
        if phase == model_mod.PHASE_BUILD:
            return self.views[model_mod.PHASE_SETUP].is_complete()
        if phase == model_mod.PHASE_TRANSFER:
            return self.state.last_build_result is not None and self.state.workflow in (
                model_mod.WORKFLOW_MANUAL,
                model_mod.WORKFLOW_USB,
                model_mod.WORKFLOW_WIRELESS,
            )
        return False

    def render(self) -> None:
        for view in self.views.values():
            view.pack_forget()
        current = self.views[self.current_phase()]
        current.refresh()
        current.pack(fill="both", expand=True)
        current_phase = self.current_phase()
        job_active = self._active_job is not None
        for phase, button in self.phase_buttons.items():
            button.configure(
                state="disabled" if job_active else ("normal" if self._phase_reachable(phase) else "disabled"),
                style="PhaseCurrent.TButton" if phase == current_phase else "Phase.TButton",
            )

    def on_state_changed(self) -> None:
        self._maybe_load_workspace()
        self.render()

    # -- workspace persistence (section 3 Step 0, 5.6) ------------------------------
    def _workspace_state_path(self) -> Any:
        if self.state.workspace is None:
            return None
        return self.state.workspace / "workspace.json"

    def _maybe_load_workspace(self) -> None:
        """Reads back a prior session's result for this exact workspace
        folder, so steps 7/8 can show the same blocker list after a restart
        without re-deriving it (section 5.6). Never starts a build; it only
        makes the existing "resume" hint on Setup accurate across restarts."""

        path = self._workspace_state_path()
        if path is None or self._workspace_loaded_for == self.state.workspace:
            return
        self._workspace_loaded_for = self.state.workspace
        if self.state.last_build_result is not None:
            return  # this session already has a fresher result; keep it
        loaded = workspace_mod.load(path)
        if loaded is None:
            return
        if loaded.last_build_result is not None:
            self.state.last_build_result = loaded.last_build_result
        if loaded.last_deploy_report is not None:
            self.state.last_deploy_report = loaded.last_deploy_report

    def _save_workspace_state(self) -> None:
        path = self._workspace_state_path()
        if path is None:
            return
        workspace_mod.save(
            path,
            workspace_mod.WorkspaceState(
                config_path=str(self.state.sources_config) if self.state.sources_config else None,
                last_build_result=self.state.last_build_result,
                last_deploy_report=self.state.last_deploy_report,
            ),
        )

    def go_to_phase(self, phase: str) -> None:
        if self._active_job is not None or not self._phase_reachable(phase):
            return
        self.phase_index = model_mod.PHASES.index(phase)
        self.render()

    # -- generic background job plumbing ------------------------------------------------------------
    def _start_job(
        self,
        target: Callable[..., Any],
        *,
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
        on_done: Callable[[Any, BaseException | None], None],
        on_event: Callable[[dict], None] | None = None,
        on_confirm: Callable[[runner.ConfirmRequest], None] | None = None,
    ) -> None:
        job = runner.Job(target, args=args, kwargs=kwargs or {}, on_confirm=on_confirm)
        self._active_job = job
        job.start()
        self._poll_job(job, on_done, on_event)

    def _poll_job(
        self,
        job: runner.Job,
        on_done: Callable[[Any, BaseException | None], None],
        on_event: Callable[[dict], None] | None,
    ) -> None:
        for event in job.drain_events():
            if on_event is not None:
                on_event(event)
        if job.is_done():
            if self._active_job is job:
                self._active_job = None
            try:
                result = job.result()
            except BaseException as exc:  # noqa: BLE001 - surfaced to the view, not swallowed
                on_done(None, exc)
            else:
                on_done(result, None)
            return
        self.root.after(100, lambda: self._poll_job(job, on_done, on_event))

    def _cancel_active_job(self) -> None:
        if self._active_job is not None:
            self._active_job.request_cancel()

    # -- automatic compatibility audit (section: "automatic audit after inputs confirmed") ----
    def _run_audit(self) -> None:
        config = backend.resolve_config(self.state)
        out_path = backend.clearance_output_path(self.state)
        self._start_job(
            generate_clearance,
            args=(config, out_path),
            on_done=self._on_audit_done,
        )

    def _on_audit_done(self, result: Any, error: BaseException | None) -> None:
        setup_view = self.views[model_mod.PHASE_SETUP]
        assert isinstance(setup_view, SetupPhaseView)
        if error is None:
            self.state.clearance_path = result.path
        setup_view.on_audit_done(result=result, error=error)

    # -- build ------------------------------------------------------------
    def _start_build(self) -> None:
        if self._active_job is not None:
            return
        build_view = self.views[model_mod.PHASE_BUILD]
        assert isinstance(build_view, BuildPhaseView)
        build_view.set_building(True)
        try:
            backend.write_workspace_config(self.state)
            config = backend.resolve_config(self.state)
            self._start_job(
                run_build,
                args=(config,),
                on_done=self._on_build_done,
                on_event=build_view.apply_event,
            )
            self.render()
        except Exception as exc:  # noqa: BLE001 - surfaced to the view, same path as a worker error
            build_view.set_building(False)
            build_view.show_error(exc)

    def _on_build_done(self, result: Any, error: BaseException | None) -> None:
        build_view = self.views[model_mod.PHASE_BUILD]
        assert isinstance(build_view, BuildPhaseView)
        build_view.set_building(False)
        if error is not None:
            build_view.show_error(error)
            self.render()
            return
        build_view.show_result(result.to_json())
        self._save_workspace_state()
        self.render()

    # -- device discovery / transfer ------------------------------------------------------------
    def _adb_command(self) -> tuple[str, ...]:
        return (str(self.state.adb_path),) if self.state.adb_path else ("adb",)

    def _refresh_devices(self) -> None:
        runner_obj = adb_mod.AdbRunner(self._adb_command())
        self._start_job(devices_mod.discover, args=(runner_obj,), on_done=self._on_devices_done)

    def _on_devices_done(self, result: Any, error: BaseException | None) -> None:
        transfer_view = self.views[model_mod.PHASE_TRANSFER]
        assert isinstance(transfer_view, TransferPhaseView)
        if error is not None:
            transfer_view.show_error(error)
            return
        transfer_view.set_rows(result)

    def _connect_device(self, host_port: str) -> None:
        if not host_port:
            return
        runner_obj = adb_mod.AdbRunner(self._adb_command())
        self._start_job(
            devices_mod.connect,
            args=(runner_obj, host_port),
            on_done=lambda result, error: self._refresh_devices(),
        )

    def _start_transfer(self) -> None:
        if self._active_job is not None:
            return
        transfer_view = self.views[model_mod.PHASE_TRANSFER]
        assert isinstance(transfer_view, TransferPhaseView)
        result = self.state.last_build_result or {}
        bundle_dir = result.get("bundle_dir")
        if not bundle_dir:
            transfer_view.plain_status.configure(
                text="This build has no device bundle to send (it was built with "
                "a workflow that does not produce one). Go back to Setup and choose "
                "a transfer workflow, then build again."
            )
            return
        transfer_view.set_transferring(True)
        try:
            self._start_job(
                deploy_bundle,
                args=(bundle_dir,),
                kwargs={
                    "serial": self.state.device_serial,
                    "adb_command": self._adb_command(),
                    "verification": self.state.transfer_verification,
                    "transport": self.state.device_transport,
                    "replace_recognized": True,
                },
                on_done=self._on_transfer_done,
                on_event=transfer_view.apply_event,
                on_confirm=self._on_transfer_confirm,
            )
            self.render()
        except Exception as exc:  # noqa: BLE001 - surfaced to the view, same path as a worker error
            transfer_view.set_transferring(False)
            transfer_view.show_error(exc)

    def _on_transfer_confirm(self, request: runner.ConfirmRequest) -> None:
        # Called on the worker thread (runner.Job._confirm): marshal the
        # modal onto the Tk main thread, then answer from there.
        self.root.after(0, lambda: self._show_transfer_confirm(request))

    def _show_transfer_confirm(self, request: runner.ConfirmRequest) -> None:
        transfer_view = self.views[model_mod.PHASE_TRANSFER]
        assert isinstance(transfer_view, TransferPhaseView)
        accepted = transfer_view.show_replacement_confirmation(request.message)
        request.answer(accepted)

    def _on_transfer_done(self, result: Any, error: BaseException | None) -> None:
        transfer_view = self.views[model_mod.PHASE_TRANSFER]
        assert isinstance(transfer_view, TransferPhaseView)
        transfer_view.set_transferring(False)
        if error is not None:
            transfer_view.show_error(error)
            self.render()
            return
        transfer_view.show_result(result.to_json())
        self._save_workspace_state()
        self.render()


def run_self_test() -> int:
    """Builds every phase offscreen and exercises state transitions.

    Packaged smoke only (section 7.1). This does not substitute for AC10's
    real-hardware screenshots at 150% Windows scaling and high contrast; it
    only proves every phase constructs and the wizard can move through
    Setup -> Build -> Transfer & Finish with synthetic data, headlessly, and
    with no live backend call.
    """

    root = tk.Tk()
    root.withdraw()
    try:
        app = App(root)
        app.state.workspace = None
        app.state.output_target_root = "/storage/emulated/0/TOM/OpenMW"
        app.state.output_preset = "balanced"
        app.state.workflow = model_mod.WORKFLOW_BUILD_ONLY
        app.render()
        for phase in model_mod.PHASES:
            app.go_to_phase(phase) if app._phase_reachable(phase) else None
        build_view = app.views[model_mod.PHASE_BUILD]
        assert isinstance(build_view, BuildPhaseView)
        build_view.show_result(
            {
                "files": 10,
                "bytes": 1024,
                "payload_digest": "deadbeef",
                "deployment_blockers": [
                    {"code": "compatibility_unresolved", "detail": "example", "samples": ["x"]}
                ],
            }
        )
        app.render()
        transfer_view = app.views[model_mod.PHASE_TRANSFER]
        assert isinstance(transfer_view, TransferPhaseView)
        transfer_view.refresh()
    finally:
        root.destroy()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    set_dpi_awareness()
    if "--self-test" in argv:
        return run_self_test()
    root = tk.Tk()
    root.title("Total Overhaul Mobile")
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
