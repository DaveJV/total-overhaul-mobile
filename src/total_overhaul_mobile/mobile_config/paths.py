"""Target path construction and validation for the Android profile.

The module never touches the source profile or the phone.  It maps each
effective source data directory to one explicit directory below a caller
supplied target root, preserving the original order.  Directory order is what
the VFS uses to resolve assets, so it must not be sorted or flattened.

Path rules are deliberately stricter than Android/ext4: generated paths must
also be safe to stage from Windows, must not contain traversal segments, and
must not use reserved device names.  Case and Unicode folding of the target
filesystem remain unproven (G0 is provisional), so non-ASCII components are
kept verbatim and reported as warnings instead of being normalized.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

_WINDOWS_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_BAD_CHARS = set('<>:"|?*')
_CONTROL = {chr(code) for code in range(0x20)} | {"\x7f"}
_MAX_COMPONENT_BYTES = 255
_MAX_RELATIVE_BYTES = 1024
_MAX_ABSOLUTE_BYTES = 4096


class TargetPathError(ValueError):
    """Raised when a target path is unsafe or ambiguous."""


@dataclass
class PathCheck:
    value: str
    warnings: list[str] = field(default_factory=list)


def _check_component(component: str, *, label: str) -> list[str]:
    warnings: list[str] = []
    if not component:
        raise TargetPathError(f"{label}: empty path component")
    if component in (".", ".."):
        raise TargetPathError(f"{label}: traversal component {component!r}")
    if "\\" in component:
        raise TargetPathError(f"{label}: backslash in component {component!r}")
    if any(char in _CONTROL for char in component):
        raise TargetPathError(f"{label}: control character in {component!r}")
    if any(char in _BAD_CHARS for char in component):
        raise TargetPathError(f"{label}: reserved character in {component!r}")
    if component[-1] in (" ", "."):
        raise TargetPathError(f"{label}: component ends with space or dot: {component!r}")
    stem = component.split(".", 1)[0].lower()
    if stem in _WINDOWS_RESERVED:
        raise TargetPathError(f"{label}: reserved device name {component!r}")
    encoded = component.encode("utf-8")
    if len(encoded) > _MAX_COMPONENT_BYTES:
        raise TargetPathError(
            f"{label}: component is {len(encoded)} bytes, limit {_MAX_COMPONENT_BYTES}"
        )
    if any(ord(char) >= 0x80 for char in component):
        warnings.append(
            f"{label}: non-ASCII component {component!r}; target folding is unverified"
        )
    return warnings


def validate_target_root(root: str) -> PathCheck:
    """Validate an absolute POSIX target root.

    Android storage paths are POSIX.  A Windows drive letter or backslash is
    rejected so a desktop path can never be emitted into a mobile config.
    """
    if not root:
        raise TargetPathError("target root is empty")
    if _DRIVE_RE.match(root):
        raise TargetPathError(f"target root looks like a Windows drive path: {root!r}")
    if "\\" in root:
        raise TargetPathError(f"target root contains backslashes: {root!r}")
    if not root.startswith("/"):
        raise TargetPathError(f"target root must be absolute POSIX: {root!r}")
    if root != "/" and root.endswith("/"):
        raise TargetPathError(f"target root must not end with a separator: {root!r}")
    components = root.split("/")[1:]
    if not components:
        raise TargetPathError("target root must not be the filesystem root")
    warnings: list[str] = []
    for component in components:
        warnings.extend(_check_component(component, label="target root"))
    if len(root.encode("utf-8")) > _MAX_ABSOLUTE_BYTES:
        raise TargetPathError("target root exceeds the absolute path length limit")
    return PathCheck(value=root, warnings=warnings)


def validate_relative_path(relative: str) -> PathCheck:
    """Validate a relative POSIX path used below the target root."""
    if not relative:
        raise TargetPathError("relative target path is empty")
    if relative.startswith("/"):
        raise TargetPathError(f"relative target path must not be absolute: {relative!r}")
    if "\\" in relative:
        raise TargetPathError(f"relative target path contains backslashes: {relative!r}")
    if _DRIVE_RE.match(relative):
        raise TargetPathError(f"relative target path contains a drive letter: {relative!r}")
    if relative.endswith("/"):
        raise TargetPathError(f"relative target path must not end with '/': {relative!r}")
    if len(relative.encode("utf-8")) > _MAX_RELATIVE_BYTES:
        raise TargetPathError("relative target path exceeds the length limit")
    warnings: list[str] = []
    for component in relative.split("/"):
        warnings.extend(_check_component(component, label="relative target path"))
    return PathCheck(value=relative, warnings=warnings)


def join_target(root: str, relative: str) -> str:
    validate_target_root(root)
    validate_relative_path(relative)
    return f"{root}/{relative}"


@dataclass(frozen=True)
class PathMapping:
    """One source data directory and its target location."""

    source_path: str
    target_relative: str
    target_path: str
    kind: str
    label: str
    reason: str = ""


@dataclass
class TargetLayout:
    root: str
    prefix: str
    mappings: list[PathMapping]
    excluded: list[dict[str, str]]
    warnings: list[str]
    errors: list[str]
    base_game_source: str | None = None
    base_game_target: str | None = None

    def included_sources(self) -> list[str]:
        return [mapping.source_path for mapping in self.mappings]

    def target_dirs(self) -> list[str]:
        return [mapping.target_path for mapping in self.mappings]

    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "prefix": self.prefix,
            "base_game_source": self.base_game_source,
            "base_game_target": self.base_game_target,
            "mappings": [
                {
                    "source_path": mapping.source_path,
                    "target_relative": mapping.target_relative,
                    "target_path": mapping.target_path,
                    "kind": mapping.kind,
                    "label": mapping.label,
                    "reason": mapping.reason,
                }
                for mapping in self.mappings
            ],
            "excluded": list(self.excluded),
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([_norm(path), _norm(root)]) == _norm(root)
    except ValueError:
        return False


def install_root_from_vfs(engine_vfs_dir: str) -> str | None:
    """Derive the engine installation root from ``<install>/resources/vfs``."""
    if not engine_vfs_dir:
        return None
    normalized = os.path.normpath(engine_vfs_dir)
    if os.path.basename(normalized).lower() != "vfs":
        return None
    resources = os.path.dirname(normalized)
    return os.path.dirname(resources)


def classify_source_dir(source: str, *, install_root: str | None) -> tuple[str, str]:
    """Return ``(kind, reason)`` for one source data directory.

    Engine-owned directories are excluded: the Android app ships its own
    ``resources`` payload and ``resources/vfs-mw`` equivalent, so copying the
    PC engine's built-in resources would be wrong and waste space.
    """
    if install_root and is_within(source, install_root):
        return "engine", "PC engine installation resources are provided by the target app"
    return "data", ""


def build_layout(
    source_dirs: list[str],
    *,
    target_root: str,
    engine_vfs_dir: str = "",
    prefix: str = "mod-",
    base_game_dir: str | None = None,
) -> TargetLayout:
    """Map source data directories to the Android game-root layout.

    The Andiweli launcher discovers the base ``Data Files`` directory plus every
    immediate sibling directory of it (``ModsPaths.allDataDirectories``).  The
    layout therefore maps the base game directory to ``<root>/Data Files`` and
    each additional directory to one ordered ``<root>/<prefix><NNNN>`` sibling.
    Nested prefixes are rejected because a nested directory would not be
    discovered by the launcher.
    """
    root_check = validate_target_root(target_root)
    if "/" in prefix:
        raise TargetPathError("layout prefix must be a single path component")
    sample = f"{prefix}0000"
    prefix_check = validate_relative_path(sample)
    warnings = list(root_check.warnings) + list(prefix_check.warnings)

    install_root = install_root_from_vfs(engine_vfs_dir)
    included: list[str] = []
    excluded: list[dict[str, str]] = []
    errors: list[str] = []
    seen_sources: dict[str, str] = {}

    for source in source_dirs:
        key = _norm(source)
        if key in seen_sources:
            errors.append(
                f"duplicate source data dir maps twice: {source!r} and "
                f"{seen_sources[key]!r}"
            )
            continue
        seen_sources[key] = source
        kind, reason = classify_source_dir(source, install_root=install_root)
        if kind == "engine":
            excluded.append({"source_path": source, "reason": reason})
            continue
        included.append(source)

    resolved_base = _resolve_base_game(included, base_game_dir)
    if resolved_base is None:
        warnings.append(
            "base game directory is not identified; every directory is mapped "
            "as a sibling and the launcher's Data Files path will not match"
        )
    elif base_game_dir and _norm(resolved_base) != _norm(base_game_dir):
        warnings.append(
            f"requested base game dir {base_game_dir!r} is not an included "
            f"source; using {resolved_base!r}"
        )

    mappings: list[PathMapping] = []
    mod_index = 0
    for source in included:
        if resolved_base is not None and _norm(source) == _norm(resolved_base):
            relative = "Data Files"
            kind = "game"
        else:
            relative = f"{prefix}{mod_index:04d}"
            mod_index += 1
            kind = "mod"
        check = validate_relative_path(relative)
        warnings.extend(check.warnings)
        label = os.path.basename(os.path.normpath(source)) or "data"
        mappings.append(
            PathMapping(
                source_path=source,
                target_relative=relative,
                target_path=join_target(target_root, relative),
                kind=kind,
                label=label,
            )
        )

    targets = [mapping.target_path for mapping in mappings]
    if len(set(targets)) != len(targets):
        errors.append("target layout contains duplicate target paths")

    base_mapping = next(
        (mapping for mapping in mappings if mapping.kind == "game"), None
    )
    return TargetLayout(
        root=target_root,
        prefix=prefix,
        mappings=mappings,
        excluded=excluded,
        warnings=warnings,
        errors=errors,
        base_game_source=base_mapping.source_path if base_mapping else None,
        base_game_target=base_mapping.target_path if base_mapping else None,
    )


def _resolve_base_game(
    included: list[str], requested: str | None
) -> str | None:
    if requested is not None:
        for source in included:
            if _norm(source) == _norm(requested):
                return source
    for source in included:
        if os.path.basename(os.path.normpath(source)).lower() == "data files":
            return source
    return None
