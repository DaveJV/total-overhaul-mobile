"""Engine-faithful path normalization and collision keys.

Source basis (OpenMW, tags ``openmw-52-rc2`` = 6faeafe1b6 and
``openmw-0.51.0`` = f4bec41444; the relevant files are byte-identical):

* ``components/vfs/pathutil.hpp`` -- ``normalize(char)`` maps ``'\\\\'`` to
  ``'/'`` and applies ``Misc::StringUtils::toLower(char)``; the ordered steps are
  transform, collapse repeated separators, strip one leading separator.
* ``components/misc/strings/lower.hpp`` -- the mapping table lowercases plain
  ASCII ``A``-``Z`` only.  Bytes >= 0x80 are left untouched, so non-ASCII names
  are *not* case folded.
* ``components/vfs/manager.hpp`` -- the last registered archive wins; the index
  key is the normalized name.

The "target fold key" is deliberately separate.  The Android target filesystem
is treated as case-sensitive and unknown folding is not assumed; this key only
normalizes path separators so exact-path collisions can be counted.
"""

from __future__ import annotations

_ASCII_LOWER = {code: code + 32 for code in range(ord("A"), ord("Z") + 1)}


def ascii_lower_char(char: str) -> str:
    """Lowercase one character using OpenMW's ASCII-only table."""
    if len(char) != 1:
        raise ValueError("expected a single character")
    return chr(_ASCII_LOWER.get(ord(char), ord(char)))


def normalize_lookup_key(name: str) -> str:
    """Return the VFS lookup key for ``name``.

    Mirrors ``VFS::Path::normalizeFilename``: translate every character, then
    collapse runs of ``/``, then drop a single leading ``/``.  ``.`` and ``..``
    segments are not resolved by the engine and are preserved here.
    """
    translated = "".join(
        "/" if char == "\\" else ascii_lower_char(char) for char in name
    )
    collapsed = []
    previous_separator = False
    for char in translated:
        if char == "/":
            if previous_separator:
                continue
            previous_separator = True
        else:
            previous_separator = False
        collapsed.append(char)
    result = "".join(collapsed)
    if result.startswith("/"):
        result = result[1:]
    return result


def target_fold_key(name: str) -> str:
    """Return the separator-only key used for flattening collision analysis.

    No case folding and no Unicode normalization is applied: neither is proven
    for the target.  Backslashes are translated because they cannot appear in a
    POSIX path.
    """
    translated = name.replace("\\", "/")
    parts = [part for part in translated.split("/") if part not in ("", ".")]
    return "/".join(parts)


def is_ascii_only(name: str) -> bool:
    return all(ord(char) < 128 for char in name)
