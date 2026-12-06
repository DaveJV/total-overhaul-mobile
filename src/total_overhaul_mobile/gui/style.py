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
    "surface_alt": "#2a2a2a",
    "selected": "#1d3350",
    "text": "#f2f2f2",
    "text_disabled": "#9a9a9a",
    "accent": "#4da6ff",
    "accent_pressed": "#3b8ddb",
    "border": "#8a8a8a",
    "danger": "#ff6b6b",
    "success": "#5fd38d",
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


def _named_font(root: tk.Misc, name: str, **kwargs: object) -> str:
    """Creates a named Tk font once, or reconfigures it if it already exists
    (so repeated ``configure_styles`` calls on the same interpreter, as in
    tests, never raise on a duplicate name)."""

    if name in tkfont.names(root):
        tkfont.Font(root, name=name, exists=True).configure(**kwargs)
    else:
        tkfont.Font(root, name=name, **kwargs)
    return name


def configure_styles(root: tk.Misc) -> None:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    padding = font_based_padding(root)
    palette = PALETTE

    default_font = tkfont.nametofont("TkDefaultFont")
    base_family = default_font.actual("family")
    base_size = default_font.actual("size")
    title_font = _named_font(
        root, "TOMTitleFont", family=base_family, size=base_size + 6, weight="bold"
    )
    step_font = _named_font(
        root, "TOMStepFont", family=base_family, size=base_size + 1, weight="bold"
    )
    bold_font = _named_font(root, "TOMBoldFont", family=base_family, size=base_size, weight="bold")
    mono_font = "TkFixedFont"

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
    style.configure("Disabled.TLabel", foreground=palette["text_disabled"])
    style.configure("Hint.TLabel", foreground=palette["text_disabled"])
    style.configure("Error.TLabel", foreground=palette["danger"])
    style.configure("Success.TLabel", foreground=palette["success"])

    style.configure("Title.TLabel", font=title_font, padding=(0, padding["large"], 0, padding["small"]))
    style.configure("Subtitle.TLabel", foreground=palette["text_disabled"])
    style.configure("StepLabel.TLabel", font=step_font, foreground=palette["accent"])
    style.configure(
        "Header.TLabel",
        font="TkHeadingFont" if "TkHeadingFont" in tkfont.names(root) else "TkDefaultFont",
        padding=padding["large"],
    )

    style.configure("TButton", padding=padding["medium"])
    style.map("TButton", focuscolor=[("focus", palette["accent"])])

    style.configure(
        "Primary.TButton",
        padding=padding["medium"],
        font=bold_font,
        background=palette["accent"],
        foreground=palette["background"],
    )
    style.map(
        "Primary.TButton",
        background=[
            ("disabled", palette["surface"]),
            ("pressed", palette["accent_pressed"]),
            ("active", palette["accent_pressed"]),
        ],
        foreground=[("disabled", palette["text_disabled"])],
        focuscolor=[("focus", palette["background"])],
    )

    style.configure(
        "Disclosure.TButton",
        padding=(padding["small"], padding["small"]),
        background=palette["background"],
        foreground=palette["accent"],
        borderwidth=0,
        relief="flat",
    )
    style.map(
        "Disclosure.TButton",
        background=[("active", palette["background"]), ("pressed", palette["background"])],
        foreground=[("active", palette["text"])],
    )

    style.configure("Phase.TButton", padding=(padding["large"], padding["medium"]))
    style.configure(
        "PhaseCurrent.TButton",
        padding=(padding["large"], padding["medium"]),
        font=bold_font,
        background=palette["accent"],
        foreground=palette["background"],
    )
    style.map(
        "PhaseCurrent.TButton",
        background=[("disabled", palette["accent"])],
        foreground=[("disabled", palette["background"])],
    )

    style.configure("TEntry", padding=padding["small"], bordercolor=palette["border"])
    style.configure(
        "TRadiobutton",
        background=palette["background"],
        foreground=palette["text"],
        focuscolor=palette["accent"],
        indicatorbackground=palette["surface"],
        indicatorforeground=palette["accent"],
    )
    style.map(
        "TRadiobutton",
        indicatorbackground=[("selected", palette["accent"]), ("", palette["surface"])],
        foreground=[("disabled", palette["text_disabled"])],
    )
    style.configure(
        "TCheckbutton",
        background=palette["background"],
        foreground=palette["text"],
        focuscolor=palette["accent"],
        indicatorbackground=palette["surface"],
        indicatorforeground=palette["accent"],
    )
    style.map(
        "TCheckbutton",
        indicatorbackground=[("selected", palette["accent"]), ("", palette["surface"])],
        foreground=[("disabled", palette["text_disabled"])],
    )

    # Workflow/option cards (gui.widgets.OptionCard): a label pair per fill
    # color so the whole card -- indicator included -- repaints consistently
    # when selection changes.
    for suffix, fill in (("", palette["surface"]), ("Selected", palette["selected"])):
        style.configure(f"Card{suffix}Title.TLabel", background=fill, font=bold_font)
        style.configure(f"Card{suffix}Body.TLabel", background=fill, foreground=palette["text_disabled"])
        style.configure(
            f"Card{suffix}.TRadiobutton",
            background=fill,
            foreground=palette["text"],
            focuscolor=palette["accent"],
            indicatorbackground=palette["surface"],
        )
        style.map(
            f"Card{suffix}.TRadiobutton",
            indicatorbackground=[("selected", palette["accent"]), ("", palette["surface"])],
        )

    style.configure(
        "Accent.Horizontal.TProgressbar",
        troughcolor=palette["surface"],
        background=palette["accent"],
        bordercolor=palette["surface"],
        lightcolor=palette["accent"],
        darkcolor=palette["accent"],
        thickness=12,
    )

    for widget_style in ("TButton", "TEntry", "TCheckbutton", "TRadiobutton"):
        style.configure(widget_style, bordercolor=palette["border"])

    # Exposed for widgets.py (Text widgets aren't ttk-themed).
    root.tom_fonts = {"title": title_font, "step": step_font, "bold": bold_font, "mono": mono_font}


def apply_theme(root: tk.Misc) -> str:
    """Returns the theme name actually applied, for logging/tests."""

    style = ttk.Style(root)
    if high_contrast_enabled() and "vista" in style.theme_names():
        style.theme_use("vista")
        return "vista"
    configure_styles(root)
    return "clam"
