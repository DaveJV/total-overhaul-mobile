"""Shared ttk widgets (docs/release-beta.md section 7.1)."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable

from .style import PALETTE


class StepHeader(ttk.Frame):
    def __init__(
        self, parent: tk.Misc, title: str, subtitle: str = "", *, level: str = "section"
    ) -> None:
        super().__init__(parent)
        title_style = "Title.TLabel" if level == "page" else "Header.TLabel"
        ttk.Label(self, text=title, style=title_style).pack(anchor="w")
        if subtitle:
            subtitle_style = "Subtitle.TLabel" if level == "page" else "TLabel"
            ttk.Label(
                self, text=subtitle, style=subtitle_style, wraplength=560, justify="left"
            ).pack(anchor="w")


class PathPicker(ttk.Frame):
    """A labeled path entry with a Browse button and a tooltip-style long
    path display (full value as the widget's own ``full_value`` and as a
    tooltip via the entry's balloon-less title attribute, elided in the
    middle for display per section 3.1)."""

    def __init__(
        self,
        parent: tk.Misc,
        label: str,
        *,
        directory: bool = False,
        on_change: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_change = on_change
        ttk.Label(self, text=label).grid(row=0, column=0, sticky="w")
        self.var = tk.StringVar(self)
        self.entry = ttk.Entry(self, textvariable=self.var, width=50)
        self.entry.grid(row=1, column=0, sticky="we")
        self.entry.bind("<FocusOut>", self._changed)
        browse = ttk.Button(self, text="Browse...", command=self._browse(directory))
        browse.grid(row=1, column=1)
        self.columnconfigure(0, weight=1)

    def _browse(self, directory: bool) -> Callable[[], None]:
        def handler() -> None:
            if directory:
                value = filedialog.askdirectory()
            else:
                value = filedialog.askopenfilename()
            if value:
                self.var.set(value)
                self._changed()

        return handler

    def _changed(self, *_args: object) -> None:
        if self._on_change is not None:
            self._on_change(self.var.get())

    @property
    def value(self) -> str:
        return self.var.get()

    @value.setter
    def value(self, text: str) -> None:
        self.var.set(text)

    def display_value(self, limit: int = 60) -> str:
        text = self.value
        if len(text) <= limit:
            return text
        half = (limit - 1) // 2
        return f"{text[:half]}...{text[-half:]}"


class ProgressPanel(ttk.Frame):
    """Stage list with state plus an indeterminate/determinate bar.

    Section 5.1: only ``textures`` and ``assemble`` report ``items`` with a
    total, so other stages get an indeterminate bar instead of an estimate.
    """

    _STATE_STYLES = {
        "pending": "Hint.TLabel",
        "running": "StepLabel.TLabel",
        "resumed": "StepLabel.TLabel",
        "done": "Success.TLabel",
        "failed": "Error.TLabel",
        "cancelled": "Error.TLabel",
    }

    def __init__(
        self,
        parent: tk.Misc,
        stages: tuple[str, ...],
        *,
        labels: dict[str, str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._labels = labels or {}
        self.stage_rows: dict[str, ttk.Label] = {}
        self._stage_state: dict[str, str] = {}
        for index, stage in enumerate(stages):
            label = ttk.Label(self, text=f"{self._display(stage)}: pending", style="Hint.TLabel")
            label.grid(row=index, column=0, sticky="w", pady=1)
            self.stage_rows[stage] = label
        self.bar = ttk.Progressbar(
            self, mode="indeterminate", style="Accent.Horizontal.TProgressbar"
        )
        self.bar.grid(row=len(stages), column=0, sticky="we", pady=(8, 4))
        self.elapsed_label = ttk.Label(self, text="elapsed: 0s", style="Hint.TLabel")
        self.elapsed_label.grid(row=len(stages) + 1, column=0, sticky="w")
        self.columnconfigure(0, weight=1)

    def _display(self, stage: str) -> str:
        return self._labels.get(stage, stage)

    def set_stage_state(self, stage: str, state: str) -> None:
        self._stage_state[stage] = state
        if stage in self.stage_rows:
            row_style = self._STATE_STYLES.get(state, "TLabel")
            self.stage_rows[stage].configure(text=f"{self._display(stage)}: {state}", style=row_style)

    def set_items(self, stage: str, done: int, total: int) -> None:
        if stage in self.stage_rows:
            self.stage_rows[stage].configure(text=f"{self._display(stage)}: {done}/{total}")
        if total > 0:
            self.bar.configure(mode="determinate", maximum=total, value=done)

    def current_stage_label(self) -> str:
        for stage, state in self._stage_state.items():
            if state in ("running", "resumed"):
                return self._display(stage)
        return ""

    def set_elapsed(self, seconds: float) -> None:
        self.elapsed_label.configure(text=f"elapsed: {seconds:.0f}s")


class CollapsiblePane(ttk.Frame):
    """An "Advanced" expander: collapsed by default, plain-text toggle.

    The body frame (``self.body``) is always constructed so callers can pack
    real widgets (existing step views, raw diagnostics) into it regardless of
    whether it is currently shown; only visibility toggles.
    """

    def __init__(self, parent: tk.Misc, title: str = "Advanced") -> None:
        super().__init__(parent)
        self._expanded = False
        self._title = title
        self.toggle = ttk.Button(
            self,
            text=f"▸ {title}",
            style="Disclosure.TButton",
            cursor="hand2",
            command=self._on_toggle,
        )
        self.toggle.pack(anchor="w")
        self.body = ttk.Frame(self)

    def _on_toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def set_expanded(self, value: bool) -> None:
        self._expanded = bool(value)
        arrow = "▾" if self._expanded else "▸"
        self.toggle.configure(text=f"{arrow} {self._title}")
        if self._expanded:
            self.body.pack(fill="both", expand=True, anchor="w", pady=(4, 0))
        else:
            self.body.pack_forget()

    @property
    def expanded(self) -> bool:
        return self._expanded


class ScrollableContainer(ttk.Frame):
    """A vertically scrollable region so a small window or long Advanced
    content never clips below the visible area; the mouse wheel and a
    visible scrollbar both work. ``self.body`` is where callers pack real
    content, exactly like a plain ``ttk.Frame``."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.canvas = tk.Canvas(
            self, highlightthickness=0, borderwidth=0, background=PALETTE["background"]
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._set_scrollbar)
        self.canvas.pack(side="left", fill="both", expand=True)

        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")

        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._on_wheel))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))

    def _set_scrollbar(self, first: str, last: str) -> None:
        self.scrollbar.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            if self.scrollbar.winfo_manager():
                self.scrollbar.pack_forget()
        elif not self.scrollbar.winfo_manager():
            self.scrollbar.pack(side="right", fill="y", before=self.canvas)

    def _on_body_configure(self, _event: object) -> None:
        # ``body`` is never height-pinned (see __init__), so its own natural
        # size -- and therefore this event -- updates every time a caller
        # packs or unpacks something inside it, not only on a window resize.
        # Forcing body's height here (an earlier version did, to stretch
        # short content to fill the viewport) made body's mapped size never
        # change on its own, so this event stopped firing for *later*
        # content changes -- e.g. "Find automatically" adding a candidate
        # row -- silently leaving the scrollregion stale and squeezing
        # whatever was packed last below the clipped-off bottom edge.
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_wheel(self, event: tk.Event) -> None:
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


class DetailsPane(ttk.Frame):
    """Raw code/detail view with a Copy button, for the error catalog."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.text = tk.Text(
            self,
            height=8,
            width=60,
            wrap="word",
            background=PALETTE["surface"],
            foreground=PALETTE["text"],
            insertbackground=PALETTE["text"],
            selectbackground=PALETTE["accent"],
            selectforeground=PALETTE["background"],
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=PALETTE["border"],
            highlightcolor=PALETTE["accent"],
            padx=8,
            pady=6,
            font="TkFixedFont",
        )
        self.text.grid(row=0, column=0, columnspan=2, sticky="nsew", pady=(0, 4))
        copy_button = ttk.Button(self, text="Copy", command=self.copy)
        copy_button.grid(row=1, column=1, sticky="e")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

    def set_text(self, value: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value)
        self.text.configure(state="disabled")

    def copy(self) -> None:
        value = self.text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(value)


class AcknowledgmentCheck(ttk.Frame):
    """A checkbox paired with its own separately wrapped label.

    A plain ``ttk.Checkbutton(text=a_long_multi_line_string)`` renders that
    whole block as the button's own label, and clam-derived themes vertically
    *center* the indicator against the full height of that label -- so for a
    several-line acknowledgment (section 3.1's baseline-limitations text) the
    checkbox ends up floating in the middle of the paragraph instead of
    beside its first line, and with no ``wraplength`` the text runs off the
    window edge instead of wrapping. This keeps the indicator pinned to the
    top-left of a normally wrapped, independently styled label; clicking the
    label (not just the small indicator) also toggles it.
    """

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.BooleanVar,
        *,
        command: Callable[[], None] | None = None,
        wraplength: int = 560,
    ) -> None:
        super().__init__(parent)
        self.checkbutton = ttk.Checkbutton(self, variable=variable, command=command)
        self.checkbutton.grid(row=0, column=0, sticky="nw", padx=(0, 8), pady=(2, 0))
        self.label = ttk.Label(self, text="", wraplength=wraplength, justify="left")
        self.label.grid(row=0, column=1, sticky="w")
        self.columnconfigure(1, weight=1)
        self.label.bind("<Button-1>", lambda _e: self.checkbutton.invoke())

    def set_text(self, text: str) -> None:
        self.label.configure(text=text)


class RadioRow(ttk.Frame):
    """A Radiobutton row with its own, separately wrapped label.

    ``ttk.Radiobutton`` has no ``wraplength`` option on the installed Tk
    build (confirmed by a ``TclError`` while reproducing this), so a long
    device row -- a model name plus a refusal reason -- either runs off the
    window edge or has to be silently truncated with a bare ellipsis,
    hiding the fix the reason names. Pairing the indicator with its own
    wrapped label keeps the whole reason visible and keeps the indicator at
    the row's first line rather than vertically centered against it.
    """

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.StringVar,
        value: str,
        text: str,
        *,
        state: str = "normal",
        command: Callable[[], None] | None = None,
        wraplength: int = 640,
    ) -> None:
        super().__init__(parent)
        self.radio = ttk.Radiobutton(self, variable=variable, value=value, state=state, command=command)
        self.radio.grid(row=0, column=0, sticky="nw", padx=(0, 8), pady=(1, 0))
        label_style = "Disabled.TLabel" if state == "disabled" else "TLabel"
        self.label = ttk.Label(
            self, text=text, style=label_style, wraplength=wraplength, justify="left"
        )
        self.label.grid(row=0, column=1, sticky="w")
        self.columnconfigure(1, weight=1)
        if state != "disabled":
            self.label.bind("<Button-1>", lambda _e: self.radio.invoke())


class OptionCard(tk.Frame):
    """A selectable card: bold title, muted description, the whole card
    (not just a small indicator dot) is the click target. Used for
    equal-weight, mutually exclusive choices such as the workflow picker,
    where a bare row of ``ttk.Radiobutton`` widgets reads as a cramped list
    rather than a set of real options."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.StringVar,
        value: str,
        title: str,
        description: str,
        *,
        command: Callable[[], None] | None = None,
        wraplength: int = 460,
    ) -> None:
        super().__init__(
            parent,
            background=PALETTE["surface"],
            highlightthickness=1,
            highlightbackground=PALETTE["border"],
            highlightcolor=PALETTE["accent"],
            bd=0,
        )
        self.variable = variable
        self.value = value
        self._command = command

        self.radio = ttk.Radiobutton(
            self,
            variable=variable,
            value=value,
            style="Card.TRadiobutton",
            takefocus=True,
            command=self._on_radio_command,
        )
        self.radio.grid(row=0, column=0, rowspan=2, sticky="nw", padx=(10, 6), pady=10)
        self.title_label = ttk.Label(self, text=title, style="CardTitle.TLabel")
        self.title_label.grid(row=0, column=1, sticky="w", padx=(0, 10), pady=(10, 0))
        self.body_label = ttk.Label(
            self, text=description, style="CardBody.TLabel", wraplength=wraplength, justify="left"
        )
        self.body_label.grid(row=1, column=1, sticky="w", padx=(0, 10), pady=(0, 10))
        self.columnconfigure(1, weight=1)

        for widget in (self, self.title_label, self.body_label):
            widget.bind("<Button-1>", self._on_click)
        variable.trace_add("write", lambda *_: self._refresh())
        self._refresh()

    def _on_click(self, _event: object) -> None:
        self.radio.invoke()

    def _on_radio_command(self) -> None:
        if self._command is not None:
            self._command()

    def _refresh(self) -> None:
        selected = self.variable.get() == self.value
        suffix = "Selected" if selected else ""
        fill = PALETTE["selected"] if selected else PALETTE["surface"]
        self.configure(
            background=fill,
            highlightbackground=PALETTE["accent"] if selected else PALETTE["border"],
        )
        self.title_label.configure(style=f"Card{suffix}Title.TLabel")
        self.body_label.configure(style=f"Card{suffix}Body.TLabel")
        self.radio.configure(style=f"Card{suffix}.TRadiobutton")
