"""Entry point (docs/release-beta.md section 7.1)."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

from . import model as model_mod
from . import style
from .views import STEP_VIEW_CLASSES, BaseStepView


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
        self.step_index = 0
        style.apply_theme(root)

        self.container = ttk.Frame(root)
        self.container.pack(fill="both", expand=True)
        self.nav = ttk.Frame(root)
        self.nav.pack(fill="x")
        self.back_button = ttk.Button(self.nav, text="Back", command=self.go_back)
        self.back_button.pack(side="left")
        self.next_button = ttk.Button(self.nav, text="Next", command=self.go_next)
        self.next_button.pack(side="right")

        self.views: dict[str, BaseStepView] = {}
        for step in model_mod.STEPS:
            view_cls = STEP_VIEW_CLASSES[step]
            view = view_cls(self.container, self.state, self.on_state_changed)
            self.views[step] = view

        self.render()

    def current_step(self) -> str:
        return model_mod.STEPS[self.step_index]

    def render(self) -> None:
        for view in self.views.values():
            view.pack_forget()
        current = self.views[self.current_step()]
        current.refresh()
        current.pack(fill="both", expand=True)
        self.back_button.configure(state="normal" if self.step_index > 0 else "disabled")
        self.next_button.configure(
            state="normal" if self.state.is_valid(self.current_step()) else "disabled"
        )

    def on_state_changed(self) -> None:
        self.next_button.configure(
            state="normal" if self.state.is_valid(self.current_step()) else "disabled"
        )

    def go_next(self) -> None:
        if not self.state.is_valid(self.current_step()):
            return
        if self.step_index < len(model_mod.STEPS) - 1:
            self.step_index += 1
            self.render()

    def go_back(self) -> None:
        if self.step_index > 0:
            self.step_index -= 1
            self.render()


def run_self_test() -> int:
    """Builds every view offscreen and exercises state transitions.

    Packaged smoke only (section 7.1). This does not substitute for AC10's
    real-hardware screenshots at 150% Windows scaling and high contrast;
    it only proves every view constructs and the wizard can step through
    every stage with synthetic data, headlessly.
    """

    root = tk.Tk()
    root.withdraw()
    try:
        app = App(root)
        synthetic = model_mod.WizardState(
            workspace=None,
            output_target_root="/storage/emulated/0/TOM/OpenMW",
            output_preset="balanced",
            workflow=model_mod.WORKFLOW_BUILD_ONLY,
        )
        app.state = synthetic
        for step in model_mod.STEPS:
            app.step_index = model_mod.STEPS.index(step)
            app.render()
        app.state.last_build_result = {
            "files": 10,
            "bytes": 1024,
            "payload_digest": "deadbeef",
            "deployment_blockers": [
                {"code": "compatibility_unresolved", "detail": "example", "samples": ["x"]}
            ],
        }
        app.step_index = model_mod.STEPS.index(model_mod.STEP_RESULT)
        app.render()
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
