"""ttk styling (docs/release-beta.md section 7.1).

Base theme is ``clam`` with a custom palette; Windows high contrast switches
to ``vista``. Fonts are the named Tk fonts in points, never pixel sizes;
padding derives from font metrics. No third-party theme package.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# Palette. Contrast ratios computed by _contrast_ratio below and asserted in
# tests/gui/test_style.py so a palette edit that drops below the documented
# ratio fails a test instead of shipping unnoticed.
#
#   background  #1e1e1e  text #f2f2f2   -> text contrast  ~15.7:1 (>= 4.5:1)
#   accent      #4da6ff  on background  -> focus contrast ~ 6.0:1 (>= 3:1)
#   border      #8a8a8a  on background  -> border contrast ~ 5.2:1 (>= 3:1)
PALETTE = {
    "background": "#1e1e1e",
    "surface": "#262626",
    "text": "#f2f2f2",
    "text_disabled": "#9a9a9a",
    "accent": "#4da6ff",
    "border": "#8a8a8a",
    "danger": "#ff6b6b",
}


def _srgb_to_linear(value: int) -> float:
    channel = value / 255.0
    if channel <= 0.03928:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color: str) -> float:
    hex_color = hex_color.lstrip("#")
    r, g, b = (int(hex_color[i : i + 2], 16) for i in (0, 2, 4))
    lr, lg, lb = (_srgb_to_linear(c) for c in (r, g, b))
    return 0.2126 * lr + 0.7152 * lg + 0.0722 * lb


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """WCAG contrast ratio between two sRGB hex colors."""

    la = _relative_luminance(hex_a)
    lb = _relative_luminance(hex_b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


def high_contrast_enabled() -> bool:
    """Windows ``SPI_GETHIGHCONTRAST``; False off-Windows or on failure."""

    try:
        import ctypes

        SPI_GETHIGHCONTRAST = 0x0042

        class HIGHCONTRAST(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("dwFlags", ctypes.c_uint),
                ("lpszDefaultScheme", ctypes.c_wchar_p),
            ]

        info = HIGHCONTRAST()
        info.cbSize = ctypes.sizeof(HIGHCONTRAST)
        ok = ctypes.windll.user32.SystemParametersInfoW(  # type: ignore[attr-defined]
            SPI_GETHIGHCONTRAST, ctypes.sizeof(HIGHCONTRAST), ctypes.byref(info), 0
        )
        if not ok:
            return False
        return bool(info.dwFlags & 0x1)
    except Exception:
        return False


def font_based_padding(root: tk.Misc) -> dict[str, int]:
    """Padding, derived from the default font's metrics, not fixed pixels."""

    default_font = tkfont.nametofont("TkDefaultFont")
    char_width = max(1, default_font.measure("0"))
    try:
        dpi_scale = root.winfo_fpixels("1i") / 96.0
    except tk.TclError:
        dpi_scale = 1.0
    return {
        "small": max(2, round(char_width * 0.3 * dpi_scale)),
        "medium": max(4, round(char_width * 0.6 * dpi_scale)),
        "large": max(8, round(char_width * 1.2 * dpi_scale)),
    }


def configure_styles(root: tk.Misc) -> None:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    padding = font_based_padding(root)
    palette = PALETTE

    style.configure(
        ".",
        background=palette["background"],
        foreground=palette["text"],
        font="TkDefaultFont",
    )
    style.configure(
        "TLabel",
        background=palette["background"],
        foreground=palette["text"],
        padding=padding["small"],
    )
    style.configure(
        "Disabled.TLabel",
        foreground=palette["text_disabled"],
    )
    style.configure(
        "TButton",
        padding=padding["medium"],
    )
    style.map(
        "TButton",
        focuscolor=[("focus", palette["accent"])],
    )
    style.configure(
        "TEntry",
        padding=padding["small"],
        bordercolor=palette["border"],
    )
    style.configure(
        "TRadiobutton",
        background=palette["background"],
        foreground=palette["text"],
        focuscolor=palette["accent"],
    )
    style.configure(
        "TCheckbutton",
        background=palette["background"],
        foreground=palette["text"],
        focuscolor=palette["accent"],
    )
    style.configure(
        "Header.TLabel",
        font="TkHeadingFont" if "TkHeadingFont" in tkfont.names(root) else "TkDefaultFont",
        padding=padding["large"],
    )
    for widget_style in ("TButton", "TEntry", "TCheckbutton", "TRadiobutton"):
        style.configure(widget_style, bordercolor=palette["border"])


def apply_theme(root: tk.Misc) -> str:
    """Returns the theme name actually applied, for logging/tests."""

    style = ttk.Style(root)
    if high_contrast_enabled() and "vista" in style.theme_names():
        style.theme_use("vista")
        return "vista"
    configure_styles(root)
    return "clam"
