"""ttk styling (docs/release-beta.md section 7.1).

Sun Valley dark theme preview; preserve native high-contrast mode.
Application-specific label and card styles remain layered over the theme.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# Palette. Contrast ratios computed by _contrast_ratio below and asserted in
# tests/gui/test_style.py so a palette edit that drops below the documented
# ratio fails a test instead of shipping unnoticed.
#
#   background  #1c1c1c  text #f2f2f2   -> text contrast  ~16.0:1 (>= 4.5:1)
#   accent      #4da6ff  on background  -> focus contrast ~ 6.1:1 (>= 3:1)
#   border      #8a8a8a  on background  -> border contrast ~ 5.3:1 (>= 3:1)
#
# "background" must equal sv_ttk's own dark-theme "-bg" (sv_ttk/theme/dark.tcl)
# exactly: every plain ttk.Frame/ttk.Label here keeps the default "TFrame"/
# "TLabel" style, which only paints a flat rect in this color (clam's generic
# Label.border/Frame.border elements, not an sv_ttk image) -- a one-unit
# mismatch against sv_ttk's real background is invisible on any single
# widget, but pack()'s own pady/padx gaps are filled with *this* color too,
# so a mismatch shows up as a faint rectangle wherever a widget has outer
# padding against the window (e.g. below every page title).
PALETTE = {
    "background": "#1c1c1c",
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

    fonts = getattr(root, "_tom_font_objects", None)
    if fonts is None:
        fonts = root._tom_font_objects = {}
    if name in fonts:
        fonts[name].configure(**kwargs)
    else:
        fonts[name] = tkfont.Font(root, name=name, exists=name in tkfont.names(root), **kwargs)
        fonts[name].configure(**kwargs)
    return name


def configure_styles(root: tk.Misc) -> None:
    style = ttk.Style(root)
    import sv_ttk

    sv_ttk.set_theme("dark", root=root)

    padding = font_based_padding(root)
    palette = PALETTE

    default_font = tkfont.nametofont("TkDefaultFont")
    default_font.configure(family="Segoe UI", size=10)
    base_family = default_font.actual("family")
    base_size = 10
    title_font = _named_font(
        root, "TOMTitleFont", family=base_family, size=base_size + 12, weight="bold"
    )
    step_font = _named_font(
        root, "TOMStepFont", family=base_family, size=base_size + 4, weight="bold"
    )
    bold_font = _named_font(root, "TOMBoldFont", family=base_family, size=base_size, weight="bold")
    mono_font = "TkFixedFont"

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

    # Use the theme's actual image-backed buttons, not clam's custom colors.
    style.layout("Primary.TButton", style.layout("Accent.TButton"))
    style.configure("Primary.TButton", **style.configure("Accent.TButton"))
    style.map("Primary.TButton", **style.map("Accent.TButton"))
    style.configure("Primary.TButton", font=bold_font)
    style.layout("PhaseCurrent.TButton", style.layout("Accent.TButton"))
    style.configure("PhaseCurrent.TButton", **style.configure("Accent.TButton"))
    style.map("PhaseCurrent.TButton", **style.map("Accent.TButton"))
    style.configure("PhaseCurrent.TButton", font=bold_font)
    style.configure("Phase.TButton", padding=(12, 8), anchor="w")
    style.configure("PhaseCurrent.TButton", padding=(12, 8), anchor="w")
    style.configure("Sidebar.TFrame", background="#252525")
    style.configure("Brand.TLabel", background="#252525", foreground=palette["text"], font=bold_font)
    style.configure("SidebarHint.TLabel", background="#252525", foreground=palette["text_disabled"])
    style.configure("Section.TLabel", font=bold_font, foreground=palette["text"])
    style.configure("Card.TFrame", background=palette["surface"])
    # Plain (borderless) frame sharing the card's background, for a row of
    # controls nested *inside* a Card.TFrame -- using "Card.TFrame" again
    # there would stack a second card border inside the first.
    style.configure("CardRow.TFrame", background=palette["surface"])
    style.configure("CardHeading.TLabel", background=palette["surface"], foreground=palette["text"], font=bold_font)
    style.configure("CardText.TLabel", background=palette["surface"], foreground=palette["text"])
    style.configure("CardHint.TLabel", background=palette["surface"], foreground=palette["text_disabled"])
    style.configure("Disclosure.TButton", foreground=palette["accent"])
    style.configure("TFrame", background=palette["background"])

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

    style.layout("Accent.Horizontal.TProgressbar", style.layout("Horizontal.TProgressbar"))

    # Exposed for widgets.py (Text widgets aren't ttk-themed).
    root.tom_fonts = {"title": title_font, "step": step_font, "bold": bold_font, "mono": mono_font}


def apply_theme(root: tk.Misc) -> str:
    """Returns the theme name actually applied, for logging/tests."""

    style = ttk.Style(root)
    if high_contrast_enabled() and "vista" in style.theme_names():
        style.theme_use("vista")
        return "vista"
    configure_styles(root)
    return style.theme_use()
