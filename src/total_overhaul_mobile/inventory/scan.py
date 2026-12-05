"""Filesystem scanning and archive resolution with engine semantics.

Verified against ``components/vfs/filesystemarchive.cpp`` and
``components/files/collections.cpp`` (0.51.0 and 0.52 RC2):

* A directory layer is indexed recursively, following directory symlinks.
* Within one directory layer, two names that normalize to the same key are a
  duplicate: the first one encountered wins and a warning is logged.  Iteration
  order is filesystem order, so the winner is not stable.
* Fallback archives are resolved by scanning the configured data directories
  from last to first and comparing top-level file names case-insensitively
  (ASCII only).  A later directory shadows an earlier archive of the same name.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Iterator

from .lookup import ascii_lower_char

FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def ascii_lower(value: str) -> str:
    return "".join(ascii_lower_char(char) for char in value)


def ascii_ci_equal(left: str, right: str) -> bool:
    if len(left) != len(right):
        return False
    return all(ascii_lower_char(a) == ascii_lower_char(b) for a, b in zip(left, right))


def lexical_path_key(path: str) -> str:
    """Approximate ``std::filesystem::path`` equality for duplicate detection.

    Component count and spelling matter; case is preserved because the engine
    compares native path strings, and trailing separators are insignificant.
    """
    return os.path.normpath(path)


def resolve_existing_dirs(data_dirs: list[str]) -> tuple[list[str], list[str]]:
    existing: list[str] = []
    missing: list[str] = []
    for item in data_dirs:
        if os.path.isdir(item):
            existing.append(os.path.normpath(item))
        else:
            missing.append(item)
    return existing, missing


def dedupe_dirs(data_dirs: list[str]) -> tuple[list[str], list[str]]:
    seen: set[str] = set()
    unique: list[str] = []
    duplicates: list[str] = []
    for item in data_dirs:
        key = lexical_path_key(item)
        if key in seen:
            duplicates.append(item)
            continue
        seen.add(key)
        unique.append(item)
    return unique, duplicates


def resolve_archive(name: str, data_dirs: list[str]) -> str | None:
    """Resolve an archive name the way ``Files::Collections::getPath`` does."""
    for directory in reversed(data_dirs):
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            continue
        for entry in entries:
            if ascii_ci_equal(entry.name, name):
                return os.path.join(directory, entry.name)
    return None


@dataclass
class ScanIssue:
    kind: str
    path: str
    detail: str = ""


@dataclass
class DirectoryScan:
    files: list[tuple[str, int, str]] = field(default_factory=list)  # (rel, bytes, abs)
    issues: list[ScanIssue] = field(default_factory=list)
    directory_count: int = 0


def scan_directory(root: str, *, follow_symlinks: bool = True) -> DirectoryScan:
    """Scan one data directory, reporting links and unreadable entries.

    Cycle protection is per ancestry chain, not global, because the engine
    indexes a symlinked directory under each path that reaches it.
    """
    result = DirectoryScan()
    root_real = os.path.realpath(root)
    # (absolute path, relative path, realpath ancestors)
    stack: list[tuple[str, str, frozenset[str]]] = [(root, "", frozenset({root_real}))]

    while stack:
        absolute, relative, ancestors = stack.pop()
        result.directory_count += 1
        try:
            with os.scandir(absolute) as iterator:
                entries = list(iterator)
        except OSError as exc:
            result.issues.append(ScanIssue("unreadable", absolute, str(exc)))
            continue

        for entry in entries:
            entry_relative = f"{relative}/{entry.name}" if relative else entry.name
            try:
                attributes = entry.stat(follow_symlinks=False).st_file_attributes
            except (OSError, AttributeError):
                attributes = 0
            is_link = entry.is_symlink() or bool(attributes & FILE_ATTRIBUTE_REPARSE_POINT)
            if is_link:
                result.issues.append(
                    ScanIssue("symlink", entry.path, f"relative {entry_relative}")
                )
            try:
                if entry.is_dir(follow_symlinks=follow_symlinks):
                    real = os.path.realpath(entry.path)
                    if real in ancestors:
                        result.issues.append(
                            ScanIssue("symlink_cycle", entry.path, f"relative {entry_relative}")
                        )
                        continue
                    stack.append((entry.path, entry_relative, ancestors | {real}))
                elif entry.is_file(follow_symlinks=follow_symlinks):
                    try:
                        size = entry.stat(follow_symlinks=follow_symlinks).st_size
                    except OSError:
                        size = 0
                    result.files.append((entry_relative, size, entry.path))
            except OSError as exc:
                result.issues.append(ScanIssue("unreadable", entry.path, str(exc)))

    return result


def is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath(
            [os.path.abspath(path), os.path.abspath(root)]
        ) == os.path.abspath(root)
    except ValueError:
        return False


def relative_to(path: str, root: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")
