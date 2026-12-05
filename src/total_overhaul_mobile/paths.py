"""One shared target-path policy for inventory, textures, assembly and transport.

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
* the absolute remote path (target root plus relative) stays within 4096 bytes;
* the host path stays within ``MAX_PATH`` unless Windows long paths are enabled.

``check`` reports a verdict and never raises, so planning can accumulate rows.
``validate_target_path`` and ``resolve_under`` raise at write time.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

MAX_SEGMENT_BYTES = 255
MAX_PATH_BYTES = 4096
MAX_HOST_PATH_CHARS = 259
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


def long_paths_enabled() -> bool:
    """Best-effort probe of the Windows long-path policy."""
    if os.name != "nt":
        return True
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\FileSystem",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "LongPathsEnabled")
        return int(value) == 1
    except (ImportError, OSError, ValueError, TypeError):
        return False


@dataclass(frozen=True)
class PathVerdict:
    """Outcome of one path check; planning reports, writing raises."""

    ok: bool
    relative: str | None = None
    code: str | None = None
    detail: str = ""
    remote_path: str | None = None
    host_path: str | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "relative": self.relative,
            "code": self.code,
            "detail": self.detail,
            "remote_path": self.remote_path,
            "host_path": self.host_path,
        }


def check(
    relative: str,
    *,
    host_root: str | Path | None = None,
    target_root: str | None = None,
    max_host_path: int = MAX_HOST_PATH_CHARS,
) -> PathVerdict:
    """Validate one relative target path and report instead of raising."""
    try:
        normalized = validate_target_path(relative)
    except UnsafePath as exc:
        return PathVerdict(False, None, "unsafe_relative_path", str(exc))
    remote: str | None = None
    if target_root is not None:
        root = str(target_root).rstrip("/")
        if not root.startswith("/"):
            return PathVerdict(
                False,
                normalized,
                "target_root_not_absolute",
                f"target root is not absolute POSIX: {target_root!r}",
            )
        remote = f"{root}/{normalized}"
        if len(remote.encode("utf-8", "surrogatepass")) > MAX_PATH_BYTES:
            return PathVerdict(
                False,
                normalized,
                "remote_path_too_long",
                f"absolute remote path exceeds {MAX_PATH_BYTES} UTF-8 bytes",
                remote_path=remote,
            )
    host: str | None = None
    if host_root is not None:
        candidate = Path(host_root) / Path(*normalized.split("/"))
        host = str(candidate)
        if not long_paths_enabled() and len(host) + 1 > max_host_path:
            return PathVerdict(
                False,
                normalized,
                "host_path_too_long",
                f"host path exceeds {max_host_path} characters and long paths "
                "are not enabled",
                remote_path=remote,
                host_path=host,
            )
    return PathVerdict(
        True,
        normalized,
        remote_path=remote,
        host_path=host,
    )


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


def posix_is_within(path: str, root: str) -> bool:
    """Pure POSIX containment for absolute device paths.

    Device paths are never resolved against the host filesystem, so this
    compares the exact normalized spellings.  ``path == root`` and any child
    path are both inside ``root``.
    """

    if not isinstance(path, str) or not isinstance(root, str):
        return False
    cleaned = path.rstrip("/")
    cleaned_root = root.rstrip("/")
    if not cleaned or not cleaned_root or not cleaned_root.startswith("/"):
        return False
    return cleaned == cleaned_root or cleaned.startswith(cleaned_root + "/")


def posix_paths_overlap(first: str, second: str) -> bool:
    """True when either absolute device path contains the other."""

    return posix_is_within(first, second) or posix_is_within(second, first)


_LAUNCHER_OPENMW_ROOT = re.compile(
    r"^/(?:sdcard|storage/emulated/\d+)/Android/data/[^/]+/files/OpenMW(?:/config)?$"
)


def is_launcher_owned_config_path(path: str) -> bool:
    """True for the launcher's known OpenMW external-files and config paths.

    The converter may read ``resources/vfs-mw`` below the user-files root, but
    it must never install generated config there.  A new sibling such as
    ``.../files/OpenMW-config`` is not matched.
    """

    if not isinstance(path, str):
        return False
    return bool(_LAUNCHER_OPENMW_ROOT.match(path.rstrip("/")))
