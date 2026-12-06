"""Resumable full-tier staging for every loose texture row.

The earlier planner only projected effective lookup winners.  This worker
materialises the complete 1024 tier for *all* loose texture rows, including
shadowed mod layers, so no layer file is dropped merely because another layer
wins a lookup key.  Every output is keyed by the inventory ``asset_id`` and is
re-read and hash-verified.

Decisions:

* ``transform_strip``: byte-preserving top-mip strip of a validated DDS,
* ``transform_override``: an explicitly supplied, externally validated output
  for one asset (used for the oversized 2048x16691 normal atlas),
* ``copy_protected``: UI/lookup/support/environment/special textures kept byte
  identical,
* ``copy_exception``: no-mip, malformed, unknown-format or in-tier DDS kept
  byte identical,
* ``copy_non_dds``: non-DDS texture kept byte identical,
* ``skip_engine``: PC engine ``resources/vfs`` source supplied by the app,
* ``error``: the row could not be staged safely.

Only explicit private staging is written.  Sources stay read-only and every
source is hashed before and after its output is written.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from .headers import DdsError, read_texture_meta
from .semantics import (
    DEFAULT_CONFIG,
    POLICY_PROTECT,
    SemanticConfig,
    classify_semantic,
    policy_for,
    protection_reasons,
)
from .sizing import rgba8_chain_bytes
from .strip import (
    DEFAULT_ASPECT_LIMIT,
    analyze_top_mip_strip,
    sha256_file,
    strip_top_mips,
)
from ..paths import UnsafePath, validate_target_path

SCHEMA = "texture-batch-result-1"
SUMMARY_SCHEMA = "texture-batch-summary-1"
PARAMS_SCHEMA = "texture-batch-params-1"
DEFAULT_TIER = 1024
DEFAULT_MIN_FREE_BYTES = 10 * 1024**3
GIB = 1024**3

ENGINE_RESOURCE_PARTS = ("resources", "vfs")
ENGINE_RESOURCE_PARTS_MW = ("resources", "vfs-mw")

TRANSFORM_DECISIONS = frozenset({"transform_strip", "transform_override"})
COPY_DECISIONS = frozenset(
    {"copy_protected", "copy_exception", "copy_non_dds"}
)


class BatchError(RuntimeError):
    """Raised when the worker cannot continue safely."""


@dataclass(frozen=True)
class LayerAssignment:
    kind: str
    target_layer: str | None
    reason: str | None = None


def _normalize(path: str) -> str:
    return path.replace("/", "\\").rstrip("\\")


def _is_engine_resource(source_path: str) -> bool:
    parts = [part.lower() for part in source_path.replace("\\", "/").split("/") if part]
    for index in range(len(parts) - 1):
        if parts[index] == "resources" and parts[index + 1] in {"vfs", "vfs-mw"}:
            return True
    return False


def _source_root(source_path: str, relative_path: str) -> str | None:
    source = _normalize(source_path)
    relative = _normalize(relative_path)
    if not relative:
        return None
    if source.lower().endswith(relative.lower()):
        root = source[: len(source) - len(relative)].rstrip("\\")
        return root or None
    return None


@dataclass(frozen=True)
class LayerLayout:
    """Map a source directory to the mobile-config target layer."""

    mappings: dict[str, str] = field(default_factory=dict)
    excluded: tuple[str, ...] = ()

    @classmethod
    def from_plan(cls, path: Path) -> "LayerLayout":
        document = json.loads(path.read_text(encoding="utf-8"))
        layout = document.get("target", {}).get("layout", document.get("layout"))
        if not isinstance(layout, dict):
            raise BatchError(f"{path}: no target.layout mappings")
        mappings: dict[str, str] = {}
        for item in layout.get("mappings", []):
            source = item.get("source_path")
            target = item.get("target_relative")
            if not isinstance(source, str) or not isinstance(target, str):
                continue
            target = target.replace("\\", "/").strip("/")
            if not target or ".." in target.split("/") or target.startswith("/"):
                raise BatchError(f"{path}: unsafe target layer {target!r}")
            key = _normalize(source).lower()
            previous = mappings.get(key)
            if previous is not None and previous != target:
                raise BatchError(
                    f"{path}: source {source!r} maps to both {previous!r} and {target!r}"
                )
            mappings[key] = target
        excluded = tuple(
            _normalize(item["source_path"]).lower()
            for item in layout.get("excluded", [])
            if isinstance(item, dict) and isinstance(item.get("source_path"), str)
        )
        return cls(mappings=mappings, excluded=excluded)

    def resolve(
        self, source_path: str, relative_path: str, layer_index: int | None
    ) -> LayerAssignment:
        if _is_engine_resource(source_path):
            return LayerAssignment("engine", None, "engine_owned_resources")
        root = _source_root(source_path, relative_path)
        if root is not None:
            key = root.lower()
            if any(key == item or key.startswith(item + "\\") for item in self.excluded):
                return LayerAssignment("engine", None, "excluded_engine_source")
            if key in self.mappings:
                return LayerAssignment("layer", self.mappings[key])
        # Overlapping configured directories: use the longest source prefix.
        source = _normalize(source_path).lower()
        best: tuple[int, str] | None = None
        for key, target in self.mappings.items():
            if source.startswith(key + "\\") and (best is None or len(key) > best[0]):
                best = (len(key), target)
        if best is not None:
            return LayerAssignment("layer", best[1])
        fallback = f"layer-{int(layer_index or 0):04d}"
        return LayerAssignment("unmapped", fallback, "no_layout_mapping")


@dataclass(frozen=True)
class OutputOverride:
    """A pre-validated single-asset replacement supplied by the caller."""

    asset_id: str
    source_sha256: str
    output_path: Path
    output_sha256: str
    transform: dict
    validation: dict

    @classmethod
    def load(cls, path: Path) -> dict[str, "OutputOverride"]:
        document = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(document, dict) and "overrides" in document:
            items = document["overrides"]
        elif isinstance(document, dict) and "asset_id" in document:
            items = [document]
        elif isinstance(document, list):
            items = document
        else:
            raise BatchError(f"{path}: unsupported override document")
        result: dict[str, OutputOverride] = {}
        for item in items:
            if not isinstance(item, dict):
                raise BatchError(f"{path}: override must be an object")
            asset_id = item.get("asset_id")
            source_sha = item.get("source_sha256")
            output_path = item.get("output_path")
            output_sha = item.get("output_sha256")
            if not all(isinstance(value, str) and value for value in (asset_id, source_sha, output_path, output_sha)):
                raise BatchError(f"{path}: override missing asset/source/output/hash")
            transform = item.get("transform")
            validation = item.get("validation")
            if not isinstance(transform, dict) or not isinstance(validation, dict):
                raise BatchError(f"{path}: override needs transform and validation objects")
            resolved = Path(output_path)
            if not resolved.is_file():
                raise BatchError(f"{path}: override output missing: {resolved}")
            actual = sha256_file(resolved)
            if actual.lower() != output_sha.lower():
                raise BatchError(
                    f"{path}: override output hash {actual} != recorded {output_sha}"
                )
            if asset_id in result:
                raise BatchError(f"{path}: duplicate override for {asset_id}")
            result[asset_id] = cls(
                asset_id=asset_id,
                source_sha256=source_sha.lower(),
                output_path=resolved,
                output_sha256=actual.lower(),
                transform=transform,
                validation=validation,
            )
        return result


def _safe_relative(relative_path: str) -> Path:
    """Adopt the shared target-path policy before any staging write."""
    try:
        normalized = validate_target_path(relative_path)
    except UnsafePath as exc:
        raise BatchError(f"unsafe relative path {relative_path!r}: {exc}") from exc
    return Path(*normalized.split("/"))


def _iter_texture_rows(manifest_path: Path) -> Iterator[dict]:
    with manifest_path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise BatchError(f"{manifest_path}:{line_number}: row is not an object")
            if row.get("kind") != "texture":
                continue
            yield row


def _load_records(path: Path) -> tuple[dict[str, dict], int]:
    if not path.is_file():
        return {}, 0
    records: dict[str, dict] = {}
    corrupted = 0
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                corrupted += 1
                continue
            asset_id = record.get("asset_id")
            if isinstance(asset_id, str) and asset_id:
                records[asset_id] = record
    return records, corrupted


def _record_key(source_key: tuple[str, int, int]) -> str:
    path, size, mtime = source_key
    return f"{path}|{size}|{mtime}"


def _atomic_copy(source: Path, destination: Path, chunk_size: int = 1024 * 1024) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        with source.open("rb") as reader, temporary.open("wb") as writer:
            while chunk := reader.read(chunk_size):
                writer.write(chunk)
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def _copy_verified(source: Path, destination: Path) -> dict:
    source_hash_before = sha256_file(source)
    _atomic_copy(source, destination)
    output_hash = sha256_file(destination)
    source_hash_after = sha256_file(source)
    return {
        "source_bytes": source.stat().st_size,
        "output_bytes": destination.stat().st_size,
        "source_sha256": source_hash_before,
        "output_sha256": output_hash,
        "source_unchanged": source_hash_before == source_hash_after,
        "byte_identical": source_hash_before == output_hash,
    }


def _params_sha256(params: dict) -> str:
    text = json.dumps(
        params, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _resume_valid(
    record: dict,
    row: dict,
    staging_dir: Path,
    *,
    verify_output_hash: bool,
    expected_params_sha256: str,
) -> bool:
    if record.get("schema") != SCHEMA:
        return False
    if record.get("params_schema") != PARAMS_SCHEMA:
        return False
    if record.get("params_sha256") != expected_params_sha256:
        return False
    decision = record.get("decision")
    source_path = Path(str(row.get("source_path", "")))
    if str(record.get("source_path")) != str(row.get("source_path")):
        return False
    if record.get("relative_path") != row.get("relative_path"):
        return False
    if record.get("layer_index") != row.get("layer_index"):
        return False
    try:
        stat = source_path.stat()
    except OSError:
        return False
    if record.get("source_bytes") != stat.st_size:
        return False
    if record.get("source_mtime_ns") != stat.st_mtime_ns:
        return False
    if decision == "skip_engine":
        return True
    if decision not in TRANSFORM_DECISIONS | COPY_DECISIONS:
        return False
    staging_path = record.get("staging_path")
    if not isinstance(staging_path, str) or not staging_path:
        return False
    output = staging_dir / Path(staging_path.replace("/", os.sep))
    if not output.is_file():
        return False
    if output.stat().st_size != record.get("output_bytes"):
        return False
    if verify_output_hash and sha256_file(output) != record.get("output_sha256"):
        return False
    return True


def _strip_details(plan) -> dict:
    return plan.as_dict()


def _new_record(
    row: dict,
    assignment: LayerAssignment,
    staging_path: str | None,
    params_sha256: str,
) -> dict:
    return {
        "schema": SCHEMA,
        "params_schema": PARAMS_SCHEMA,
        "params_sha256": params_sha256,
        "asset_id": row.get("asset_id"),
        "relative_path": row.get("relative_path"),
        "source_path": row.get("source_path"),
        "source_layer_id": row.get("source_layer_id"),
        "layer_index": row.get("layer_index"),
        "target_layer": assignment.target_layer,
        "layer_assignment": assignment.kind,
        "effective": row.get("effective"),
        "shadowed_by": row.get("shadowed_by"),
        "manifest_bytes": row.get("bytes"),
        "staging_path": staging_path,
    }


class BatchWorker:
    """Stage every loose texture row with resumable, hash-verified outputs."""

    def __init__(
        self,
        manifest_path: Path,
        layout: LayerLayout,
        staging_dir: Path,
        results_dir: Path,
        *,
        tier: int = DEFAULT_TIER,
        config: SemanticConfig = DEFAULT_CONFIG,
        aspect_limit: float = DEFAULT_ASPECT_LIMIT,
        overrides: dict[str, OutputOverride] | None = None,
        resume: bool = True,
        verify_resume_hashes: bool = True,
        min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
        progress_every: int = 2000,
        progress: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        if tier <= 0:
            raise ValueError("tier must be positive")
        self.manifest_path = manifest_path
        self.layout = layout
        self.staging_dir = staging_dir
        self.results_dir = results_dir
        self.tier = tier
        self.config = config
        self.aspect_limit = aspect_limit
        self.overrides = overrides or {}
        self.resume = resume
        self.verify_resume_hashes = verify_resume_hashes
        self.min_free_bytes = min_free_bytes
        self.progress_every = max(1, progress_every)
        self.progress = progress
        self.cancel = cancel
        self.records_path = results_dir / "worker-manifest.jsonl"
        self.errors_path = results_dir / "worker-errors.jsonl"
        self.params = {
            "schema": PARAMS_SCHEMA,
            "tier": tier,
            "aspect_limit": aspect_limit,
            "semantic_config": config.to_dict(),
            "overrides": [
                {
                    "asset_id": override.asset_id,
                    "source_sha256": override.source_sha256,
                    "output_sha256": override.output_sha256,
                    "transform": override.transform,
                    "validation": override.validation,
                }
                for override in sorted(
                    self.overrides.values(), key=lambda item: item.asset_id
                )
            ],
        }
        self.params_sha256 = _params_sha256(self.params)

    # ------------------------------------------------------------------ checks
    def _preflight(self) -> dict:
        if not self.manifest_path.is_file():
            raise BatchError(f"manifest not found: {self.manifest_path}")
        staging = self.staging_dir.resolve()
        if staging == self.manifest_path.resolve():
            raise BatchError("staging directory must differ from the manifest")
        for source_root in (*self.layout.mappings, *self.layout.excluded):
            try:
                if staging.is_relative_to(Path(source_root).resolve()):
                    raise BatchError(
                        f"staging directory {staging} is inside source tree {source_root}"
                    )
            except (ValueError, OSError):
                continue
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.results_dir.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(self.staging_dir)
        if usage.free < self.min_free_bytes:
            raise BatchError(
                f"staging volume free {usage.free} < required {self.min_free_bytes}"
            )
        return {
            "staging_dir": str(self.staging_dir),
            "free_bytes_before": usage.free,
            "min_free_bytes": self.min_free_bytes,
        }

    # ------------------------------------------------------------------- runner
    def run(self) -> dict:
        preflight = self._preflight()
        started = time.time()
        records, corrupted = _load_records(self.records_path) if self.resume else ({}, 0)
        existing_count = len(records)
        errors: list[dict] = []
        appended = 0

        counts: collections.Counter[str] = collections.Counter()
        transform_cache: dict[str, dict] = {}
        processed = 0
        staged_this_run = 0
        seen: set[str] = set()

        with self.records_path.open("a", encoding="utf-8", newline="\n") as stream, self.errors_path.open(
            "a", encoding="utf-8", newline="\n"
        ) as error_stream:
            for row in _iter_texture_rows(self.manifest_path):
                if self.cancel is not None and self.cancel.is_set():
                    raise BatchError("texture staging cancelled")
                counts["texture_rows"] += 1
                if self.progress is not None:
                    self.progress(counts["texture_rows"])
                if row.get("container_id") is not None:
                    counts["archive_members_skipped"] += 1
                    continue
                counts["loose_rows"] += 1
                asset_id = row.get("asset_id")
                if not isinstance(asset_id, str) or not asset_id:
                    errors.append({"asset_id": asset_id, "error": "missing asset_id"})
                    continue
                seen.add(asset_id)
                source_path = str(row.get("source_path", ""))
                relative_path = str(row.get("relative_path", ""))
                layer_index = row.get("layer_index")
                assignment = self.layout.resolve(source_path, relative_path, layer_index)
                if assignment.kind == "engine":
                    counts["engine_rows_skipped"] += 1
                    try:
                        engine_stat = Path(source_path).stat()
                    except OSError:
                        engine_stat = None
                    previous = records.get(asset_id)
                    if (
                        self.resume
                        and previous is not None
                        and previous.get("decision") == "skip_engine"
                        and engine_stat is not None
                        and _resume_valid(
                            previous,
                            row,
                            self.staging_dir,
                            verify_output_hash=False,
                            expected_params_sha256=self.params_sha256,
                        )
                    ):
                        counts["resumed"] += 1
                        continue
                    record = _new_record(
                        row, assignment, None, self.params_sha256
                    )
                    record.update(
                        source_bytes=engine_stat.st_size if engine_stat else row.get("bytes"),
                        source_mtime_ns=engine_stat.st_mtime_ns if engine_stat else None,
                        decision="skip_engine",
                        reason=assignment.reason or "engine_owned",
                    )
                    records[asset_id] = record
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                    appended += 1
                    continue

                if self.resume and asset_id in records:
                    if _resume_valid(
                        records[asset_id],
                        row,
                        self.staging_dir,
                        verify_output_hash=self.verify_resume_hashes,
                        expected_params_sha256=self.params_sha256,
                    ):
                        counts["resumed"] += 1
                        processed += 1
                        continue

                record = self._process_row(
                    row,
                    assignment,
                    transform_cache=transform_cache,
                )
                records[asset_id] = record
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                appended += 1
                staged_this_run += 1
                processed += 1
                if record["decision"] == "error":
                    error_stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                    errors.append(
                        {
                            "asset_id": asset_id,
                            "relative_path": relative_path,
                            "error": record.get("error"),
                        }
                    )
                if processed % self.progress_every == 0:
                    print(
                        f"processed={processed} staged={staged_this_run} "
                        f"errors={len(errors)} elapsed={time.time() - started:.0f}s",
                        flush=True,
                    )

        # Canonical rewrite keeps one row per asset_id after any interrupted run.
        stale = set(records) - seen
        for asset_id in stale:
            del records[asset_id]
        self._rewrite_records(records)
        elapsed = time.time() - started
        summary = self._summarize(
            records,
            preflight,
            elapsed=elapsed,
            existing_count=existing_count,
            corrupted=corrupted,
            appended=appended,
            errors=errors,
            counts=counts,
        )
        self._write_summary(summary)
        return summary

    # --------------------------------------------------------------- per row
    def _process_row(
        self,
        row: dict,
        assignment: LayerAssignment,
        *,
        transform_cache: dict[str, dict],
    ) -> dict:
        relative_path = str(row.get("relative_path", ""))
        source_path = Path(str(row.get("source_path", "")))
        staging_rel = _safe_relative(relative_path)
        staging_path = f"{assignment.target_layer}/{staging_rel.as_posix()}"
        destination = self.staging_dir / Path(staging_path.replace("/", os.sep))

        record = _new_record(row, assignment, staging_path, self.params_sha256)
        if assignment.kind == "unmapped":
            record["layer_warning"] = assignment.reason

        try:
            stat = source_path.stat()
        except OSError as exc:
            record.update(decision="error", error=f"source_stat_failed: {exc}")
            return record
        manifest_bytes = int(row.get("bytes") or 0)
        record.update(
            source_bytes=stat.st_size,
            source_mtime_ns=stat.st_mtime_ns,
            manifest_size_matches=manifest_bytes == stat.st_size,
        )
        if manifest_bytes != stat.st_size:
            record["manifest_size_mismatch"] = {
                "manifest_bytes": manifest_bytes,
                "actual_bytes": stat.st_size,
            }

        is_dds = relative_path.lower().endswith(".dds")
        if not is_dds:
            return self._stage_copy(
                record, source_path, destination, decision="copy_non_dds"
            )

        try:
            meta = read_texture_meta(source_path)
        except (DdsError, OSError) as exc:
            record.update(parse_error=str(exc))
            return self._stage_copy(
                record,
                source_path,
                destination,
                decision="copy_exception",
                reason="texture_parse_error",
            )

        semantic_class = classify_semantic(relative_path, meta, self.config)
        policy = policy_for(semantic_class)
        reasons = protection_reasons(
            relative_path, meta, semantic_class, is_dds=True, config=self.config
        )
        record.update(
            format=meta.format_label,
            semantic_class=semantic_class,
            policy=policy,
            protected=bool(reasons),
            protect_reasons=reasons,
            width=meta.width,
            height=meta.height,
            mipmaps=meta.mipmaps,
            alpha_capable=meta.alpha_capable,
        )

        if manifest_bytes != stat.st_size:
            return self._stage_copy(
                record,
                source_path,
                destination,
                decision="copy_exception",
                reason="manifest_size_mismatch",
            )

        if policy == POLICY_PROTECT and reasons:
            return self._stage_copy(
                record,
                source_path,
                destination,
                decision="copy_protected",
                reason="protected:" + ",".join(reasons),
            )

        plan = analyze_top_mip_strip(
            source_path, self.tier, aspect_limit=self.aspect_limit
        )
        record["strip_plan"] = plan.as_dict()

        override = self.overrides.get(str(row.get("asset_id")))
        if override is not None:
            return self._stage_override(
                record, row, source_path, destination, override, meta, semantic_class
            )

        if not plan.eligible:
            return self._stage_copy(
                record,
                source_path,
                destination,
                decision="copy_exception",
                reason=plan.reason or "not_eligible",
                plan=plan,
            )

        cache_key = _record_key((str(source_path.resolve()), stat.st_size, stat.st_mtime_ns))
        cached = transform_cache.get(cache_key)
        if cached is not None and Path(cached["output_path"]).is_file():
            if sha256_file(Path(cached["output_path"])) == cached["output_sha256"]:
                copied = _copy_verified(Path(cached["output_path"]), destination)
                validation = dict(cached["validation"])
                validation.update(
                    source_unchanged=True,
                    output_sha256=copied["output_sha256"],
                    output_bytes=copied["output_bytes"],
                    output_size_matches_plan=copied["output_bytes"] == cached["output_bytes"],
                    deduplicated=True,
                )
                record.update(
                    decision="transform_strip",
                    reason="validated byte-preserving top-mip strip (deduplicated physical source)",
                    transform=cached["transform"],
                    source_sha256=cached["source_sha256"],
                    output_bytes=copied["output_bytes"],
                    output_sha256=copied["output_sha256"],
                    saved_bytes=cached["source_bytes"] - copied["output_bytes"],
                    deduplicated_from=cached["asset_id"],
                    validation=validation,
                )
                return record

        checks = strip_top_mips(source_path, destination, plan)
        output_meta = None
        try:
            output_meta = read_texture_meta(destination)
        except (DdsError, OSError):
            output_meta = None
        semantic_preserved = (
            output_meta is not None
            and classify_semantic(relative_path, output_meta, self.config)
            == semantic_class
        )
        validation = {
            **checks,
            "source_sha256": checks["source_sha256_before"],
            "semantic_class_preserved": semantic_preserved,
            "alpha_capable_preserved": (
                output_meta is not None
                and output_meta.alpha_capable == meta.alpha_capable
            ),
        }
        record.update(
            decision="transform_strip",
            reason="validated byte-preserving top-mip strip",
            transform=_strip_details(plan),
            source_sha256=checks["source_sha256_before"],
            output_bytes=checks["output_bytes"],
            output_sha256=checks["output_sha256"],
            saved_bytes=checks["source_bytes"] - checks["output_bytes"],
            validation=validation,
        )
        transform_cache[cache_key] = {
            "asset_id": row.get("asset_id"),
            "source_path": str(source_path),
            "source_bytes": checks["source_bytes"],
            "source_sha256": checks["source_sha256_before"],
            "output_path": str(destination),
            "output_bytes": checks["output_bytes"],
            "output_sha256": checks["output_sha256"],
            "transform": _strip_details(plan),
            "validation": validation,
        }
        return record

    def _stage_copy(
        self,
        record: dict,
        source_path: Path,
        destination: Path,
        *,
        decision: str,
        reason: str | None = None,
        plan=None,
    ) -> dict:
        checks = _copy_verified(source_path, destination)
        record.update(
            decision=decision,
            reason=reason,
            source_sha256=checks["source_sha256"],
            output_bytes=checks["output_bytes"],
            output_sha256=checks["output_sha256"],
            saved_bytes=0,
            validation={
                "source_unchanged": checks["source_unchanged"],
                "byte_identical": checks["byte_identical"],
                "output_bytes_match": checks["output_bytes"] == checks["source_bytes"],
                "header_matches_plan": True,
                "semantic_class_preserved": True,
                "alpha_capable_preserved": True,
            },
        )
        if plan is not None:
            record["keep_reason_detail"] = plan.detail
        return record

    def _stage_override(
        self,
        record: dict,
        row: dict,
        source_path: Path,
        destination: Path,
        override: OutputOverride,
        meta,
        semantic_class: str,
    ) -> dict:
        source_hash = sha256_file(source_path)
        if source_hash.lower() != override.source_sha256:
            record.update(
                decision="error",
                error=(
                    f"override source hash {source_hash} != recorded "
                    f"{override.source_sha256}"
                ),
                source_sha256=source_hash,
            )
            return record
        checks = _copy_verified(override.output_path, destination)
        if checks["output_sha256"].lower() != override.output_sha256:
            record.update(
                decision="error",
                error="override output hash changed during staging",
                output_sha256=checks["output_sha256"],
            )
            return record
        try:
            output_meta = read_texture_meta(destination)
        except (DdsError, OSError) as exc:
            record.update(decision="error", error=f"override output header: {exc}")
            return record
        expected_width = override.transform.get("output_width")
        expected_height = override.transform.get("output_height")
        expected_format = override.transform.get("format")
        header_ok = (
            output_meta.width == expected_width
            and output_meta.height == expected_height
            and (expected_format is None or output_meta.format_label == expected_format)
        )
        source_after = sha256_file(source_path)
        validation = {
            **override.validation,
            "source_unchanged": source_hash == source_after,
            "byte_identical": False,
            "output_size_matches_plan": checks["output_bytes"]
            == override.transform.get("output_bytes"),
            "header_matches_plan": header_ok,
            "semantic_class_preserved": classify_semantic(
                str(row.get("relative_path", "")), output_meta, self.config
            )
            == semantic_class,
            "alpha_capable_preserved": output_meta.alpha_capable == meta.alpha_capable,
        }
        record.update(
            decision="transform_override",
            reason="externally encoded, aspect-preserving single-asset resize",
            transform=override.transform,
            source_sha256=source_hash,
            output_bytes=checks["output_bytes"],
            output_sha256=checks["output_sha256"],
            saved_bytes=record.get("source_bytes", 0) - checks["output_bytes"],
            validation=validation,
        )
        return record

    # -------------------------------------------------------------- reporting
    def _rewrite_records(self, records: dict[str, dict]) -> None:
        temporary = self.records_path.with_name(self.records_path.name + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            for asset_id in sorted(records):
                stream.write(json.dumps(records[asset_id], ensure_ascii=False) + "\n")
        temporary.replace(self.records_path)

    def _summarize(
        self,
        records: dict[str, dict],
        preflight: dict,
        *,
        elapsed: float,
        existing_count: int,
        corrupted: int,
        appended: int,
        errors: list[dict],
        counts: collections.Counter,
    ) -> dict:
        layers: dict[str, dict] = {}
        semantics: dict[str, dict] = {}
        decisions: dict[str, dict] = {}
        unique_sources: dict[tuple[str, int, str], dict] = {}
        source_paths: dict[str, dict] = {}
        row_source_bytes = 0
        row_output_bytes = 0
        dds_source_bytes = 0
        dds_output_bytes = 0
        non_dds_output_bytes = 0
        validation_failures: list[str] = []
        staged_rows = 0
        deduplicated_rows = 0
        for asset_id, record in records.items():
            decision = record.get("decision")
            if decision == "skip_engine":
                continue
            if decision == "error":
                continue
            staged_rows += 1
            if record.get("deduplicated_from"):
                deduplicated_rows += 1
            source_bytes = int(record.get("source_bytes") or 0)
            output_bytes = int(record.get("output_bytes") or 0)
            row_source_bytes += source_bytes
            row_output_bytes += output_bytes
            if str(record.get("relative_path", "")).lower().endswith(".dds"):
                dds_source_bytes += source_bytes
                dds_output_bytes += output_bytes
            else:
                non_dds_output_bytes += output_bytes
            layer = str(record.get("target_layer"))
            bucket = layers.setdefault(
                layer,
                {
                    "files": 0,
                    "transformed": 0,
                    "copied": 0,
                    "source_bytes": 0,
                    "output_bytes": 0,
                    "saved_bytes": 0,
                },
            )
            bucket["files"] += 1
            bucket["source_bytes"] += source_bytes
            bucket["output_bytes"] += output_bytes
            bucket["saved_bytes"] += max(source_bytes - output_bytes, 0)
            if decision in TRANSFORM_DECISIONS:
                bucket["transformed"] += 1
            else:
                bucket["copied"] += 1

            semantic = record.get("semantic_class") or (
                "non_dds" if not str(record.get("relative_path", "")).lower().endswith(".dds") else "unknown"
            )
            sem = semantics.setdefault(
                semantic,
                {"files": 0, "transformed": 0, "source_bytes": 0, "output_bytes": 0},
            )
            sem["files"] += 1
            sem["source_bytes"] += source_bytes
            sem["output_bytes"] += output_bytes
            if decision in TRANSFORM_DECISIONS:
                sem["transformed"] += 1

            dec = decisions.setdefault(
                decision,
                {"files": 0, "source_bytes": 0, "output_bytes": 0, "saved_bytes": 0},
            )
            dec["files"] += 1
            dec["source_bytes"] += source_bytes
            dec["output_bytes"] += output_bytes
            dec["saved_bytes"] += max(source_bytes - output_bytes, 0)

            key = (
                str(record.get("source_path", "")).lower(),
                source_bytes,
                str(decision),
            )
            unique_sources.setdefault(key, record)
            path_key = str(record.get("source_path", "")).lower()
            source_paths.setdefault(path_key, record)

            validation = record.get("validation") or {}
            for name in (
                "source_unchanged",
                "semantic_class_preserved",
                "alpha_capable_preserved",
            ):
                if validation.get(name) is not True:
                    validation_failures.append(f"{asset_id}:{name}")
            if decision in TRANSFORM_DECISIONS:
                for name in ("payload_preserved", "header_matches_plan", "output_size_matches_plan"):
                    if validation.get(name) is not True and record.get("decision") != "transform_override":
                        validation_failures.append(f"{asset_id}:{name}")
                if record.get("decision") == "transform_override":
                    if validation.get("header_matches_plan") is not True:
                        validation_failures.append(f"{asset_id}:header_matches_plan")

        unique_source_bytes = sum(
            int(record.get("source_bytes") or 0) for record in unique_sources.values()
        )
        unique_output_bytes = sum(
            int(record.get("output_bytes") or 0) for record in unique_sources.values()
        )
        distinct_source_bytes = sum(
            int(record.get("source_bytes") or 0) for record in source_paths.values()
        )
        disk_bytes = 0
        disk_files = 0
        for root, _dirs, files in os.walk(self.staging_dir):
            for name in files:
                try:
                    disk_bytes += (Path(root) / name).stat().st_size
                    disk_files += 1
                except OSError:
                    continue
        manifest_hash = sha256_file(self.records_path)
        usage = shutil.disk_usage(self.staging_dir)
        summary = {
            "schema": SUMMARY_SCHEMA,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "tier": self.tier,
            "method": "byte_preserving_top_mip_strip_full_layer_staging",
            "resampling": any(
                record.get("decision") == "transform_override" for record in records.values()
            ),
            "staging_dir": str(self.staging_dir),
            "results_dir": str(self.results_dir),
            "worker_manifest": {
                "path": str(self.records_path),
                "bytes": self.records_path.stat().st_size,
                "sha256": manifest_hash,
                "records": len(records),
                "corrupted_lines_ignored": corrupted,
                "existing_records_at_start": existing_count,
                "appended_this_run": appended,
            },
            "errors": {
                "count": len(errors),
                "records": errors[:100],
                "log": str(self.errors_path),
            },
            "coverage": {
                "texture_rows_in_manifest": counts.get("texture_rows", 0),
                "loose_texture_rows": counts.get("loose_rows", 0),
                "archive_members_skipped": counts.get("archive_members_skipped", 0),
                "engine_rows_skipped": counts.get("engine_rows_skipped", 0),
                "staged_rows": staged_rows,
                "resumed_rows": counts.get("resumed", 0),
                "deduplicated_rows": deduplicated_rows,
                "distinct_source_paths": len(source_paths),
                "duplicate_source_rows": staged_rows - len(source_paths),
                "distinct_source_bytes": distinct_source_bytes,
                "safe_dedup_groups": len(unique_sources),
            },
            "storage": {
                "row_source_bytes": row_source_bytes,
                "row_output_bytes": row_output_bytes,
                "row_saved_bytes": row_source_bytes - row_output_bytes,
                "dds_source_bytes": dds_source_bytes,
                "dds_output_bytes": dds_output_bytes,
                "dds_saved_bytes": dds_source_bytes - dds_output_bytes,
                "non_dds_output_bytes": non_dds_output_bytes,
                "safe_dedup_source_bytes": unique_source_bytes,
                "safe_dedup_output_bytes": unique_output_bytes,
                "safe_dedup_saved_bytes": unique_source_bytes - unique_output_bytes,
                "staged_disk_bytes": disk_bytes,
                "staged_disk_files": disk_files,
                "disk_matches_rows": disk_bytes == row_output_bytes,
                "free_bytes_before": preflight["free_bytes_before"],
                "free_bytes_after": usage.free,
                "min_free_bytes": preflight["min_free_bytes"],
            },
            "decisions": decisions,
            "semantics": semantics,
            "layers": layers,
            "validation": {
                "failures": validation_failures[:100],
                "failure_count": len(validation_failures),
                "all_sources_unchanged": not any(
                    name.endswith("source_unchanged") for name in validation_failures
                ),
                "all_payloads_preserved": not any(
                    name.endswith("payload_preserved") for name in validation_failures
                ),
                "all_semantics_preserved": not any(
                    name.endswith("semantic_class_preserved") for name in validation_failures
                ),
            },
            "overrides": sorted(self.overrides),
            "elapsed_seconds": round(elapsed, 3),
            "limitations": [
                "Only loose texture rows are staged; archive members stay inside whole archives.",
                "Non-DDS textures are copied byte-identically, not converted.",
                "Savings are measured staged bytes, not a runtime reachability proof.",
                "Shadowed rows are preserved; this exceeds the effective lookup payload.",
                "The PC engine resources/vfs and vfs-mw sources are skipped because the app supplies them.",
            ],
        }
        return summary

    def _write_summary(self, summary: dict) -> None:
        summary_path = self.results_dir / "batch-summary.json"
        summary_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        report_path = self.results_dir / "batch-report.md"
        report_path.write_text(_render_batch_report(summary), encoding="utf-8")


def _gib(value: int) -> str:
    return f"{value / GIB:.3f}"


def _render_batch_report(summary: dict) -> str:
    storage = summary["storage"]
    validation = summary["validation"]
    lines = [
        "# Full 1024 texture tier: staged batch evidence",
        "",
        f"Generated: {summary['generated_at']}  ",
        f"Tier: {summary['tier']}  ",
        f"Staging: `{summary['staging_dir']}`",
        "",
        "This report records measured staged bytes for every loose texture row, including",
        "shadowed mod layers. It is not a deployment or runtime proof.",
        "",
        "## Result",
        "",
        "| Measure | Value |",
        "|---|---:|",
        f"| Loose texture rows | {summary['coverage']['loose_texture_rows']:,} |",
        f"| Staged rows | {summary['coverage']['staged_rows']:,} |",
        f"| Deduplicated physical-source rows | {summary['coverage']['deduplicated_rows']:,} |",
        f"| Distinct source paths | {summary['coverage']['distinct_source_paths']:,} |",
        f"| Duplicate source rows | {summary['coverage']['duplicate_source_rows']:,} |",
        f"| Safe dedup groups (source + decision) | {summary['coverage']['safe_dedup_groups']:,} |",
        f"| Engine-owned rows skipped | {summary['coverage']['engine_rows_skipped']:,} |",
        f"| Archive members skipped | {summary['coverage']['archive_members_skipped']:,} |",
        f"| Row source bytes | {storage['row_source_bytes']:,} ({_gib(storage['row_source_bytes'])} GiB) |",
        f"| Row staged bytes | {storage['row_output_bytes']:,} ({_gib(storage['row_output_bytes'])} GiB) |",
        f"| Row saved bytes | {storage['row_saved_bytes']:,} ({_gib(storage['row_saved_bytes'])} GiB) |",
        f"| Safe dedup source bytes | {_gib(storage['safe_dedup_source_bytes'])} GiB |",
        f"| Safe dedup output bytes | {_gib(storage['safe_dedup_output_bytes'])} GiB |",
        f"| On-disk staged bytes | {storage['staged_disk_bytes']:,} ({_gib(storage['staged_disk_bytes'])} GiB) |",
        f"| On-disk matches rows | {storage['disk_matches_rows']} |",
        f"| Free space before / after | {_gib(storage['free_bytes_before'])} / {_gib(storage['free_bytes_after'])} GiB |",
        "",
        "## Decisions",
        "",
        "| Decision | Files | Source GiB | Output GiB | Saved GiB |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, bucket in sorted(summary["decisions"].items()):
        lines.append(
            f"| `{name}` | {bucket['files']:,} | {_gib(bucket['source_bytes'])} | "
            f"{_gib(bucket['output_bytes'])} | {_gib(bucket['saved_bytes'])} |"
        )
    lines += [
        "",
        "## Validation",
        "",
        f"- Validation failures: {validation['failure_count']}",
        f"- All sources unchanged: {validation['all_sources_unchanged']}",
        f"- All transformed payloads preserved: {validation['all_payloads_preserved']}",
        f"- All semantic classes preserved: {validation['all_semantics_preserved']}",
        f"- Worker manifest: `{summary['worker_manifest']['path']}` "
        f"({summary['worker_manifest']['bytes']:,} bytes, "
        f"`{summary['worker_manifest']['sha256']}`)",
        "",
        "## Top layers",
        "",
        "| Layer | Files | Transformed | Source GiB | Output GiB |",
        "|---|---:|---:|---:|---:|",
    ]
    top = sorted(
        summary["layers"].items(), key=lambda item: -item[1]["output_bytes"]
    )[:20]
    for name, bucket in top:
        lines.append(
            f"| `{name}` | {bucket['files']:,} | {bucket['transformed']:,} | "
            f"{_gib(bucket['source_bytes'])} | {_gib(bucket['output_bytes'])} |"
        )
    lines += [
        "",
        "## Semantics",
        "",
        "| Class | Files | Transformed | Source GiB | Output GiB |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, bucket in sorted(summary["semantics"].items()):
        lines.append(
            f"| `{name}` | {bucket['files']:,} | {bucket['transformed']:,} | "
            f"{_gib(bucket['source_bytes'])} | {_gib(bucket['output_bytes'])} |"
        )
    lines += ["", "## Limitations", ""]
    lines += [f"- {item}" for item in summary["limitations"]]
    lines.append("")
    return "\n".join(lines)
