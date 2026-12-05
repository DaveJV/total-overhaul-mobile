"""Read-only access to the inventory manifest v1.1.

The manifest is JSON Lines and may be large.  Rows are streamed; the planner
never rewrites the shared file and only reads the fields it needs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator


def iter_manifest(path: Path) -> Iterator[dict]:
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number}: manifest row is not an object")
            yield row


def effective_texture_rows(path: Path) -> Iterator[dict]:
    for row in iter_manifest(path):
        if row.get("kind") != "texture":
            continue
        if row.get("effective") is not True:
            continue
        yield row
