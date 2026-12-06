"""Read-only discovery of conventional Morrowind / Total Overhaul locations.

This never reads or modifies game or mod file *contents*, never touches a
phone, and never makes a network call. It only checks for the presence of a
small, fixed list of marker files at conventional installer locations, plus a
depth- and entry-bounded listing of folders already named by the user's own
``openmw.cfg`` ``data=`` entries (never an unbounded full-drive search).

Every result is a :class:`Candidate` the caller must show the user and get an
explicit confirmation for (a "this looks right" click). Nothing here ever
assigns a ``WizardState`` field directly -- that stays the GUI layer's job,
preserving the existing "nothing is preselected without an explicit choice"
rule the rest of the wizard already follows.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Bounded so a confused mount (a huge network share mapped as a drive letter)
# cannot turn this into an unbounded scan; both limits are hit independently.
_MAX_SCAN_DEPTH = 3
_MAX_ENTRIES_PER_SEARCH = 4000


@dataclass(frozen=True)
class Candidate:
    path: Path
    evidence: str
    confidence: str  # "high" | "medium" -- for display only, never auto-selects


def _documents_roots() -> list[Path]:
    home = Path.home()
    roots = [home / "Documents", home / "OneDrive" / "Documents"]
    return [root for root in roots if root.is_dir()]


def _candidate_drives() -> list[Path]:
    drives = []
    for letter in "CDEFG":
        drive = Path(f"{letter}:/")
        if drive.is_dir():
            drives.append(drive)
    return drives


# Conventional, well-known installer subpaths only -- no guessing beyond
# what Steam, GOG and a plain manual install actually produce.
_MORROWIND_SUBPATHS: tuple[str, ...] = (
    "Program Files (x86)/Steam/steamapps/common/Morrowind",
    "Program Files/Steam/steamapps/common/Morrowind",
    "Steam/steamapps/common/Morrowind",
    "SteamLibrary/steamapps/common/Morrowind",
    "GOG Games/Morrowind",
    "Games/Morrowind",
    "Morrowind",
)


def find_morrowind_candidates() -> list[Candidate]:
    """Probe fixed conventional locations for an installed Morrowind, and for
    an existing OpenMW configuration (the thing the wizard actually needs)."""

    found: list[Candidate] = []
    seen: set[Path] = set()
    for drive in _candidate_drives():
        for sub in _MORROWIND_SUBPATHS:
            root = drive / sub
            esm = root / "Data Files" / "Morrowind.esm"
            if esm.is_file() and root not in seen:
                seen.add(root)
                found.append(
                    Candidate(
                        root,
                        f"Morrowind game files found at {esm}",
                        "high",
                    )
                )
    for documents in _documents_roots():
        cfg = documents / "My Games" / "OpenMW" / "openmw.cfg"
        if cfg.is_file() and cfg.parent not in seen:
            seen.add(cfg.parent)
            found.append(
                Candidate(
                    cfg.parent,
                    f"OpenMW configuration found at {cfg}",
                    "high",
                )
            )
    return found


def find_total_overhaul_candidates(search_roots: list[Path]) -> list[Candidate]:
    """Within already-known folders (the data dirs from a confirmed
    ``openmw.cfg``, or a Morrowind game root), look for a folder whose name
    contains "total overhaul". Read-only, depth- and entry-bounded, and never
    leaves the given roots."""

    found: list[Candidate] = []
    seen: set[Path] = set()
    budget = _MAX_ENTRIES_PER_SEARCH
    for root in search_roots:
        root = Path(root)
        if not root.is_dir():
            continue
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack and budget > 0:
            current, depth = stack.pop()
            try:
                entries = list(os.scandir(current))
            except OSError:
                continue
            budget -= len(entries)
            for entry in entries:
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if not is_dir:
                    continue
                path = Path(entry.path)
                if "total overhaul" in entry.name.lower() and path not in seen:
                    seen.add(path)
                    found.append(
                        Candidate(path, f"Folder name matches: {entry.name}", "medium")
                    )
                elif depth + 1 < _MAX_SCAN_DEPTH:
                    stack.append((path, depth + 1))
    return found


def search_roots_from_config(config_path: Path) -> list[Path]:
    """Data dirs from a confirmed ``openmw.cfg``, for the Total Overhaul
    search above. Read-only; returns nothing if the config cannot be parsed."""

    from total_overhaul_mobile.inventory.config import parse_openmw_cfg

    candidate = config_path / "openmw.cfg" if config_path.is_dir() else config_path
    if not candidate.is_file():
        return []
    try:
        model = parse_openmw_cfg(candidate)
    except Exception:
        return []
    roots = [Path(item) for item in getattr(model, "data_dirs", []) or []]
    return [root for root in roots if root.is_dir()]
