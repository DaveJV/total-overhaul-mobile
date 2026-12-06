"""Section 3 Step 0 / 5.6: opening an existing workspace offers Resume
without ever auto-starting a build.

``App._maybe_load_workspace``/``_save_workspace_state`` are the GUI-layer
wiring of the already-tested ``gui.workspace`` round trip (test_workspace.py)
into the live wizard state, so steps 7/8 show the same blocker list, and the
Setup screen shows a resume hint, after a restart.
"""

from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from total_overhaul_mobile.gui import model
from total_overhaul_mobile.gui.app import App
from total_overhaul_mobile.gui.views import SetupPhaseView


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


@unittest.skipUnless(_tk_available(), "no display available for a real Tk widget")
class WorkspaceResumeTests(unittest.TestCase):
    def test_build_result_is_offered_as_resume_after_reopening_the_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()

            root = tk.Tk()
            root.withdraw()
            try:
                app = App(root)
                app.state.workspace = workspace
                result = {"files": 3, "bytes": 100, "payload_digest": "abc123", "deployment_blockers": []}
                app.state.last_build_result = result
                app._save_workspace_state()
                self.assertTrue((workspace / "workspace.json").is_file())
            finally:
                root.destroy()

            # A second, independent App -- as if the process restarted --
            # reopening the same workspace folder.
            root2 = tk.Tk()
            root2.withdraw()
            try:
                app2 = App(root2)
                app2.state.workspace = workspace
                app2.on_state_changed()  # the real handler PathPicker.on_change drives
                self.assertEqual(app2.state.last_build_result, result)

                setup_view = app2.views[model.PHASE_SETUP]
                assert isinstance(setup_view, SetupPhaseView)
                setup_view.refresh()
                self.assertIn("go to build", setup_view.resume_hint.cget("text").lower())

                # Never auto-started: reopening alone must not run a build.
                self.assertIsNone(app2._active_job)
            finally:
                root2.destroy()

    def test_no_resume_hint_for_a_fresh_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "fresh"
            workspace.mkdir()
            root = tk.Tk()
            root.withdraw()
            try:
                app = App(root)
                app.state.workspace = workspace
                app.on_state_changed()
                self.assertIsNone(app.state.last_build_result)
                setup_view = app.views[model.PHASE_SETUP]
                assert isinstance(setup_view, SetupPhaseView)
                setup_view.refresh()
                self.assertEqual(setup_view.resume_hint.cget("text"), "")
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
