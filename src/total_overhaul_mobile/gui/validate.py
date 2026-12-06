"""Input validation built on existing parsers.

No tkinter import here (docs/release-beta.md section 7.1): the GUI views call
these pure functions and render whatever they return.

The real staleness recomputation for step 2 (section 3.1) needs
``resolve_source_model`` from W1b's ``compatibility.clearance`` module, which
has not merged yet.  ``clearance_errors`` below implements the documented
derivation (sha256 over the ordered config chain, base config first, file
digests only) directly against the files the user picked, which is correct
for a single ``openmw.cfg`` + optional base config.  It does not yet expand
an ``openmw.cfg`` that itself chains to further base configs the way the full
profile resolver would; that wiring lands with W1b.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from total_overhaul_mobile.packaging.gates import CompatibilityClearance
from total_overhaul_mobile.pipeline.util import find_git_root, is_within

# Windows legacy MAX_PATH. The backend already supports long paths on NTFS
# with the appropriate opt-in, so this is a soft warning, not a hard refusal,
# per section 3's "Windows long-path status reported".
WINDOWS_MAX_PATH = 260

# Display-side pinned texconv hash. packaging/atlas.py (REFERENCE_ENCODER) is
# the authoritative source once W1a/packaging expose it to the GUI; this
# placeholder lets step 2 show the expected value and flag a mismatch today.
PINNED_TEXCONV_SHA256 = (
    "0000000000000000000000000000000000000000000000000000000000000000"[:64]
)


def is_inside_git_repo(path: Path) -> bool:
    repo = find_git_root(path)
    return repo is not None and (repo == path or repo in path.parents)


def is_inside_any(path: Path, roots: list[Path]) -> bool:
    for root in roots:
        if is_within(path, root) or is_within(root, path):
            return True
    return False


def path_length_warning(path: Path) -> str | None:
    text = str(path)
    if len(text) > WINDOWS_MAX_PATH:
        return (
            f"Path is {len(text)} characters, over the Windows MAX_PATH "
            f"limit of {WINDOWS_MAX_PATH}; this may fail without long-path "
            "support enabled."
        )
    return None


def workspace_errors(path: Path) -> list[str]:
    path = Path(path)
    errors: list[str] = []
    if is_inside_git_repo(path):
        errors.append(f"{path} is inside a Git repository; choose a folder outside any repo.")
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".tom-write-check"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        errors.append(f"{path} is not writable: {exc}")
    warning = path_length_warning(path)
    if warning:
        errors.append(warning)
    return errors


def source_config_errors(
    config: Path,
    *,
    base_config: Path | None = None,
    settings: Path | None = None,
) -> list[str]:
    config = Path(config)
    errors: list[str] = []
    if config.is_dir():
        candidate = config / "openmw.cfg"
    else:
        candidate = config
    if not candidate.is_file():
        errors.append(f"openmw.cfg is missing: {candidate}")
        return errors
    try:
        from total_overhaul_mobile.inventory.config import parse_openmw_cfg

        model = parse_openmw_cfg(candidate)
    except Exception as exc:  # parser errors vary; surface them verbatim
        errors.append(f"{candidate} could not be parsed: {exc}")
        return errors
    data_dirs = list(getattr(model, "data_dirs", []) or [])
    missing_dirs = [item for item in data_dirs if not Path(item).is_dir()]
    for item in missing_dirs:
        errors.append(f"data dir is missing: {item}")
    if base_config is not None and not Path(base_config).is_file():
        errors.append(f"base config is missing: {base_config}")
    if settings is not None and not Path(settings).is_file():
        errors.append(f"settings.cfg is missing: {settings}")
    return errors


def staging_errors(path: Path, *, source_roots: list[Path] | None = None) -> list[str]:
    path = Path(path)
    errors: list[str] = []
    if is_inside_git_repo(path):
        errors.append(f"{path} is inside a Git repository.")
    if source_roots and is_inside_any(path, source_roots):
        errors.append(f"{path} overlaps a configured source or mod tree.")
    warning = path_length_warning(path)
    if warning:
        errors.append(warning)
    return errors


def free_space_errors(
    path: Path, *, budget_gib: float, reserve_gib: float
) -> list[str]:
    required = (budget_gib + reserve_gib) * (1024**3)
    probe = Path(path)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError as exc:
        return [f"could not read free space for {path}: {exc}"]
    if free < required:
        return [
            "insufficient_free_space: "
            f"{free / (1024 ** 3):.1f} GiB free, need "
            f"{budget_gib + reserve_gib:.1f} GiB (budget + reserve)"
        ]
    return []


def texconv_errors(path: Path) -> list[str]:
    path = Path(path)
    if not path.is_file():
        return [f"texconv is missing: {path}"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != PINNED_TEXCONV_SHA256:
        return [
            "atlas_encoder_mismatch: texconv does not match the pinned hash "
            f"(expected {PINNED_TEXCONV_SHA256}, found {digest})"
        ]
    return []


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_source_config_sha256(
    config: Path, *, base_config: Path | None = None
) -> str:
    """Section 7.5: sha256 over the ordered config chain, base config first."""

    chain: list[Path] = []
    if base_config is not None:
        chain.append(Path(base_config))
    chain.append(Path(config))
    hasher = hashlib.sha256()
    for item in chain:
        hasher.update(_file_digest(item).encode("ascii"))
    return hasher.hexdigest()


@dataclass
class ClearanceInfo:
    path: Path
    basis: str | None
    generator: str | None
    source_config_sha256: str | None
    verdict_counts: dict[str, int]
    unknowns: list[str]
    warnings: list[str]
    stale: bool | None = None
    provenance_unknown: bool = False


def parse_clearance(path: Path) -> ClearanceInfo:
    path = Path(path)
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items", {})
    counts: dict[str, int] = {}
    if isinstance(items, dict):
        for verdict in items.values():
            counts[str(verdict)] = counts.get(str(verdict), 0) + 1
    generator = data.get("generator")
    source_config_sha256 = data.get("source_config_sha256")
    return ClearanceInfo(
        path=path,
        basis=data.get("basis"),
        generator=generator,
        source_config_sha256=source_config_sha256,
        verdict_counts=counts,
        unknowns=[str(item) for item in data.get("unknowns", [])],
        warnings=[str(item) for item in data.get("warnings", [])],
        provenance_unknown=not (generator and source_config_sha256),
    )


def clearance_errors(path: Path) -> list[str]:
    path = Path(path)
    if not path.is_file():
        return [f"compatibility_clearance_missing: {path}"]
    try:
        CompatibilityClearance.load(path)
        parse_clearance(path)
    except (OSError, ValueError) as exc:
        return [f"compatibility_clearance_invalid: {exc}"]
    return []


def device_selectable(row: Any) -> tuple[bool, str | None]:
    """Section 4: unauthorized/offline/ambiguous rows are shown, not selectable."""

    if row.state == "unauthorized":
        return False, "unauthorized: approve the debugging prompt on the device, then Refresh"
    if row.state == "offline":
        return False, "offline: reconnect the device, then Refresh"
    if row.state != "device":
        return False, f"state {row.state!r} is not usable"
    if row.route == "unknown":
        return False, "transport could not be determined as USB or wireless"
    return True, None


def transport_mismatch_errors(row: Any, configured_transport: str | None) -> list[str]:
    """Section 4: the configured transport is enforced against the row,
    exactly as the CLI/deploy path already does."""

    if configured_transport is None:
        return []
    if row.route != configured_transport:
        return [
            f"transport_mismatch: configured transport is {configured_transport!r}, "
            f"selected device route is {row.route!r}"
        ]
    return []


def clearance_staleness(
    info: ClearanceInfo, *, config: Path, base_config: Path | None = None
) -> bool | None:
    """True when the clearance's recorded digest no longer matches the
    current resolved config. ``None`` when the clearance carries no
    provenance to compare (section 3.1: "external clearance ... unknown")."""

    if not info.generator or not info.source_config_sha256:
        return None
    current = compute_source_config_sha256(config, base_config=base_config)
    return current != info.source_config_sha256
