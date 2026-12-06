"""Section 7.1: model.py and validate.py must not import tkinter.

Checked with ``ast`` rather than an actual import, so the assertion holds
even if some other module in the process has already imported tkinter.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

GUI_ROOT = Path(__file__).resolve().parents[2] / "src" / "total_overhaul_mobile" / "gui"


def _imports_tkinter(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] == "tkinter" for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split(".")[0] == "tkinter":
                return True
    return False


class NoTkinterImportTests(unittest.TestCase):
    def test_model_has_no_tkinter_import(self) -> None:
        self.assertFalse(_imports_tkinter(GUI_ROOT / "model.py"))

    def test_validate_has_no_tkinter_import(self) -> None:
        self.assertFalse(_imports_tkinter(GUI_ROOT / "validate.py"))
