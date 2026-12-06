"""Static compatibility clearance generation (``tom audit``, G0.5-static).

Produces a clearance artifact that states its derivation basis, so nothing in
it is read as runtime verification. The verdicts are a static scan: presence
of a loose file plus the Lua API revision comparison already used by
:mod:`total_overhaul_mobile.compatibility.audit`. No device is contacted and
no asset is modified.

Import direction is one way: :mod:`total_overhaul_mobile.pipeline.preflight`
imports :func:`resolve_source_model` from here; this module imports
``pipeline.config`` and ``pipeline.stages`` only for typing and the code
digest, never ``pipeline.preflight``.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from total_overhaul_mobile import __version__
from total_overhaul_mobile.inventory.config import ConfigError, ConfigModel, load_profile
from total_overhaul_mobile.pipeline.config import ResolvedConfig
from total_overhaul_mobile.pipeline.stages import code_digest
from total_overhaul_mobile.pipeline.util import atomic_write_text, find_git_root, sha256_file, sha256_text

from .audit import (
    ConfigScan,
    DdsScan,
    LuaScan,
    MediaScan,
    assess,
    check_content_paths,
    scan_dds,
    scan_lua,
    scan_media,
)
from .model import Status
from .profiles import ANDIWELI_051_020, PC_052, EngineProfile

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]

_PROFILES: dict[str, EngineProfile] = {
    ANDIWELI_051_020.key: ANDIWELI_051_020,
    PC_052.key: PC_052,
}

_STAGES = ("config", "lua", "dds", "media", "plugins")

BASIS = "static: present + Lua API revision; not runtime verified"
GENERATOR = "tom audit"
SOURCE_LABEL = "tom audit (static scan of the resolved profile)"
GATE = "G0.5-static"


class ClearanceError(RuntimeError):
    """Raised when a static compatibility clearance cannot be produced."""

    def __init__(self, code: str, detail: str, samples: Iterable[str] = ()) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.samples = list(samples)


@dataclass(frozen=True)
class ClearanceResult:
    path: Path
    item_count: int
    verified_count: int
    blocked_count: int
    unknown_count: int
    warning_count: int
    sha256: str


def resolve_source_model(config: ResolvedConfig) -> ConfigModel:
    """Resolve the effective profile the way ``pipeline.build`` does.

    ``config_dir`` is ``source.config`` when it is a directory, otherwise its
    parent when the file is named ``openmw.cfg``; ``source.base_config`` is
    passed through as ``base_config``. This mirrors
    ``pipeline.build._source_parameters`` so content, groundcover, data dirs
    and archives match the build. Always uses
    :func:`total_overhaul_mobile.inventory.config.load_profile`, never
    ``compatibility.audit.read_openmw_cfg``.
    """
    source = Path(str(config.require("source.config"))).expanduser()
    if source.is_dir():
        config_dir = source
    else:
        if source.name.lower() != "openmw.cfg":
            raise ClearanceError(
                "audit_source_invalid",
                "source.config must be an openmw.cfg file or its directory, "
                f"found {source.name!r}",
            )
        config_dir = source.parent
    if not (config_dir / "openmw.cfg").is_file():
        raise ClearanceError(
            "audit_source_missing", f"openmw.cfg is missing: {config_dir / 'openmw.cfg'}"
        )
    base_config = config.path("source.base_config")
    if base_config is not None and not base_config.is_file():
        raise ClearanceError(
            "audit_source_missing", f"base config is missing: {base_config}"
        )
    try:
        return load_profile(config_dir, base_config=base_config)
    except FileNotFoundError as exc:
        raise ClearanceError("audit_source_missing", str(exc)) from exc
    except ConfigError as exc:
        # An unparseable profile (bad line, bad UTF-8) is an invalid source,
        # not a programming error: keep it inside the clearance contract.
        raise ClearanceError("audit_source_invalid", str(exc)) from exc


def source_config_sha256(config_dir: Path, base_config: Path | None) -> str:
    """Hash the ordered config chain, base first, by file digest only.

    Computed from the file digests alone so moving the profile to a different
    path does not invalidate it. This is the one authoritative computation:
    ``pipeline.preflight`` and the GUI's staleness check both call it
    directly instead of recomputing the chain themselves, so a clearance's
    recorded digest and the current config digest can never silently
    diverge.
    """
    digest = hashlib.sha256()
    if base_config is not None:
        digest.update(sha256_file(base_config).encode("ascii"))
        digest.update(b"\n")
    digest.update(sha256_file(config_dir / "openmw.cfg").encode("ascii"))
    digest.update(b"\n")
    return digest.hexdigest()


def _merge_lua(target: LuaScan, other: LuaScan) -> None:
    target.files += other.files
    target.declared_minimum = max(target.declared_minimum, other.declared_minimum)
    target.hard_error_threshold = max(target.hard_error_threshold, other.hard_error_threshold)
    for revision, files in other.feature_gates.items():
        target.feature_gates.setdefault(revision, []).extend(files)
    target.read_errors += other.read_errors


def _merge_dds(target: DdsScan, other: DdsScan) -> None:
    target.files += other.files
    for name, count in other.formats.items():
        target.formats[name] = target.formats.get(name, 0) + count
    target.decoded_bytes += other.decoded_bytes
    target.max_dimension = max(target.max_dimension, other.max_dimension)
    for name, count in other.unsupported_formats.items():
        target.unsupported_formats[name] = target.unsupported_formats.get(name, 0) + count
    target.read_errors += other.read_errors


def _merge_media(target: MediaScan, other: MediaScan) -> None:
    for extension, count in other.counts.items():
        target.counts[extension] = target.counts.get(extension, 0) + count


def generate_clearance(
    config: ResolvedConfig,
    out_path: str | Path,
    *,
    progress: Callable[[dict], None] | None = None,
    cancel: threading.Event | None = None,
) -> ClearanceResult:
    """Produce a static compatibility clearance and write it atomically.

    Leaves a valid file or raises without touching an existing one: the
    output is only written once, at the end, through an atomic replace.
    """
    out_path = Path(out_path)

    def emit(event: str, stage: str, index: int) -> None:
        if progress is not None:
            progress(
                {
                    "event": event,
                    "stage": stage,
                    "index": index,
                    "stage_count": len(_STAGES),
                    "resumed": False,
                }
            )

    def check_cancel() -> None:
        if cancel is not None and cancel.is_set():
            raise ClearanceError("audit_cancelled", "audit cancelled")

    repo_root = find_git_root(out_path.parent)
    if repo_root is not None:
        raise ClearanceError(
            "audit_output_inside_repository",
            f"refusing to write a clearance artifact inside a Git repository: {out_path}",
        )

    # Stage: config.
    emit("stage_started", "config", 0)
    engine_key = str(config.get("build.engine"))
    profile = _PROFILES.get(engine_key)
    if profile is None:
        raise ClearanceError("audit_engine_unknown", f"unknown engine profile: {engine_key!r}")
    model = resolve_source_model(config)
    source = Path(str(config.require("source.config"))).expanduser()
    config_dir = source if source.is_dir() else source.parent
    base_config = config.path("source.base_config")
    source_hash = source_config_sha256(config_dir, base_config)

    data_roots = list(model.data_dirs)
    if model.data_local:
        data_roots.append(model.data_local)
    scan_roots = [root for root in data_roots if Path(root).is_dir()]
    missing_roots = [root for root in data_roots if root not in scan_roots]

    config_scan = ConfigScan(
        data_dirs=list(model.data_dirs),
        content=list(model.content),
        groundcover=list(model.groundcover),
        fallback_archives=list(model.fallback_archives),
    )
    try:
        check_content_paths(config_scan, search_roots=scan_roots, cancel=cancel)
    except OSError as exc:
        raise ClearanceError("audit_scan_failed", str(exc)) from exc
    emit("stage_finished", "config", 0)
    check_cancel()

    # Stage: lua.
    emit("stage_started", "lua", 1)
    lua_agg = LuaScan()
    try:
        for root in scan_roots:
            check_cancel()
            _merge_lua(lua_agg, scan_lua(root, cancel=cancel))
    except OSError as exc:
        raise ClearanceError("audit_scan_failed", str(exc)) from exc
    emit("stage_finished", "lua", 1)
    check_cancel()

    # Stage: dds.
    emit("stage_started", "dds", 2)
    dds_agg = DdsScan()
    try:
        for root in scan_roots:
            check_cancel()
            _merge_dds(dds_agg, scan_dds(root, profile.texture_formats, cancel=cancel))
    except OSError as exc:
        raise ClearanceError("audit_scan_failed", str(exc)) from exc
    emit("stage_finished", "dds", 2)
    check_cancel()

    # Stage: media.
    emit("stage_started", "media", 3)
    media_agg = MediaScan()
    try:
        for root in scan_roots:
            check_cancel()
            _merge_media(media_agg, scan_media(root, cancel=cancel))
    except OSError as exc:
        raise ClearanceError("audit_scan_failed", str(exc)) from exc
    emit("stage_finished", "media", 3)
    check_cancel()

    # Stage: plugins (verdict assembly and write).
    emit("stage_started", "plugins", 4)

    items_order: list[str] = []
    seen: set[str] = set()
    for name in (*model.content, *model.groundcover):
        if name not in seen:
            seen.add(name)
            items_order.append(name)
    if not items_order:
        raise ClearanceError(
            "audit_items_empty", "resolved profile has no content or groundcover entries"
        )

    missing_normalized = {
        name.replace("\\", "/").lower()
        for name in (*config_scan.missing_content, *config_scan.missing_groundcover)
    }
    lua_blocked = lua_agg.required_revision > profile.lua_api_revision
    items: dict[str, str] = {}
    for name in items_order:
        missing = name.replace("\\", "/").lower() in missing_normalized
        items[name] = "blocked" if (missing or lua_blocked) else "verified"

    # The source engine is a fixed assumption, never a detection: this scan
    # has no PC save-format probe. Derive without a detected source profile so
    # ``assess`` never turns that assumption into a save_format blocker, and
    # record the assumed comparison below as a typed, out-of-scope limitation.
    # A real detected save format still goes through ``assess`` unchanged.
    result = assess(profile, lua_agg, dds_agg, media_agg, config_scan, source_profile=None)

    unknowns: list[str] = []
    for capability in result.capabilities:
        if capability.status != Status.VERIFIED:
            unknowns.append(f"{capability.key}: {capability.status.value} - {capability.summary}")
    for finding in result.blockers:
        unknowns.append(finding.message)
    if model.fallback_archives:
        unknowns.append(
            f"archive_members_not_scanned: {len(model.fallback_archives)} configured archive(s)"
        )
    unknowns.append("source_profile_assumed: openmw-0.52.0")
    if PC_052.save_format > profile.save_format:
        # Saves are never transferred by this beta (docs/release-beta.md
        # section 12, D7), so the assumed PC source format cannot make this
        # mod-only profile incompatible. State the comparison as an
        # informational, out-of-scope limitation rather than a finding.
        unknowns.append(
            "save_format_assumed: source "
            f"{PC_052.save_format} (fixed PC profile assumption, not detected); "
            f"target {profile.save_format}; save transfer is out of scope for "
            "this beta mod-only deployment, so this is not a detected "
            "incompatibility"
        )

    warnings: list[str] = []
    for root in missing_roots:
        warnings.append(f"data_dir_missing: {root}")
    gates = lua_agg.gates_above(profile.lua_api_revision)
    if gates:
        total_files = sum(len(files) for files in gates.values())
        warnings.append(f"lua_feature_gates: {total_files} script(s)")

    verified_count = sum(1 for status in items.values() if status == "verified")
    blocked_count = len(items) - verified_count

    payload = {
        "gate": GATE,
        "source": SOURCE_LABEL,
        "items": items,
        "unknowns": unknowns,
        "generator": GENERATOR,
        "tool_version": __version__,
        "code_digest": code_digest(_PACKAGE_ROOT),
        "engine_profile": engine_key,
        "source_config_sha256": source_hash,
        "basis": BASIS,
        "warnings": warnings,
    }

    check_cancel()

    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    try:
        atomic_write_text(out_path, text)
    except OSError as exc:
        raise ClearanceError("audit_output_unwritable", str(exc)) from exc

    emit("stage_finished", "plugins", 4)

    return ClearanceResult(
        path=out_path,
        item_count=len(items),
        verified_count=verified_count,
        blocked_count=blocked_count,
        unknown_count=len(unknowns),
        warning_count=len(warnings),
        sha256=sha256_text(text),
    )
