"""Best available substitute evidence for AC10 in this environment.

This proves every step view constructs and the wizard can step through all
11 stages with synthetic data, headlessly. It is NOT equivalent to AC10's
real-hardware evidence (section 9): inspected screenshots at 100%/150%
Windows scaling and with high contrast enabled, on a real display. That
evidence has to come from the integration gate (section 11), which has
access to real Windows hardware; this worktree does not.
"""

from __future__ import annotations

import tkinter as tk
import unittest

from total_overhaul_mobile.gui import model
from total_overhaul_mobile.gui.app import run_self_test
from total_overhaul_mobile.gui.views import STEP_VIEW_CLASSES


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.destroy()
        return True
    except tk.TclError:
        return False


@unittest.skipUnless(_tk_available(), "no display available for a real Tk widget")
class SelfTestTests(unittest.TestCase):
    def test_self_test_exits_zero(self) -> None:
        self.assertEqual(run_self_test(), 0)

    def test_every_step_has_a_view_class(self) -> None:
        for step in model.STEPS:
            self.assertIn(step, STEP_VIEW_CLASSES)
        self.assertEqual(len(STEP_VIEW_CLASSES), len(model.STEPS))


if __name__ == "__main__":
    unittest.main()
