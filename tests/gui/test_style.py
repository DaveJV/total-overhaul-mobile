from __future__ import annotations

import tkinter as tk
import unittest

from total_overhaul_mobile.gui import style


def _try_tk() -> tk.Tk | None:
    try:
        root = tk.Tk()
        root.withdraw()
        return root
    except tk.TclError:
        return None


class ContrastRatioTests(unittest.TestCase):
    def test_text_contrast_meets_4_5_to_1(self) -> None:
        ratio = style.contrast_ratio(style.PALETTE["background"], style.PALETTE["text"])
        self.assertGreaterEqual(ratio, 4.5)

    def test_accent_focus_contrast_meets_3_to_1(self) -> None:
        ratio = style.contrast_ratio(style.PALETTE["background"], style.PALETTE["accent"])
        self.assertGreaterEqual(ratio, 3.0)

    def test_border_contrast_meets_3_to_1(self) -> None:
        ratio = style.contrast_ratio(style.PALETTE["background"], style.PALETTE["border"])
        self.assertGreaterEqual(ratio, 3.0)

    def test_known_ratio_black_on_white(self) -> None:
        self.assertAlmostEqual(style.contrast_ratio("#000000", "#ffffff"), 21.0, places=1)


class HighContrastDetectionTests(unittest.TestCase):
    def test_never_raises_and_returns_bool(self) -> None:
        self.assertIsInstance(style.high_contrast_enabled(), bool)


class ApplyThemeTests(unittest.TestCase):
    def test_apply_theme_configures_without_error(self) -> None:
        root = _try_tk()
        if root is None:
            self.skipTest("no display available for a real Tk widget")
        try:
            theme = style.apply_theme(root)
            # Normal path: sv_ttk's dark theme (approved checkpoint). Windows
            # high contrast forces the native "vista" theme instead.
            self.assertIn(theme, {"sun-valley-dark", "vista"})
        finally:
            root.destroy()

    def test_font_based_padding_derives_from_metrics(self) -> None:
        root = _try_tk()
        if root is None:
            self.skipTest("no display available for a real Tk widget")
        try:
            padding = style.font_based_padding(root)
            self.assertLess(padding["small"], padding["medium"])
            self.assertLess(padding["medium"], padding["large"])
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
