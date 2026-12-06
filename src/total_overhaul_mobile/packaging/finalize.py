"""Local final payload assembly from a validated plan and texture batch.

This module deliberately separates **local assembly** from **deployment
clearance**.  A plan may still carry compatibility, target-filesystem and
device-runtime blockers that forbid deployment; those do not forbid building a
local tree.  Structural blockers (missing sources, unsafe paths, collisions,
order failures) always stop assembly.

Verified staged textures are hardlinked where the staging and payload roots are
on the same volume, so the 44.6 GiB texture tier is not duplicated.  Everything
else is copied once and hashed while copying.  The staging tree and all sources
remain untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .hashing import CHUNK_SIZE, sha256_file
from .model import PlanEntry, StagingPlan
from ..paths import UnsafePath, resolve_under, validate_target_path
from .texture_batch import (
    SKIP_ENGINE,
    STAGED_DECISIONS,
    TRANSFORM_OVERRIDE,
    BatchLoad,
    TextureBatchResult,
    is_engine_source,
    override_evidence_problems,
)

DEPLOYMENT_ONLY_BLOCKERS = {
    "target_filesystem_unproven",
    "compatibility_unresolved",
    "shadow_omission_conditional_only",
}

RESOLVED_PLANNING_BLOCKERS = {
    "insufficient_free_space",
    "transform_execution_incomplete",
    "free_space_unmeasured",
    "projection_exceeds_hard_cap",
    "budget_exceeds_target",
    "reserve_exceeds_free_space",
}

STATE_FILE = "assembly-state.json"
PART_SUFFIX = ".assembly-part"


class AssemblyRefused(RuntimeError):
    """Raised when local assembly would violate a safety or integrity gate."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _slash(path: str) -> str:
    return path.replace("\\", "/")


@dataclass(frozen=True)
class FinalFile:
    target_relative: str
    source_path: str
    source_kind: str
    link_mode: str
    bytes: int
    sha256: str | None
    decision: str
    asset_id: str = ""
    override: bool = False
    resampling: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "target_relative": self.target_relative,
            "source_path": self.source_path,
            "source_kind": self.source_kind,
            "link_mode": self.link_mode,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "decision": self.decision,
            "asset_id": self.asset_id,
            "override": self.override,
            "resampling": self.resampling,
        }


@dataclass
class AssemblyPlan:
    files: list[FinalFile] = field(default_factory=list)
    empty_dirs: list[str] = field(default_factory=list)
    logical_bytes: int = 0
    hardlink_bytes: int = 0
    copy_bytes: int = 0
    texture_files: int = 0
    copied_files: int = 0
    override_files: int = 0
    container_files: int = 0
    extra_files: int = 0
    blockers: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    deployment_blockers: list[dict[str, Any]] = field(default_factory=list)
    resolved_blockers: list[dict[str, Any]] = field(default_factory=list)
    batch_sha256: str = ""
    budget_bytes: int = 0
    free_bytes: int | None = None
    reserve_bytes: int = 0
    errors: int = 0

    @property
    def assembly_ready(self) -> bool:
        return not self.blockers

    def plan_digest(self) -> str:
        """Stable digest of the exact assembly plan, including source identity."""
        rows = [
            {
                "target_relative": item.target_relative,
                "source_path": item.source_path,
                "source_kind": item.source_kind,
                "link_mode": item.link_mode,
                "bytes": item.bytes,
                "sha256": item.sha256,
                "decision": item.decision,
                "asset_id": item.asset_id,
                "override": item.override,
                "resampling": item.resampling,
            }
            for item in sorted(self.files, key=lambda entry: entry.target_relative)
        ]
        payload = {
            "files": rows,
            "empty_dirs": sorted(self.empty_dirs),
        }
        text = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def add_blocker(self, code: str, detail: str, samples: object = ()) -> None:
        self.blockers.append(
            {
                "code": code,
                "detail": detail,
                "samples": [str(item) for item in samples] if samples else [],
            }
        )
        self.errors += 1

    def to_json(self) -> dict[str, Any]:
        return {
            "logical_bytes": self.logical_bytes,
            "hardlink_bytes": self.hardlink_bytes,
            "copy_bytes": self.copy_bytes,
            "texture_files": self.texture_files,
            "copied_files": self.copied_files,
            "override_files": self.override_files,
            "container_files": self.container_files,
            "extra_files": self.extra_files,
            "files": len(self.files),
            "empty_dirs": len(self.empty_dirs),
            "plan_digest": self.plan_digest(),
            "batch_sha256": self.batch_sha256,
            "budget_bytes": self.budget_bytes,
            "free_bytes": self.free_bytes,
            "reserve_bytes": self.reserve_bytes,
            "assembly_ready": self.assembly_ready,
            "errors": self.errors,
            "blockers": self.blockers,
            "deployment_blockers": self.deployment_blockers,
            "resolved_planning_blockers": self.resolved_blockers,
            "warnings": self.warnings,
        }


def _structural_blockers(
    plan: StagingPlan,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    structural: list[dict[str, Any]] = []
    deployment: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    for blocker in plan.blockers:
        payload = blocker.to_json()
        if blocker.code in RESOLVED_PLANNING_BLOCKERS:
            resolved.append(payload)
        elif blocker.code in DEPLOYMENT_ONLY_BLOCKERS:
            deployment.append(payload)
        else:
            structural.append(payload)
    return structural, deployment, resolved


def _entry_texture_results(
    entry: PlanEntry, batch: BatchLoad
) -> list[TextureBatchResult]:
    results: list[TextureBatchResult] = []
    seen: set[str] = set()
    for asset_id in entry.asset_ids:
        record = batch.by_id.get(asset_id)
        if record is None or not record.staged:
            continue
        if record.asset_id in seen:
            continue
        seen.add(record.asset_id)
        results.append(record)
    return results


def _summary_check(
    batch: BatchLoad, summary: dict[str, Any], assembly: AssemblyPlan
) -> None:
    if summary.get("schema") not in (None, "texture-batch-summary-1"):
        assembly.add_blocker(
            "texture_summary_invalid",
            f"texture batch summary schema is {summary.get('schema')!r}",
        )
    worker = summary.get("worker_manifest") or {}
    expected_sha = worker.get("sha256")
    if not expected_sha:
        assembly.add_blocker(
            "texture_summary_invalid", "texture batch summary has no worker manifest hash"
        )
    elif batch.sha256.lower() != str(expected_sha).lower():
        assembly.add_blocker(
            "texture_manifest_hash_mismatch",
            (
                f"worker manifest hash {batch.sha256} does not match the batch "
                f"summary {expected_sha}"
            ),
        )
    expected_records = worker.get("records")
    if expected_records is not None and int(expected_records) != len(batch.records):
        assembly.add_blocker(
            "texture_manifest_count_mismatch",
            f"worker manifest has {len(batch.records)} records, summary says {expected_records}",
        )
    coverage = summary.get("coverage") or {}
    staged_rows = coverage.get("staged_rows")
    if staged_rows is not None:
        staged_count = sum(
            1 for record in batch.records if record.decision in STAGED_DECISIONS
        )
        if int(staged_rows) != staged_count:
            assembly.add_blocker(
                "texture_manifest_count_mismatch",
                f"worker manifest has {staged_count} staged rows, summary says {staged_rows}",
            )
    storage = summary.get("storage") or {}
    row_output = storage.get("row_output_bytes")
    if row_output is not None and int(row_output) != batch.output_bytes:
        assembly.add_blocker(
            "texture_manifest_bytes_mismatch",
            f"worker manifest output bytes {batch.output_bytes}, summary says {row_output}",
        )
    errors = summary.get("errors") or {}
    if int(errors.get("count", 0) or 0) != 0:
        assembly.add_blocker(
            "texture_batch_errors", f"texture batch reports {errors.get('count')} errors"
        )
    validation = summary.get("validation") or {}
    if int(validation.get("failure_count", 0) or 0) != 0:
        assembly.add_blocker(
            "texture_batch_validation_failures",
            f"texture batch reports {validation.get('failure_count')} validation failures",
        )


def build_assembly_plan(
    plan: StagingPlan,
    batch: BatchLoad,
    batch_summary: dict[str, Any],
    *,
    staging_root: str | Path,
    extra_files: Iterable[tuple[str, str | Path]] = (),
    budget_bytes: int,
    free_bytes: int | None,
    reserve_bytes: int,
) -> AssemblyPlan:
    assembly = AssemblyPlan(
        batch_sha256=batch.sha256,
        budget_bytes=budget_bytes,
        free_bytes=free_bytes,
        reserve_bytes=reserve_bytes,
    )
    structural, deployment, resolved = _structural_blockers(plan)
    assembly.deployment_blockers = deployment
    assembly.resolved_blockers = resolved
    for payload in structural:
        assembly.add_blocker(
            payload["code"], payload["detail"], payload.get("samples", ())
        )
    for error in batch.errors[:100]:
        assembly.add_blocker("texture_batch_invalid", error)
    if len(batch.errors) > 100:
        assembly.add_blocker(
            "texture_batch_invalid",
            f"{len(batch.errors) - 100} further texture batch errors suppressed",
        )
    _summary_check(batch, batch_summary, assembly)

    staging = Path(staging_root).expanduser()
    if not staging.is_dir():
        assembly.add_blocker(
            "texture_staging_missing", f"texture staging root is missing: {staging}"
        )

    layer_targets = {
        str(item["target_relative"]) for item in plan.layer_order if item.get("target_relative")
    }
    if not layer_targets:
        assembly.add_blocker("layout_missing_layers", "plan has no target layer order")
    assembly.empty_dirs = sorted(layer_targets)

    texture_entries = [entry for entry in plan.entries if entry.kind == "texture"]
    non_texture = [entry for entry in plan.entries if entry.kind != "texture"]
    consumed: set[str] = set()
    target_keys: dict[str, str] = {}

    for entry in texture_entries:
        results = _entry_texture_results(entry, batch)
        if not results:
            assembly.add_blocker(
                "texture_result_missing",
                f"texture row {entry.relative_path!r} has no staged batch result",
                [entry.output_path],
            )
            continue
        if len(results) > 1:
            paths = sorted({result.staging_path or "" for result in results})
            assembly.add_blocker(
                "texture_result_ambiguous",
                f"texture row {entry.relative_path!r} has multiple staged results",
                paths,
            )
            continue
        result = results[0]
        if result.asset_id in consumed:
            assembly.add_blocker(
                "texture_result_duplicate_use",
                f"staged result {result.asset_id} is used more than once",
            )
            continue
        consumed.add(result.asset_id)
        if result.target_layer != entry.layer_dir:
            assembly.add_blocker(
                "texture_layer_mismatch",
                (
                    f"texture row {entry.relative_path!r} target layer "
                    f"{entry.layer_dir!r} != worker {result.target_layer!r}"
                ),
                [entry.output_path],
            )
            continue
        if _slash(result.staging_path or "") != _slash(entry.output_path):
            assembly.add_blocker(
                "texture_path_mismatch",
                (
                    f"texture row {entry.relative_path!r} planned "
                    f"{entry.output_path!r} != worker {result.staging_path!r}"
                ),
                [entry.output_path],
            )
            continue
        if _slash(result.relative_path) != _slash(entry.relative_path):
            assembly.add_blocker(
                "texture_relative_path_mismatch",
                f"texture row {entry.relative_path!r} != worker {result.relative_path!r}",
                [entry.output_path],
            )
            continue
        if _norm(result.source_path) != _norm(entry.origin_source_path):
            assembly.add_blocker(
                "texture_source_mismatch",
                (
                    f"texture row {entry.relative_path!r} source "
                    f"{entry.origin_source_path!r} != worker {result.source_path!r}"
                ),
                [entry.output_path],
            )
            continue
        if result.source_bytes != entry.origin_bytes:
            assembly.add_blocker(
                "texture_source_size_mismatch",
                (
                    f"texture row {entry.relative_path!r} source bytes "
                    f"{entry.origin_bytes} != worker {result.source_bytes}"
                ),
                [entry.output_path],
            )
            continue
        staged_path = (staging / (result.staging_path or "")).resolve()
        try:
            if staged_path != staging.resolve() and staging.resolve() not in staged_path.parents:
                raise UnsafePath(f"staged path escapes {staging}")
        except UnsafePath as exc:
            assembly.add_blocker(
                "texture_staging_escape", f"{entry.output_path}: {exc}"
            )
            continue
        if not staged_path.is_file():
            assembly.add_blocker(
                "texture_staged_file_missing",
                f"staged texture is missing: {staged_path}",
                [entry.output_path],
            )
            continue
        if staged_path.is_symlink():
            assembly.add_blocker(
                "texture_staged_file_symlink",
                f"staged texture is a symlink: {staged_path}",
                [entry.output_path],
            )
            continue
        if staged_path.stat().st_size != int(result.output_bytes or 0):
            assembly.add_blocker(
                "texture_staged_size_mismatch",
                (
                    f"staged texture {staged_path} is {staged_path.stat().st_size} "
                    f"bytes, worker says {result.output_bytes}"
                ),
                [entry.output_path],
            )
            continue
        target = validate_target_path(entry.output_path)
        key = target.lower()
        if key in target_keys:
            assembly.add_blocker(
                "target_path_duplicate",
                f"target path {target!r} is claimed twice",
                [target_keys[key], target],
            )
            continue
        target_keys[key] = target
        assembly.files.append(
            FinalFile(
                target_relative=target,
                source_path=str(staged_path),
                source_kind="staged_texture",
                link_mode="hardlink",
                bytes=int(result.output_bytes or 0),
                sha256=result.output_sha256,
                decision=result.decision,
                asset_id=result.asset_id,
                override=result.is_override,
                resampling=bool(result.transform.get("resampling")) if result.is_override else False,
            )
        )
        assembly.texture_files += 1
        if result.is_override:
            assembly.override_files += 1

    for entry in non_texture:
        if entry.decision == "transform":
            assembly.add_blocker(
                "non_texture_transform_unexpected",
                f"non-texture row {entry.relative_path!r} declares a transform",
                [entry.output_path],
            )
            continue
        source = Path(entry.source_path)
        if not source.is_file():
            assembly.add_blocker(
                "source_missing", f"source is missing for {entry.relative_path!r}: {source}"
            )
            continue
        size = source.stat().st_size
        if size != entry.bytes:
            assembly.add_blocker(
                "source_size_mismatch",
                f"source {source} is {size} bytes, plan says {entry.bytes}",
                [entry.output_path],
            )
            continue
        target = validate_target_path(entry.output_path)
        key = target.lower()
        if key in target_keys:
            assembly.add_blocker(
                "target_path_duplicate",
                f"target path {target!r} is claimed twice",
                [target_keys[key], target],
            )
            continue
        target_keys[key] = target
        assembly.files.append(
            FinalFile(
                target_relative=target,
                source_path=str(source),
                source_kind=entry.role,
                link_mode="copy",
                bytes=entry.bytes,
                sha256=entry.sha256,
                decision=entry.decision,
                asset_id=entry.asset_id,
            )
        )
        assembly.copied_files += 1
        if entry.role == "container":
            assembly.container_files += 1

    extra_count = 0
    for target_name, source_name in extra_files:
        source = Path(source_name)
        if not source.is_file():
            assembly.add_blocker(
                "extra_source_missing", f"extra source is missing: {source}"
            )
            continue
        target = validate_target_path(target_name)
        key = target.lower()
        if key in target_keys:
            assembly.add_blocker(
                "target_path_duplicate",
                f"extra target {target!r} collides with the staged tree",
            )
            continue
        target_keys[key] = target
        assembly.files.append(
            FinalFile(
                target_relative=target,
                source_path=str(source),
                source_kind="extra",
                link_mode="copy",
                bytes=source.stat().st_size,
                sha256=sha256_file(source),
                decision="copy_extra",
            )
        )
        extra_count += 1
        assembly.copied_files += 1
    assembly.extra_files = extra_count

    staged_not_used = sorted(
        record.asset_id
        for record in batch.records
        if record.decision in STAGED_DECISIONS and record.asset_id not in consumed
    )
    if staged_not_used:
        assembly.add_blocker(
            "texture_result_unused",
            f"{len(staged_not_used)} staged texture result(s) are not in the plan",
            [batch.by_id[item].relative_path for item in staged_not_used[:10]],
        )
    skipped = [record for record in batch.records if record.decision == SKIP_ENGINE]
    for record in skipped:
        if record.asset_id in consumed or any(
            record.asset_id in entry.asset_ids for entry in plan.entries
        ):
            assembly.add_blocker(
                "engine_row_staged",
                f"engine-owned texture row {record.relative_path!r} is in the plan",
            )
        if not is_engine_source(record.source_path):
            assembly.add_blocker(
                "engine_row_source_mismatch",
                f"skip_engine row {record.relative_path!r} is not under engine resources",
            )
    assembly.warnings.append(
        f"{len(skipped)} engine-owned texture rows skipped by the texture worker"
    )

    overrides = [record for record in batch.records if record.decision == TRANSFORM_OVERRIDE]
    if len(overrides) > 1:
        assembly.add_blocker(
            "atlas_override_count",
            f"expected at most one transform_override row, found {len(overrides)}",
        )
    for override in overrides:
        problems = override_evidence_problems(
            override.transform, override.validation
        )
        if problems:
            assembly.add_blocker(
                "atlas_override_unvalidated",
                f"atlas override {override.relative_path!r} does not carry accepted "
                "evidence: " + "; ".join(problems),
            )

    assembly.logical_bytes = sum(item.bytes for item in assembly.files)
    assembly.hardlink_bytes = sum(
        item.bytes for item in assembly.files if item.link_mode == "hardlink"
    )
    assembly.copy_bytes = sum(
        item.bytes for item in assembly.files if item.link_mode == "copy"
    )
    if assembly.logical_bytes > budget_bytes:
        assembly.add_blocker(
            "local_budget_exceeded",
            (
                f"assembled payload is {assembly.logical_bytes} bytes, budget is "
                f"{budget_bytes} bytes"
            ),
        )
    if free_bytes is not None and assembly.copy_bytes + reserve_bytes > free_bytes:
        assembly.add_blocker(
            "local_free_space_insufficient",
            (
                f"copying {assembly.copy_bytes} bytes plus {reserve_bytes} reserve "
                f"needs {assembly.copy_bytes + reserve_bytes}, only {free_bytes} free"
            ),
        )
    if any(record.decision == TRANSFORM_OVERRIDE for record in batch.records):
        assembly.warnings.append(
            "one atlas override is explicitly non-byte-preserving and resampled; "
            "it is marked in the final manifest"
        )
    assembly.warnings.append(
        "local assembly is not deployment clearance; compatibility and target "
        "filesystem blockers are reported separately"
    )
    return assembly


def snapshot_batch(
    manifest_path: str | Path,
    summary_path: str | Path,
    dest_dir: str | Path,
    *,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Copy the worker manifest and verify it against the summary hash.

    The snapshot is the immutable input for assembly.  Resume runs that append
    nothing still match; a partial or stale manifest does not.
    """
    manifest = Path(manifest_path)
    summary_file = Path(summary_path)
    summary = json.loads(summary_file.read_text(encoding="utf-8"))
    expected = str((summary.get("worker_manifest") or {}).get("sha256", "")).lower()
    if not expected:
        raise AssemblyRefused("texture summary has no worker manifest hash")
    destination = Path(dest_dir)
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / "worker-manifest.jsonl"
    temporary = target.with_name(target.name + ".tmp")
    digest = hashlib.sha256()
    size = 0
    try:
        with manifest.open("rb") as reader, temporary.open("wb") as writer:
            while True:
                chunk = reader.read(CHUNK_SIZE)
                if not chunk:
                    break
                writer.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        actual = digest.hexdigest()
        if actual.lower() != expected:
            raise AssemblyRefused(
                f"worker manifest hash {actual} does not match summary {expected}; "
                "the texture workspace was still writing"
            )
        os.replace(temporary, target)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    copied_summary = destination / "batch-summary.json"
    shutil.copyfile(summary_file, copied_summary)
    metadata: dict[str, Any] = {
        "snapshot_at": _now(),
        "manifest_source": str(manifest),
        "manifest_snapshot": str(target),
        "manifest_bytes": size,
        "manifest_sha256": digest.hexdigest(),
        "summary_source": str(summary_file),
        "summary_snapshot": str(copied_summary),
        "summary_sha256": sha256_file(copied_summary),
        "records": (summary.get("worker_manifest") or {}).get("records"),
        "staged_rows": (summary.get("coverage") or {}).get("staged_rows"),
    }
    if report_path is not None:
        report = Path(report_path)
        if report.is_file():
            copied_report = destination / "batch-report.md"
            shutil.copyfile(report, copied_report)
            metadata["report_snapshot"] = str(copied_report)
            metadata["report_sha256"] = sha256_file(copied_report)
    _write_json_atomic(destination / "snapshot.json", metadata)
    return metadata


def _state_path(results_dir: Path) -> Path:
    return results_dir / STATE_FILE


def _load_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"entries": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise AssemblyRefused(f"assembly state file is unreadable: {path}")
    if not isinstance(data, dict):
        raise AssemblyRefused(f"assembly state file is invalid: {path}")
    data.setdefault("entries", {})
    return data


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def _copy_hashed(source: Path, destination: Path, expected_sha: str | None) -> str:
    temp = destination.with_name(destination.name + PART_SUFFIX)
    digest = hashlib.sha256()
    try:
        with source.open("rb") as reader, temp.open("wb") as writer:
            while True:
                chunk = reader.read(CHUNK_SIZE)
                if not chunk:
                    break
                writer.write(chunk)
                digest.update(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        computed = digest.hexdigest()
        if expected_sha and computed.lower() != expected_sha.lower():
            raise AssemblyRefused(
                f"{source}: copied sha256 {computed} != expected {expected_sha}"
            )
        os.replace(temp, destination)
        return computed
    except Exception:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def assemble_local(
    assembly: AssemblyPlan,
    payload_root: str | Path,
    results_dir: str | Path,
    *,
    apply: bool,
    fail_after: int | None = None,
    max_path_length: int = 259,
    progress: Callable[[int], None] | None = None,
    cancel: threading.Event | None = None,
) -> dict[str, Any]:
    root = Path(payload_root).expanduser()
    results = Path(results_dir).expanduser()
    if not apply:
        for item in assembly.files:
            if not Path(item.source_path).is_file():
                raise AssemblyRefused(f"source disappeared: {item.source_path}")
        return {
            "applied": False,
            "payload_root": str(root),
            "files": len(assembly.files),
            "logical_bytes": assembly.logical_bytes,
            "hardlink_bytes": assembly.hardlink_bytes,
            "copy_bytes": assembly.copy_bytes,
            "blockers": assembly.blockers,
        }

    if assembly.blockers:
        codes = ", ".join(sorted({item["code"] for item in assembly.blockers}))
        raise AssemblyRefused(f"assembly plan has blockers: {codes}")
    if not assembly.files:
        raise AssemblyRefused("assembly plan has no files")

    state_path = _state_path(results)
    if root.exists() and any(root.iterdir()):
        if not state_path.is_file():
            raise AssemblyRefused(
                f"payload root is not empty and has no assembly state: {root}"
            )
    else:
        root.mkdir(parents=True, exist_ok=True)
    for relative in assembly.empty_dirs:
        resolve_under(root, relative).mkdir(parents=True, exist_ok=True)

    base = os.path.abspath(str(root))
    for item in assembly.files:
        candidate = os.path.abspath(
            os.path.join(base, *item.target_relative.replace("\\", "/").split("/"))
        )
        if len(candidate) + len(PART_SUFFIX) > max_path_length:
            raise AssemblyRefused(
                f"payload path would exceed {max_path_length} characters: {candidate}"
            )

    state = _load_state(state_path)
    plan_digest = assembly.plan_digest()
    if state.get("plan_digest") != plan_digest:
        # A resume record from another plan (or from before plan digesting)
        # is never trusted.  Existing planned destinations are replaced
        # atomically below; unexpected extras are caught by the exact final
        # listing.
        state["entries"] = {}
    state["plan_digest"] = plan_digest
    state["payload_root"] = str(root)
    state["updated_at"] = _now()
    root_device = os.stat(root).st_dev
    copied = 0
    linked = 0
    skipped = 0
    bytes_copied = 0
    bytes_linked = 0
    completed = 0
    handled = 0
    for item in sorted(assembly.files, key=lambda entry: entry.target_relative):
        if cancel is not None and cancel.is_set():
            state["updated_at"] = _now()
            _write_json_atomic(state_path, state)
            raise AssemblyRefused("assembly cancelled")
        handled += 1
        if progress is not None:
            progress(handled)
        destination = resolve_under(root, item.target_relative)
        record = state["entries"].get(item.target_relative)
        if record and record.get("completed") and destination.is_file():
            if (
                item.sha256
                and record.get("sha256") == item.sha256.lower()
                and record.get("asset_id") == item.asset_id
                and record.get("bytes") == item.bytes
                and destination.stat().st_size == item.bytes
            ):
                skipped += 1
                continue
        if destination.exists():
            if not destination.is_file():
                raise AssemblyRefused(
                    f"{item.target_relative}: destination is not a regular file"
                )
            # No matching completed record: replace the planned file.  A
            # non-empty root without any state was already refused above.
        destination.parent.mkdir(parents=True, exist_ok=True)
        actual_mode = item.link_mode
        if item.link_mode == "hardlink":
            if os.stat(item.source_path).st_dev != root_device:
                actual_mode = "copy"
        if actual_mode == "hardlink":
            try:
                os.link(item.source_path, destination)
                if not os.path.samefile(item.source_path, destination):
                    raise AssemblyRefused(
                        f"{item.target_relative}: hardlink is not the staged file"
                    )
                linked += 1
                bytes_linked += item.bytes
                computed = item.sha256 or sha256_file(destination)
            except OSError:
                actual_mode = "copy"
        if actual_mode == "copy":
            computed = _copy_hashed(
                Path(item.source_path), destination, item.sha256
            )
            copied += 1
            bytes_copied += item.bytes
        state["entries"][item.target_relative] = {
            "completed": True,
            "link_mode": actual_mode,
            "bytes": item.bytes,
            "sha256": computed.lower() if computed else None,
            "source_path": item.source_path,
            "source_kind": item.source_kind,
            "decision": item.decision,
            "asset_id": item.asset_id,
            "override": item.override,
            "resampling": item.resampling,
        }
        completed += 1
        if completed % 500 == 0:
            state["updated_at"] = _now()
            _write_json_atomic(state_path, state)
        if fail_after is not None and completed >= fail_after:
            state["updated_at"] = _now()
            _write_json_atomic(state_path, state)
            raise AssemblyRefused(
                f"assembly interrupted after {completed} files for resume testing"
            )
    state["updated_at"] = _now()
    _write_json_atomic(state_path, state)

    manifest_path = results / "final-manifest.jsonl"
    results.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("w", encoding="utf-8", newline="\n") as stream:
        for item in sorted(assembly.files, key=lambda entry: entry.target_relative):
            record = state["entries"].get(item.target_relative, {})
            row = item.to_json()
            row["actual_link_mode"] = record.get("link_mode", item.link_mode)
            row["final_sha256"] = record.get("sha256", item.sha256)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    for item in assembly.files:
        destination = resolve_under(root, item.target_relative)
        if not destination.is_file():
            raise AssemblyRefused(
                f"final verification: missing {item.target_relative}"
            )
        if destination.stat().st_size != item.bytes:
            raise AssemblyRefused(
                f"final verification: size mismatch {item.target_relative}"
            )
        if (
            state["entries"].get(item.target_relative, {}).get("link_mode")
            == "hardlink"
            and os.stat(item.source_path).st_dev == root_device
        ):
            if not os.path.samefile(item.source_path, destination):
                raise AssemblyRefused(
                    f"final verification: hardlink broken {item.target_relative}"
                )

    planned = {item.target_relative: item.bytes for item in assembly.files}
    actual: dict[str, int] = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise AssemblyRefused(
                f"final verification: payload contains a symlink: {path}"
            )
        if path.is_file():
            actual[path.relative_to(root).as_posix()] = path.stat().st_size
    missing = sorted(set(planned) - set(actual))
    extra = sorted(set(actual) - set(planned))
    mismatched = sorted(
        relative
        for relative in set(planned) & set(actual)
        if planned[relative] != actual[relative]
    )
    if missing or extra or mismatched:
        raise AssemblyRefused(
            "payload_listing_mismatch: "
            f"{len(missing)} missing, {len(extra)} extra, "
            f"{len(mismatched)} size mismatch"
        )

    summary = {
        "applied": True,
        "payload_root": str(root),
        "results_dir": str(results),
        "files": len(assembly.files),
        "logical_bytes": assembly.logical_bytes,
        "hardlink_bytes": sum(
            item.bytes
            for item in assembly.files
            if state["entries"].get(item.target_relative, {}).get("link_mode")
            == "hardlink"
        ),
        "copy_bytes": sum(
            item.bytes
            for item in assembly.files
            if state["entries"].get(item.target_relative, {}).get("link_mode")
            == "copy"
        ),
        "new_files_copied": copied,
        "hardlinks_created": linked,
        "skipped_resumed": skipped,
        "texture_files": assembly.texture_files,
        "override_files": assembly.override_files,
        "container_files": assembly.container_files,
        "extra_files": assembly.extra_files,
        "budget_bytes": assembly.budget_bytes,
        "batch_sha256": assembly.batch_sha256,
        "final_manifest": str(manifest_path),
        "final_manifest_sha256": sha256_file(manifest_path),
        "state": str(state_path),
        "deployment_blockers": assembly.deployment_blockers,
        "resolved_planning_blockers": assembly.resolved_blockers,
        "warnings": assembly.warnings,
        "not_deployment_clearance": True,
    }
    _write_json_atomic(results / "assembly-summary.json", summary)
    _write_json_atomic(results / "assembly-blockers.json", {
        "assembly_blockers": assembly.blockers,
        "deployment_blockers": assembly.deployment_blockers,
        "resolved_planning_blockers": assembly.resolved_blockers,
    })
    return summary


def main(argv: list[str] | None = None) -> int:
    import argparse

    from .texture_batch import load_batch, load_batch_summary

    parser = argparse.ArgumentParser(
        prog="python -m total_overhaul_mobile.packaging.finalize",
        description="Validate or assemble the final local payload",
    )
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--texture-manifest", required=True, type=Path)
    parser.add_argument("--texture-summary", required=True, type=Path)
    parser.add_argument("--texture-staging-root", required=True, type=Path)
    parser.add_argument("--payload-root", required=True, type=Path)
    parser.add_argument("--results-dir", required=True, type=Path)
    parser.add_argument(
        "--extra-file",
        action="append",
        default=[],
        metavar="TARGET=SOURCE",
        help="extra root-relative file, for example Morrowind.ini=<path>",
    )
    parser.add_argument("--budget-gib", type=float, required=True)
    parser.add_argument("--reserve-gib", type=float, default=10.0)
    parser.add_argument("--free-bytes", type=int)
    parser.add_argument("--snapshot-dir", type=Path)
    parser.add_argument("--texture-report", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--fail-after", type=int)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    gi_b = 1024**3
    manifest_path = args.texture_manifest
    if args.snapshot_dir is not None:
        metadata = snapshot_batch(
            args.texture_manifest,
            args.texture_summary,
            args.snapshot_dir,
            report_path=args.texture_report,
        )
        if not args.json:
            print(f"snapshot: {metadata['manifest_snapshot']}")
        manifest_path = Path(metadata["manifest_snapshot"])
        summary_path = Path(metadata["summary_snapshot"])
    else:
        summary_path = args.texture_summary

    plan = StagingPlan.from_json(
        json.loads(args.plan.read_text(encoding="utf-8"))
    )
    batch = load_batch(manifest_path)
    summary = load_batch_summary(summary_path)
    extras: list[tuple[str, str]] = []
    for item in args.extra_file:
        if "=" not in item:
            parser.error(f"--extra-file must be TARGET=SOURCE: {item!r}")
        target, source = item.split("=", 1)
        extras.append((target, source))
    free_bytes = args.free_bytes
    if free_bytes is None:
        probe = args.payload_root
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        free_bytes = shutil.disk_usage(probe).free
    assembly = build_assembly_plan(
        plan,
        batch,
        summary,
        staging_root=args.texture_staging_root,
        extra_files=extras,
        budget_bytes=int(args.budget_gib * gi_b),
        free_bytes=free_bytes,
        reserve_bytes=int(args.reserve_gib * gi_b),
    )
    if args.json:
        print(json.dumps(assembly.to_json(), ensure_ascii=False, indent=2))
    else:
        print(f"assembly_ready: {assembly.assembly_ready}")
        print(f"files: {len(assembly.files)}")
        print(f"logical_bytes: {assembly.logical_bytes}")
        print(f"hardlink_bytes: {assembly.hardlink_bytes}")
        print(f"copy_bytes: {assembly.copy_bytes}")
        print(f"texture_files: {assembly.texture_files}")
        print(f"override_files: {assembly.override_files}")
        print(f"blockers: {len(assembly.blockers)}")
    if not assembly.assembly_ready:
        return 1
    result = assemble_local(
        assembly,
        args.payload_root,
        args.results_dir,
        apply=args.apply,
        fail_after=args.fail_after,
    )
    if not args.json:
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

