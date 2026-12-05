"""Orchestrates a read-only inventory of one configured OpenMW profile.

Outputs (all outside the repository, controlled by the caller):

* ``manifest.jsonl`` -- manifest v1.1 rows for every loose file, archive
  member and archive container that the profile can reach.
* ``summary.json`` -- machine-readable aggregates.
* ``report.md`` -- human-readable measured report with explicit limits.

The module never writes to the source profile and never transforms assets.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .bsa import BsaError, read_bsa
from .config import ConfigModel, load_profile
from .dds import DdsError, parse_dds
from .kinds import KINDS, classify_extension, ascii_only_lower, split_extension
from .lookup import normalize_lookup_key, target_fold_key
from .model import SCHEMA_VERSION, AssetRow, SourceLayer, stable_id, validate_row, write_jsonl
from .scan import (
    dedupe_dirs,
    resolve_archive,
    resolve_existing_dirs,
    scan_directory,
    ascii_ci_equal,
)

GIB = 1024**3
TARGET_MIN = 40 * GIB
TARGET_MAX = 50 * GIB
DEFAULT_RESERVE = 10 * GIB
CONTENT_EXTENSIONS = (".esm", ".esp", ".omwgame", ".omwaddon", ".omwscripts")


@dataclass
class Entry:
    layer: SourceLayer
    relative_path: str
    source_path: str
    size: int
    kind: str
    container_id: str | None
    member_path: str | None
    lookup: str
    target: str
    asset_id: str


@dataclass
class Blocker:
    code: str
    detail: str
    samples: list[str] = field(default_factory=list)


@dataclass
class InventoryResult:
    profile: ConfigModel
    rows: list[AssetRow]
    summary: dict
    blockers: list[Blocker]
    warnings: list[str]


def _hash_file(path: str, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_many(paths: list[str], workers: int = 8) -> dict[str, str]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(zip(paths, pool.map(_hash_file, paths)))


def _make_entry(
    layer: SourceLayer,
    relative_path: str,
    source_path: str,
    size: int,
    *,
    container_id: str | None = None,
    member_path: str | None = None,
) -> Entry:
    return Entry(
        layer=layer,
        relative_path=relative_path,
        source_path=source_path,
        size=size,
        kind=classify_extension(relative_path),
        container_id=container_id,
        member_path=member_path,
        lookup=normalize_lookup_key(relative_path),
        target=target_fold_key(relative_path),
        asset_id=stable_id("asset", layer.layer_id, relative_path),
    )


def _select_effective(entries: list[Entry]) -> tuple[dict[str, int], dict[str, list[int]]]:
    """Choose the winning entry per lookup key.

    Different layers: the later registered layer wins.  Within one layer:
    archive members are assigned in table order, so the later member wins
    deterministically; directory entries use first-wins insertion but the
    filesystem order makes the winner unstable, so those keys are reported as
    duplicates instead of being resolved silently.
    """
    best: dict[str, int] = {}
    duplicates: dict[str, list[int]] = collections.defaultdict(list)
    for index, entry in enumerate(entries):
        current = best.get(entry.lookup)
        if current is None:
            best[entry.lookup] = index
        elif entry.layer.index > entries[current].layer.index:
            best[entry.lookup] = index
        elif entry.layer.index == entries[current].layer.index:
            if entry.layer.kind == "archive":
                best[entry.lookup] = index
            else:
                duplicates[entry.lookup].append(index)
    return best, duplicates


def build_entries(
    profile: ConfigModel,
    *,
    cache_dir: Path | None = None,
) -> tuple[list[SourceLayer], list[Entry], list[Entry], list[Blocker], list[str], dict]:
    """Scan the profile and return (layers, entries, containers, blockers, warnings, facts)."""
    blockers: list[Blocker] = []
    warnings: list[str] = []

    data_dirs = []
    if profile.engine_vfs_dir:
        if os.path.isdir(profile.engine_vfs_dir):
            data_dirs.append(profile.engine_vfs_dir)
        else:
            warnings.append(f"engine resources/vfs directory does not exist: {profile.engine_vfs_dir}")
    data_dirs.extend(profile.data_dirs)
    if profile.data_local:
        data_dirs.append(profile.data_local)
    existing, missing = resolve_existing_dirs(data_dirs)
    if profile.data_local and not os.path.isdir(profile.data_local):
        warnings.append(f"data-local does not exist (engine filters it): {profile.data_local}")
    unique_dirs, duplicates = dedupe_dirs(existing)

    missing_required = [
        item
        for item in missing
        if not (profile.data_local and os.path.normpath(item) == os.path.normpath(profile.data_local))
    ]
    if missing_required:
        blockers.append(
            Blocker(
                "missing_data_dir",
                f"{len(missing_required)} configured data dirs do not exist",
                missing_required[:10],
            )
        )
    if duplicates:
        warnings.append(f"{len(duplicates)} duplicate data dirs ignored by the engine")

    archive_paths: list[tuple[str, str]] = []
    for name in profile.fallback_archives:
        resolved = resolve_archive(name, unique_dirs)
        if resolved is None:
            blockers.append(Blocker("missing_archive", f"fallback archive not found: {name}", [name]))
        else:
            archive_paths.append((name, resolved))

    layers: list[SourceLayer] = []
    entries: list[Entry] = []
    containers: list[Entry] = []
    facts = {
        "data_entries_configured": len(profile.data_dirs),
        "data_dirs_missing": missing,
        "data_dirs_duplicate": duplicates,
        "data_dirs_effective": len(unique_dirs),
        "data_local": profile.data_local,
        "engine_vfs_dir": profile.engine_vfs_dir,
        "archives_resolved": [],
        "encoding": profile.encoding,
    }

    # Archives are registered first, in config order.
    archive_objects = []
    for declared_name, path in archive_paths:
        layer = SourceLayer.create(len(layers), "archive", path)
        layers.append(layer)
        container_id = stable_id("container", layer.layer_id, os.path.basename(path))
        container = Entry(
            layer=layer,
            relative_path=os.path.basename(path),
            source_path=path,
            size=os.path.getsize(path),
            kind="archive",
            container_id=None,
            member_path=None,
            lookup="",
            target=target_fold_key(os.path.basename(path)),
            asset_id=container_id,
        )
        containers.append(container)
        facts["archives_resolved"].append(
            {"name": declared_name, "path": path, "bytes": container.size}
        )
        archive_objects.append((path, layer, container_id))

    archive_stats: list[dict] = []
    for path, layer, container_id in archive_objects:
        try:
            archive = read_bsa(path, encoding=_bsa_encoding(profile.encoding))
        except (BsaError, OSError) as exc:
            blockers.append(Blocker("unreadable_archive", str(exc), [path]))
            continue
        if not archive.supported:
            blockers.append(
                Blocker(
                    "unsupported_archive",
                    f"{path}: {archive.unsupported_reason}",
                    [path],
                )
            )
            archive_stats.append(
                {
                    "path": path,
                    "supported": False,
                    "reason": archive.unsupported_reason,
                    "physical_bytes": os.path.getsize(path),
                }
            )
            continue
        archive_stats.append(
            {
                "path": path,
                "supported": True,
                "version": hex(archive.version),
                "file_count": archive.file_count,
                "physical_bytes": os.path.getsize(path),
                "member_logical_bytes": archive.member_logical_bytes(),
            }
        )
        for member in archive.members:
            entry = _make_entry(
                layer,
                member.name,
                path,
                member.size,
                container_id=container_id,
                member_path=member.name,
            )
            entries.append(entry)

    # Data directories are registered after all archives, in config order.
    scan_stats: list[dict] = []
    for directory in unique_dirs:
        layer = SourceLayer.create(len(layers), "directory", directory)
        layers.append(layer)
        started = time.perf_counter()
        scan = scan_directory(directory)
        elapsed = time.perf_counter() - started
        total = sum(size for _, size, _ in scan.files)
        scan_stats.append(
            {
                "path": directory,
                "files": len(scan.files),
                "bytes": total,
                "seconds": round(elapsed, 2),
                "issues": len(scan.issues),
            }
        )
        for issue in scan.issues:
            if issue.kind in ("unreadable", "symlink_cycle"):
                blockers.append(Blocker(issue.kind, issue.detail, [issue.path]))
        for relative, size, absolute in scan.files:
            entries.append(_make_entry(layer, relative, absolute, size))

    # Within-layer duplicate detection is deterministic per layer.
    layer_kind_by_index = {layer.index: layer.kind for layer in layers}
    key_layers: dict[tuple[int, str], int] = {}
    within_layer: dict[str, list[Entry]] = collections.defaultdict(list)
    archive_duplicates = 0
    for entry in entries:
        marker = (entry.layer.index, entry.lookup)
        if marker in key_layers:
            if layer_kind_by_index[entry.layer.index] == "archive":
                archive_duplicates += 1
            else:
                within_layer[entry.lookup].append(entry)
        else:
            key_layers[marker] = 1
    for key, dupes in within_layer.items():
        sample = [entry.source_path for entry in dupes[:5]]
        blockers.append(
            Blocker(
                "case_collision_within_layer",
                f"{len(dupes)} duplicate lookup keys inside one layer/world key {key!r}; "
                "the engine keeps the first in filesystem order",
                sample,
            )
        )

    return layers, entries, containers, blockers, warnings, {
        "facts": facts,
        "archive_stats": archive_stats,
        "scan_stats": scan_stats,
        "within_layer_duplicates": {key: len(value) for key, value in within_layer.items()},
        "archive_duplicate_members": archive_duplicates,
    }


def _bsa_encoding(declared: str) -> str:
    normalized = (declared or "").strip().lower()
    if normalized in ("win1252", "cp1252", "windows-1252"):
        return "cp1252"
    if normalized in ("win1250", "cp1250", "windows-1250"):
        return "cp1250"
    if normalized in ("win1251", "cp1251", "windows-1251"):
        return "cp1251"
    if normalized in ("", "utf-8", "utf8"):
        return "utf-8"
    return "cp1252"


def resolve_content(
    profile: ConfigModel,
    data_dirs: list[str],
    entries: list[Entry],
) -> dict:
    """Model ``Files::MultiDirCollection`` and content-file discovery.

    ``MultiDirCollection`` scans each data directory non-recursively, keeps the
    last file for an exact filename, and when a later file differs only in case
    from a stored key it erases the stored key and inserts the new spelling.
    Lookup is exact bytes, so a content entry must match the stored spelling.
    """
    by_extension: dict[str, dict[str, str]] = collections.defaultdict(dict)

    for directory in data_dirs:
        try:
            with os.scandir(directory) as iterator:
                top_level = [entry for entry in iterator if entry.is_file(follow_symlinks=True)]
        except OSError:
            continue
        for file_entry in top_level:
            name = file_entry.name
            extension = split_extension(name)
            if extension not in CONTENT_EXTENSIONS:
                continue
            table = by_extension[extension]
            if name in table:
                table[name] = file_entry.path
                continue
            for existing in [key for key in table if ascii_ci_equal(key, name)]:
                del table[existing]
            table[name] = file_entry.path

    found: list[dict] = []
    missing: list[str] = []
    for position, content in enumerate(profile.content):
        extension = split_extension(content)
        table = by_extension.get(extension, {})
        path = table.get(content)
        if path is None:
            missing.append(content)
            continue
        found.append(
            {
                "position": position,
                "name": content,
                "path": path,
                "bytes": os.path.getsize(path),
            }
        )

    groundcover_found: list[dict] = []
    groundcover_missing: list[str] = []
    for content in profile.groundcover:
        extension = split_extension(content)
        table = by_extension.get(extension, {})
        path = table.get(content)
        if path is None:
            groundcover_missing.append(content)
            continue
        groundcover_found.append(
            {"name": content, "path": path, "bytes": os.path.getsize(path)}
        )

    # MultiDirCollection can hide a content file whose spelling differs only by
    # case when a later directory supplies a case variant.
    case_variants = {
        extension: sorted(
            {name for name in table}
        )
        for extension, table in by_extension.items()
        if len({ascii_only_lower(name) for name in table}) != len(table)
    }

    return {
        "content_total": len(profile.content),
        "content_found": found,
        "content_missing": missing,
        "groundcover_total": len(profile.groundcover),
        "groundcover_found": groundcover_found,
        "groundcover_missing": groundcover_missing,
        "case_variant_names": case_variants,
    }


def build_rows(
    entries: list[Entry],
    containers: list[Entry],
    best: dict[str, int],
    duplicates: dict[str, list[int]],
) -> list[AssetRow]:
    rows: list[AssetRow] = []
    winner_asset: dict[str, str] = {
        key: entries[index].asset_id for key, index in best.items()
    }

    for container in containers:
        rows.append(
            AssetRow(
                asset_id=container.asset_id,
                source_layer_id=container.layer.layer_id,
                layer_index=container.layer.index,
                source_path=container.source_path,
                relative_path=container.relative_path,
                container_id=None,
                member_path=None,
                lookup_key=container.lookup,
                target_fold_key=container.target,
                kind="archive",
                bytes=container.size,
                effective=None,
                shadowed_by=None,
                decision="keep",
                reason="archive container; whole-archive policy, member bytes are logical",
            )
        )

    winners = set(best.values())
    for index, entry in enumerate(entries):
        is_winner = index in winners
        unstable = entry.lookup in duplicates
        if unstable:
            reason = (
                "within-layer case collision: the engine keeps the first file in "
                "filesystem order, which is not stable"
            )
            decision = "unresolved"
            effective = None
            shadowed_by = None
        elif is_winner:
            reason = "effective winner for lookup key"
            decision = "keep"
            effective = True
            shadowed_by = None
        else:
            reason = "shadowed by a higher-priority layer; retain until equivalence proof"
            decision = "keep"
            effective = False
            shadowed_by = winner_asset.get(entry.lookup)
        rows.append(
            AssetRow(
                asset_id=entry.asset_id,
                source_layer_id=entry.layer.layer_id,
                layer_index=entry.layer.index,
                source_path=entry.source_path,
                relative_path=entry.relative_path,
                container_id=entry.container_id,
                member_path=entry.member_path,
                lookup_key=entry.lookup,
                target_fold_key=entry.target,
                kind=entry.kind,
                bytes=entry.size,
                effective=effective,
                shadowed_by=shadowed_by,
                decision=decision,
                reason=reason,
            )
        )
    return rows


def _kind_table(entries: Iterable[Entry], indices: set[int] | None = None) -> dict:
    counts = collections.Counter()
    sizes = collections.Counter()
    for index, entry in enumerate(entries):
        if indices is not None and index not in indices:
            continue
        counts[entry.kind] += 1
        sizes[entry.kind] += entry.size
    return {
        kind: {"files": counts.get(kind, 0), "bytes": sizes.get(kind, 0)}
        for kind in KINDS
        if counts.get(kind, 0)
    }


def _kind_table_unique(entries: list[Entry], indices: set[int]) -> dict:
    """Aggregate loose files by kind, counting each physical path once."""
    seen: dict[str, Entry] = {}
    for index in indices:
        entry = entries[index]
        key = os.path.normcase(os.path.abspath(entry.source_path))
        seen.setdefault(key, entry)
    counts = collections.Counter()
    sizes = collections.Counter()
    for entry in seen.values():
        counts[entry.kind] += 1
        sizes[entry.kind] += entry.size
    return {
        kind: {"files": counts.get(kind, 0), "bytes": sizes.get(kind, 0)}
        for kind in KINDS
        if counts.get(kind, 0)
    }


def _archive_texture_table(entries: list[Entry], member_indices: set[int]) -> dict:
    counts = collections.Counter()
    sizes = collections.Counter()
    for index in member_indices:
        entry = entries[index]
        if entry.kind != "texture":
            continue
        extension = split_extension(entry.relative_path)
        counts[extension] += 1
        sizes[extension] += entry.size
    return {
        extension: {"files": counts[extension], "bytes": sizes[extension]}
        for extension in sorted(counts, key=lambda item: -sizes[item])
    }


def texture_histogram(
    dds_paths: list[tuple[str, int]],
    *,
    workers: int = 16,
) -> dict:
    """Parse DDS headers in parallel and aggregate dimensions and formats."""

    def safe_parse(item: tuple[str, int]):
        path, size = item
        try:
            info = parse_dds(Path(path))
            return info, size, None
        except (DdsError, OSError) as exc:
            return None, size, str(exc)

    formats = collections.Counter()
    format_bytes = collections.Counter()
    dimensions = collections.Counter()
    dimension_bytes = collections.Counter()
    mipmaps = collections.Counter()
    errors: list[str] = []
    cubemaps = 0
    volumes = 0
    largest: list[tuple[int, str, int, int]] = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for info, size, error in pool.map(safe_parse, dds_paths):
            if info is None:
                if error:
                    errors.append(error)
                continue
            formats[info.format_label] += 1
            format_bytes[info.format_label] += size
            bucket = _dimension_bucket(info.width, info.height)
            dimensions[bucket] += 1
            dimension_bytes[bucket] += size
            mipmaps[info.mipmaps] += 1
            cubemaps += int(info.cubemap)
            volumes += int(info.volume)
            largest.append((size, info.format_label, info.width, info.height))

    top = sorted(largest, reverse=True)[:20]
    return {
        "count": sum(formats.values()),
        "bytes": sum(format_bytes.values()),
        "formats": dict(formats.most_common()),
        "format_bytes": dict(format_bytes.most_common()),
        "dimension_buckets": dict(dimensions.most_common()),
        "dimension_bytes": dict(dimension_bytes.most_common()),
        "mipmap_counts": {str(key): value for key, value in mipmaps.most_common(15)},
        "cubemaps": cubemaps,
        "volumes": volumes,
        "errors": errors[:50],
        "error_count": len(errors),
        "largest": [
            {"bytes": size, "format": fmt, "width": width, "height": height}
            for size, fmt, width, height in top
        ],
    }


def _dimension_bucket(width: int, height: int) -> str:
    longest = max(width, height)
    if longest <= 128:
        return "<=128"
    if longest <= 256:
        return "<=256"
    if longest <= 512:
        return "<=512"
    if longest <= 1024:
        return "<=1024"
    if longest <= 2048:
        return "<=2048"
    if longest <= 4096:
        return "<=4096"
    return ">4096"


def _runtime_evidence(config_dir: Path) -> dict | None:
    """Count engine log lines that independently corroborate the model."""
    log_path = config_dir / "openmw.log"
    if not log_path.is_file():
        return None
    counters = {
        "add_archive": 0,
        "add_data_dir": 0,
        "duplicate_file_warnings": 0,
        "content_loaded": 0,
        "failed_loading": 0,
        "no_such_dir": 0,
    }
    version = ""
    revision = ""
    try:
        with log_path.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if "Adding BSA archive" in line:
                    counters["add_archive"] += 1
                elif "Adding data directory" in line:
                    counters["add_data_dir"] += 1
                elif "Found duplicate file" in line:
                    counters["duplicate_file_warnings"] += 1
                elif "Loading content file" in line:
                    counters["content_loaded"] += 1
                elif "Failed loading" in line:
                    counters["failed_loading"] += 1
                elif "No such dir" in line:
                    counters["no_such_dir"] += 1
                elif "OpenMW version" in line and not version:
                    version = line.strip()
                elif "Revision:" in line and not revision:
                    revision = line.strip()
    except OSError:
        return None
    return {
        "log_path": str(log_path),
        "version_line": version,
        "revision_line": revision,
        **counters,
    }


def _tree_evidence(tree_root: Path | None, active_paths: set[str]) -> dict | None:
    """Measure the whole mod tree once and count files no data dir reaches."""
    if tree_root is None:
        return None
    scan = scan_directory(str(tree_root))
    unique: dict[str, int] = {}
    for _relative, size, absolute in scan.files:
        unique[os.path.normcase(os.path.abspath(absolute))] = size
    unreferenced = {
        path: size for path, size in unique.items() if path not in active_paths
    }
    return {
        "root": str(tree_root),
        "files": len(unique),
        "bytes": sum(unique.values()),
        "unreferenced_files": len(unreferenced),
        "unreferenced_bytes": sum(unreferenced.values()),
        "symlinks": sum(1 for issue in scan.issues if issue.kind == "symlink"),
        "unreadable": sum(1 for issue in scan.issues if issue.kind == "unreadable"),
    }


def analyze(
    config_dir: Path,
    *,
    results_dir: Path,
    base_config: Path | None = None,
    tree_root: Path | None = None,
    hash_content: bool = True,
) -> InventoryResult:
    profile = load_profile(config_dir, base_config=base_config)
    blockers: list[Blocker] = []
    warnings: list[str] = []

    layers, entries, containers, scan_blockers, scan_warnings, scan_facts = build_entries(profile)
    blockers.extend(scan_blockers)
    warnings.extend(scan_warnings)

    best, duplicates = _select_effective(entries)
    rows = build_rows(entries, containers, best, duplicates)

    effective_indices = set(best.values())
    loose_indices = {i for i, e in enumerate(entries) if e.container_id is None}
    member_indices = {i for i, e in enumerate(entries) if e.container_id is not None}
    # A BSA inside a data directory is indexed twice: as a loose file (a VFS
    # resource) and as a registered archive.  Its bytes are physical storage,
    # not payload, so they are excluded from the effective payload total.
    registered_container_paths = {container.source_path for container in containers}
    container_indices = {
        i
        for i in loose_indices
        if entries[i].kind == "archive" and entries[i].source_path in registered_container_paths
    }

    all_loose_bytes = sum(entries[i].size for i in loose_indices)
    # Nested configured directories index the same physical file under more
    # than one layer.  Physical storage is counted once per distinct path.
    unique_physical: dict[str, int] = {}
    for i in loose_indices:
        key = os.path.normcase(os.path.abspath(entries[i].source_path))
        unique_physical[key] = entries[i].size
    physical_unique_bytes = sum(unique_physical.values())
    layer_duplicate_bytes = all_loose_bytes - physical_unique_bytes
    effective_loose_bytes = sum(
        entries[i].size for i in (loose_indices - container_indices) & effective_indices
    )
    effective_member_bytes = sum(entries[i].size for i in member_indices & effective_indices)
    shadowed_loose_bytes = sum(entries[i].size for i in loose_indices - effective_indices)
    shadowed_member_bytes = sum(entries[i].size for i in member_indices - effective_indices)
    winner_physical_paths = {
        os.path.normcase(os.path.abspath(entries[i].source_path))
        for i in effective_indices
        if entries[i].container_id is None
    }
    shadowed_physical_bytes = sum(
        size for key, size in unique_physical.items() if key not in winner_physical_paths
    )

    # Physical bytes outside the scanned tree (vanilla archives) are added once.
    tree_roots = [layer.path for layer in layers if layer.kind == "directory"]
    outside_container_bytes = 0
    for container in containers:
        if not any(_safe_commonpath(container.source_path, root) for root in tree_roots):
            outside_container_bytes += container.size
    source_total = physical_unique_bytes + outside_container_bytes
    effective_payload = effective_loose_bytes + effective_member_bytes

    # Collision accounting.
    provider_keys = {key: len(value) for key, value in _providers(entries).items()}
    engine_collision_keys = [key for key, count in provider_keys.items() if count > 1]
    engine_collision_bytes = 0
    case_variants = 0
    case_variant_bytes = 0
    by_key: dict[str, list[Entry]] = collections.defaultdict(list)
    for entry in entries:
        by_key[entry.lookup].append(entry)
    for key in engine_collision_keys:
        group = by_key[key]
        winner_bytes = entries[best[key]].size
        loser_bytes = sum(entry.size for entry in group) - winner_bytes
        engine_collision_bytes += loser_bytes
        raw = {entry.relative_path for entry in group}
        if len(raw) > 1:
            case_variants += 1
            case_variant_bytes += loser_bytes

    # Shared target-path policy: report unsafe source-relative names early.
    # Inventory does not write target files, so it warns instead of blocking.
    from ..paths import check

    unsafe_paths: list[tuple[str, str | None]] = []
    for entry in entries:
        verdict = check(entry.relative_path)
        if not verdict.ok:
            unsafe_paths.append((entry.relative_path, verdict.code))
    if unsafe_paths:
        warnings.append(
            f"{len(unsafe_paths)} source-relative paths fail the shared target "
            "path policy; staging will report them"
        )

    # Exact-path collisions are counted independently: the same relative path
    # supplied by more than one layer would overwrite when flattened.
    target_counts = collections.Counter(entry.target for entry in entries)
    flatten_dupes = sum(count - 1 for count in target_counts.values() if count > 1)

    content = resolve_content(profile, [layer.path for layer in layers if layer.kind == "directory"], entries)
    duplicate_content = [
        name for name, count in collections.Counter(profile.content).items() if count > 1
    ]
    if duplicate_content:
        blockers.append(
            Blocker(
                "content_duplicate",
                "the engine aborts when a content file is listed more than once",
                duplicate_content[:20],
            )
        )
    if content["content_missing"]:
        blockers.append(
            Blocker(
                "content_missing",
                f"{len(content['content_missing'])} content files do not resolve",
                content["content_missing"][:20],
            )
        )
    if content["groundcover_missing"]:
        blockers.append(
            Blocker(
                "groundcover_missing",
                f"{len(content['groundcover_missing'])} groundcover files do not resolve",
                content["groundcover_missing"][:20],
            )
        )
    if content["case_variant_names"]:
        blockers.append(
            Blocker(
                "content_case_variant",
                "case-variant content names in data dirs may hide a plugin",
                [f"{ext}: {names[:5]}" for ext, names in list(content["case_variant_names"].items())[:5]],
            )
        )

    plugin_hashes: dict[str, str] = {}
    if hash_content and content["content_found"]:
        paths = [item["path"] for item in content["content_found"]]
        plugin_hashes = _hash_many(paths, workers=8)
        for item in content["content_found"]:
            item["sha256"] = plugin_hashes.get(item["path"])

    container_hashes: dict[str, str] = {}
    if hash_content and containers:
        container_hashes = _hash_many([container.source_path for container in containers], workers=3)
    hashes_by_source = dict(plugin_hashes)
    hashes_by_source.update(container_hashes)
    if hashes_by_source:
        for row in rows:
            if row.container_id is None and row.source_path in hashes_by_source:
                row.sha256 = hashes_by_source[row.source_path]
        for archive in scan_facts["archive_stats"]:
            if archive.get("path") in container_hashes:
                archive["sha256"] = container_hashes[archive["path"]]

    dds_paths = [
        (entries[i].source_path, entries[i].size)
        for i in loose_indices
        if entries[i].kind == "texture" and split_extension(entries[i].relative_path) == ".dds"
    ]
    textures = texture_histogram(dds_paths) if dds_paths else {
        "count": 0,
        "bytes": 0,
        "formats": {},
        "format_bytes": {},
        "dimension_buckets": {},
        "dimension_bytes": {},
        "mipmap_counts": {},
        "cubemaps": 0,
        "volumes": 0,
        "errors": [],
        "error_count": 0,
        "largest": [],
    }

    tree_evidence = _tree_evidence(tree_root, set(unique_physical))

    summary = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "profile": profile.as_dict(),
        "facts": scan_facts["facts"],
        "layers": [
            {"index": layer.index, "kind": layer.kind, "path": layer.path, "layer_id": layer.layer_id}
            for layer in layers
        ],
        "archives": scan_facts["archive_stats"],
        "scan": {
            "directories": len([layer for layer in layers if layer.kind == "directory"]),
            "loose_files": len(loose_indices),
            "loose_bytes": all_loose_bytes,
            "physical_unique_files": len(unique_physical),
            "physical_unique_bytes": physical_unique_bytes,
            "nested_layer_duplicate_bytes": layer_duplicate_bytes,
            "archive_members": len(member_indices),
            "archive_member_logical_bytes": sum(entries[i].size for i in member_indices),
            "per_layer": scan_facts["scan_stats"],
        },
        "tree": tree_evidence,
        "effective": {
            "lookup_keys": len(best),
            "effective_loose_files": len((loose_indices - container_indices) & effective_indices),
            "effective_loose_bytes": effective_loose_bytes,
            "container_loose_bytes": sum(entries[i].size for i in container_indices),
            "effective_member_count": len(member_indices & effective_indices),
            "effective_member_logical_bytes": effective_member_bytes,
            "effective_payload_bytes": effective_payload,
        },
        "kinds": {
            "physical_loose": _kind_table_unique(entries, loose_indices),
            "physical_loose_by_layer": _kind_table(entries, loose_indices),
            "effective_loose": _kind_table(entries, (loose_indices - container_indices) & effective_indices),
            "archive_members": _kind_table(entries, member_indices),
            "effective_members": _kind_table(entries, member_indices & effective_indices),
        },
        "archive_textures": _archive_texture_table(entries, member_indices),
        "collisions": {
            "engine_keys": len(engine_collision_keys),
            "engine_shadowed_bytes": engine_collision_bytes - case_variant_bytes,
            "case_variant_keys": case_variants,
            "case_variant_shadowed_bytes": case_variant_bytes,
            "flatten_exact_collisions": flatten_dupes,
            "within_layer_duplicates": scan_facts["within_layer_duplicates"],
            "archive_duplicate_members": scan_facts["archive_duplicate_members"],
            "samples": [
                {
                    "key": key,
                    "providers": [
                        {
                            "layer": entry.layer.index,
                            "path": entry.relative_path,
                            "bytes": entry.size,
                        }
                        for entry in by_key[key][:5]
                    ],
                }
                for key in engine_collision_keys[:20]
            ],
        },
        "content": content,
        "textures": textures,
        "budget": {
            "source_total_bytes": source_total,
            "source_loose_bytes": all_loose_bytes,
            "physical_unique_bytes": physical_unique_bytes,
            "nested_layer_duplicate_bytes": layer_duplicate_bytes,
            "outside_container_bytes": outside_container_bytes,
            "effective_payload_bytes": effective_payload,
            "shadowed_loose_bytes_upper_bound": shadowed_loose_bytes,
            "shadowed_physical_bytes": shadowed_physical_bytes,
            "shadowed_member_bytes_upper_bound": shadowed_member_bytes,
            "target_reserved_reduction_bytes": max(source_total - TARGET_MAX, 0),
            "target_max_bytes": TARGET_MAX,
            "target_min_bytes": TARGET_MIN,
            "free_space_bytes": _free_space(results_dir),
            "reserve_bytes": DEFAULT_RESERVE,
        },
        "blockers": [{"code": b.code, "detail": b.detail, "samples": b.samples} for b in blockers],
        "warnings": warnings,
        "runtime_corroboration": _runtime_evidence(config_dir),
    }

    return InventoryResult(
        profile=profile,
        rows=rows,
        summary=summary,
        blockers=blockers,
        warnings=warnings,
    )


def _providers(entries: list[Entry]) -> dict[str, list[int]]:
    result: dict[str, list[int]] = collections.defaultdict(list)
    for index, entry in enumerate(entries):
        result[entry.lookup].append(index)
    return result


def _safe_commonpath(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def _free_space(path: Path) -> int:
    import shutil

    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


def write_outputs(result: InventoryResult, results_dir: Path) -> dict:
    results_dir.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    for row in result.rows:
        violations = validate_row(row.to_json())
        if violations:
            errors.append(f"{row.asset_id}: {violations}")
            if len(errors) >= 5:
                break
    if errors:
        raise RuntimeError("manifest contract violations: " + "; ".join(errors))
    manifest_path = results_dir / "manifest.jsonl"
    count = write_jsonl(manifest_path, result.rows)
    summary_path = results_dir / "summary.json"
    summary_path.write_text(
        json.dumps(result.summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    from .report import render_report

    report_text = render_report(result, manifest_path=manifest_path)
    report_path = results_dir / "report.md"
    report_path.write_text(report_text, encoding="utf-8")
    return {
        "manifest": str(manifest_path),
        "manifest_rows": count,
        "summary": str(summary_path),
        "report": str(report_path),
    }
