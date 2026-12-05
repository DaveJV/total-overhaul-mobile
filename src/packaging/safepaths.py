"""Target-path safety checks.

Target paths are POSIX-relative names under the OpenMW data root.  The source
profile is authored on Windows, so raw spellings may contain backslashes and
non-ASCII characters.  Nothing is case folded here; folding belongs to the
collision analysis and only after the target filesystem is proven.

Rules (fail closed):

* relative only: no drive letters, UNC prefixes or leading separators;
* no empty, ``.`` or ``..`` segments and no repeated separators;
* no NUL, control or DEL characters;
* each segment at most 255 UTF-8 bytes, the whole path at most 4096 bytes;
* segments must be creatable by the Windows staging host, so reserved device
  names and names ending in a space or dot are rejected;
* the final component may not be a directory-only name (already covered by
  the segment rules).
"""

from __future__ import annotations

import os
from pathlib import Path

MAX_SEGMENT_BYTES = 255
MAX_PATH_BYTES = 4096
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


class UnsafePath(ValueError):
    """Raised when a path cannot be represented safely in the staging tree."""


def _check_segment(segment: str) -> None:
    if not segment:
        raise UnsafePath("empty path segment")
    if segment in (".", ".."):
        raise UnsafePath(f"relative segment {segment!r} is not allowed")
    if segment != segment.strip():
        raise UnsafePath(f"segment {segment!r} has leading or trailing whitespace")
    if segment.endswith("."):
        raise UnsafePath(f"segment {segment!r} ends with a dot")
    if any(char in '<>:"|?*' for char in segment):
        raise UnsafePath(f"segment {segment!r} contains a Windows-invalid character")
    stem = segment.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED:
        raise UnsafePath(f"segment {segment!r} is a reserved Windows device name")
    if len(segment.encode("utf-8", "surrogatepass")) > MAX_SEGMENT_BYTES:
        raise UnsafePath(f"segment {segment!r} exceeds {MAX_SEGMENT_BYTES} bytes")


def validate_target_path(path: str) -> str:
    """Return ``path`` with ``\\`` translated to ``/`` or raise ``UnsafePath``."""
    if not isinstance(path, str):
        raise UnsafePath("path must be a string")
    if not path:
        raise UnsafePath("path is empty")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in path):
        raise UnsafePath("path contains a control character")
    translated = path.replace("\\", "/")
    if translated.startswith("/"):
        raise UnsafePath("absolute paths are not allowed")
    if len(translated) >= 2 and translated[1] == ":":
        raise UnsafePath("drive-letter paths are not allowed")
    if translated.startswith("//"):
        raise UnsafePath("UNC paths are not allowed")
    segments = translated.split("/")
    for segment in segments:
        _check_segment(segment)
    normalized = "/".join(segments)
    if len(normalized.encode("utf-8", "surrogatepass")) > MAX_PATH_BYTES:
        raise UnsafePath(f"path exceeds {MAX_PATH_BYTES} UTF-8 bytes")
    return normalized


def target_key(path: str) -> str:
    """Separator-normalized exact key.  No case or Unicode folding."""
    return validate_target_path(path)


def resolve_under(root: str | Path, relative: str) -> Path:
    """Resolve ``relative`` under ``root`` and refuse an escape.

    Symlinks already present under ``root`` are resolved, so a link cannot be
    used to place output outside the explicit staging tree.
    """
    base = Path(root).resolve()
    candidate = (base / validate_target_path(relative)).resolve()
    if candidate != base and base not in candidate.parents:
        raise UnsafePath(f"{relative!r} escapes {base}")
    return candidate


def is_same_or_child(path: str | Path, root: str | Path) -> bool:
    try:
        return os.path.commonpath(
            [os.path.abspath(path), os.path.abspath(root)]
        ) == os.path.abspath(root)
    except ValueError:
        return False
