"""Shared ttk widgets (docs/release-beta.md section 7.1)."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable


class StepHeader(ttk.Frame):
    def __init__(self, parent: tk.Misc, title: str, subtitle: str = "") -> None:
        super().__init__(parent)
        ttk.Label(self, text=title, style="Header.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(self, text=subtitle).pack(anchor="w")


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
            label = ttk.Label(self, text=f"{self._display(stage)}: pending")
            label.grid(row=index, column=0, sticky="w")
            self.stage_rows[stage] = label
        self.bar = ttk.Progressbar(self, mode="indeterminate")
        self.bar.grid(row=len(stages), column=0, sticky="we", pady=4)
        self.elapsed_label = ttk.Label(self, text="elapsed: 0s")
        self.elapsed_label.grid(row=len(stages) + 1, column=0, sticky="w")

    def _display(self, stage: str) -> str:
        return self._labels.get(stage, stage)

    def set_stage_state(self, stage: str, state: str) -> None:
        self._stage_state[stage] = state
        if stage in self.stage_rows:
            self.stage_rows[stage].configure(text=f"{self._display(stage)}: {state}")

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
        self._expanded = tk.BooleanVar(self, value=False)
        self.toggle = ttk.Checkbutton(
            self,
            text=f"▸ {title}",
            variable=self._expanded,
            command=self._on_toggle,
        )
        self.toggle.pack(anchor="w")
        self._title = title
        self.body = ttk.Frame(self)

    def _on_toggle(self) -> None:
        expanded = self._expanded.get()
        arrow = "▾" if expanded else "▸"
        self.toggle.configure(text=f"{arrow} {self._title}")
        if expanded:
            self.body.pack(fill="both", expand=True, anchor="w", pady=(4, 0))
        else:
            self.body.pack_forget()

    def set_expanded(self, value: bool) -> None:
        self._expanded.set(value)
        self._on_toggle()

    @property
    def expanded(self) -> bool:
        return bool(self._expanded.get())


class ScrollableContainer(ttk.Frame):
    """A vertically scrollable region so a small window or long Advanced
    content never clips below the visible area; the mouse wheel and a
    visible scrollbar both work. ``self.body`` is where callers pack real
    content, exactly like a plain ``ttk.Frame``."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")

        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._on_wheel))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))

    def _on_body_configure(self, _event: object) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)

    def _on_wheel(self, event: tk.Event) -> None:
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


class DetailsPane(ttk.Frame):
    """Raw code/detail view with a Copy button, for the error catalog."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.text = tk.Text(self, height=6, width=60, wrap="word")
        self.text.grid(row=0, column=0, columnspan=2, sticky="nsew")
        copy_button = ttk.Button(self, text="Copy", command=self.copy)
        copy_button.grid(row=1, column=1, sticky="e")

    def set_text(self, value: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value)
        self.text.configure(state="disabled")

    def copy(self) -> None:
        value = self.text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(value)
