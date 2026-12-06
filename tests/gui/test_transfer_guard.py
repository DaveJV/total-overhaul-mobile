"""Regression for B1 (ux-finish-review.json): Transfer had no running state,
so Send to phone stayed clickable and a second click launched a concurrent
``deploy_bundle`` against the same phone.

Only ``gui.app.deploy_bundle`` is faked (slow, counts concurrency, emits real
``packaging.deploy.Progress`` events); no adb, no device, no game data, and
``bundle_dir`` is a disposable, nonexistent path. This mirrors the reviewer's
``double_send.py`` repro that first showed the bug at 23f4590.
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
import unittest

from total_overhaul_mobile.gui import app as app_mod
from total_overhaul_mobile.gui import model as model_mod
from total_overhaul_mobile.packaging.deploy import Progress


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


class _FakeReport:
    def to_json(self) -> dict:
        return {"transfer_complete": True}


@unittest.skipUnless(_tk_available(), "no display available for a real Tk widget")
class TransferGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: list[str | None] = []
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()
        self._real_deploy_bundle = app_mod.deploy_bundle
        self.addCleanup(self._restore_deploy_bundle)

    def _restore_deploy_bundle(self) -> None:
        app_mod.deploy_bundle = self._real_deploy_bundle

    def _install_fake_deploy(self, *, delay: float = 0.3, emit_progress: bool = True) -> None:
        def fake_deploy_bundle(bundle_dir, *, progress=None, **kwargs):
            with self.lock:
                self.calls.append(kwargs.get("serial"))
                self.active += 1
                self.peak = max(self.peak, self.active)
            if emit_progress and progress is not None:
                progress(Progress(files_done=0, files_total=4, bytes_done=0, bytes_total=400, batch_index=0, batch_total=2))
            time.sleep(delay / 2)
            if emit_progress and progress is not None:
                progress(Progress(files_done=2, files_total=4, bytes_done=200, bytes_total=400, batch_index=1, batch_total=2))
            time.sleep(delay / 2)
            with self.lock:
                self.active -= 1
            return _FakeReport()

        app_mod.deploy_bundle = fake_deploy_bundle

    def _build_app_ready_for_transfer(self) -> tuple[tk.Tk, app_mod.App]:
        root = tk.Tk()
        root.withdraw()
        app = app_mod.App(root)
        state = app.state
        state.workflow = model_mod.WORKFLOW_USB
        state.last_build_result = {
            "bundle_dir": "C:/nonexistent/disposable",
            "payload_digest": "x",
            "deployment_blockers": [],
        }
        state.device_serial = "SYNTH1"
        state.device_identity_confirmed = True
        app.phase_index = model_mod.PHASES.index(model_mod.PHASE_TRANSFER)
        app.render()
        self.assertEqual(state.validation_errors(model_mod.STEP_DEVICE), [])
        return root, app

    def _pump_until(self, root: tk.Tk, predicate, timeout: float = 5.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline and not predicate():
            root.update()
            time.sleep(0.02)
        root.update()

    def test_double_send_makes_exactly_one_deploy_call(self) -> None:
        self._install_fake_deploy(delay=0.3)
        root, app = self._build_app_ready_for_transfer()
        try:
            transfer_view = app.views[model_mod.PHASE_TRANSFER]
            self.assertEqual(str(transfer_view.transfer_button.cget("state")), "normal")

            transfer_view.transfer_button.invoke()
            root.update()
            # Mirrors a second click arriving while the first job is still
            # running; .invoke() bypasses the widget's own disabled state,
            # so only App._start_transfer's active-job guard can stop it.
            transfer_view.transfer_button.invoke()
            root.update()

            self._pump_until(root, lambda: self.active == 0 and not self.calls.count(None) and len(self.calls) >= 1)
            self._pump_until(root, lambda: app._active_job is None, timeout=5.0)

            self.assertEqual(len(self.calls), 1, f"expected exactly one deploy_bundle call, got {self.calls}")
            self.assertEqual(self.peak, 1)
        finally:
            root.destroy()

    def test_progress_renders_and_controls_are_disabled_while_running(self) -> None:
        self._install_fake_deploy(delay=0.4)
        root, app = self._build_app_ready_for_transfer()
        try:
            transfer_view = app.views[model_mod.PHASE_TRANSFER]
            setup_button = app.phase_buttons[model_mod.PHASE_SETUP]

            transfer_view.transfer_button.invoke()
            root.update()

            self.assertEqual(str(transfer_view.transfer_button.cget("state")), "disabled")
            self.assertEqual(str(transfer_view.refresh_button.cget("state")), "disabled")
            self.assertEqual(str(transfer_view.connect_button.cget("state")), "disabled")
            self.assertEqual(str(setup_button.cget("state")), "disabled")
            self.assertTrue(transfer_view.progress_bar.winfo_ismapped())

            # Wait for the fake deploy's first progress event to land.
            self._pump_until(
                root,
                lambda: "files" in transfer_view.plain_status.cget("text"),
                timeout=3.0,
            )
            self.assertIn("files", transfer_view.plain_status.cget("text"))

            self._pump_until(root, lambda: app._active_job is None, timeout=5.0)

            self.assertEqual(str(transfer_view.transfer_button.cget("state")), "normal")
            self.assertEqual(str(transfer_view.refresh_button.cget("state")), "normal")
            self.assertEqual(str(transfer_view.connect_button.cget("state")), "normal")
            self.assertEqual(str(setup_button.cget("state")), "normal")
            self.assertFalse(transfer_view.progress_bar.winfo_ismapped())
            self.assertIn("Transfer finished", transfer_view.plain_status.cget("text"))
        finally:
            root.destroy()

    def test_controls_recover_after_a_transfer_error(self) -> None:
        def failing_deploy_bundle(bundle_dir, *, progress=None, **kwargs):
            raise RuntimeError("synthetic transfer failure")

        app_mod.deploy_bundle = failing_deploy_bundle
        root, app = self._build_app_ready_for_transfer()
        try:
            transfer_view = app.views[model_mod.PHASE_TRANSFER]
            transfer_view.transfer_button.invoke()
            self._pump_until(root, lambda: app._active_job is None, timeout=5.0)

            self.assertEqual(str(transfer_view.transfer_button.cget("state")), "normal")
            self.assertFalse(transfer_view.progress_bar.winfo_ismapped())
            self.assertEqual(str(app.phase_buttons[model_mod.PHASE_SETUP].cget("state")), "normal")
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
