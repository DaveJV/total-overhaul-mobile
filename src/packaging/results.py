"""Validate and apply worker transform-result records.

Packaging consumes per-worker result manifests keyed by ``asset_id``; it never
imports a worker's internal planner.  A result is accepted only when all of the
following hold:

* the schema is a known worker result contract;
* the asset id names one loose, non-archive manifest row;
* the declared source path, byte size and SHA-256 agree with that row and with
  the file on disk;
* the output path resolves inside the explicit transform stage root;
* the output file size and SHA-256 match the declared values;
* any declared validation flags are true.

Rejected records are blockers.  Packaging never silently falls back to the
original source for a transform that a worker proposed but failed to validate.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .hashing import sha256_file
from .manifest import ManifestDataset
from .model import StagingPlan
from .safepaths import UnsafePath, resolve_under

RESULT_SCHEMAS = ("texture-transform-result-1",)
REQUIRED_FLAGS = (
    "payload_preserved",
    "source_unchanged",
    "output_size_matches_plan",
    "header_matches_plan",
    "semantic_class_preserved",
    "alpha_capable_preserved",
)


@dataclass(frozen=True)
class TransformResult:
    asset_id: str
    source_path: str
    source_bytes: int
    source_sha256: str
    output_path: str
    output_bytes: int
    output_sha256: str
    decision: str
    validation: dict[str, Any]
    relative_path: str = ""
    schema: str = ""


@dataclass
class ResultLoad:
    path: Path
    records: dict[str, TransformResult] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    duplicate_ids: list[str] = field(default_factory=list)
    row_count: int = 0


def _int_field(row: dict[str, Any], name: str) -> int | None:
    value = row.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0:
        return None
    return value


def load_transform_results(path: str | Path) -> ResultLoad:
    source = Path(path)
    result = ResultLoad(path=source)
    if not source.is_file():
        result.errors.append(f"transform results file does not exist: {source}")
        return result
    with source.open("r", encoding="utf-8") as stream:
        for line_number, raw in enumerate(stream, start=1):
            if not raw.strip():
                result.errors.append(f"line {line_number}: blank line")
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                result.errors.append(f"line {line_number}: invalid JSON: {exc}")
                continue
            if not isinstance(row, dict):
                result.errors.append(f"line {line_number}: row is not an object")
                continue
            result.row_count += 1
            schema = str(row.get("schema", ""))
            if schema not in RESULT_SCHEMAS:
                result.errors.append(
                    f"line {line_number}: unsupported result schema {schema!r}"
                )
                continue
            asset_id = row.get("asset_id")
            if not isinstance(asset_id, str) or not asset_id:
                result.errors.append(f"line {line_number}: missing asset_id")
                continue
            if asset_id in result.records:
                result.duplicate_ids.append(asset_id)
                result.records.pop(asset_id, None)
                result.errors.append(
                    f"line {line_number}: duplicate result for asset {asset_id}"
                )
                continue
            text_fields = {
                "source_path": row.get("source_path"),
                "source_sha256": row.get("source_sha256"),
                "output_path": row.get("output_path"),
                "output_sha256": row.get("output_sha256"),
                "decision": row.get("decision"),
            }
            problems = [
                name
                for name, value in text_fields.items()
                if not isinstance(value, str) or not value
            ]
            if problems:
                result.errors.append(
                    f"line {line_number}: missing or invalid "
                    f"{', '.join(sorted(problems))}"
                )
                continue
            source_bytes = _int_field(row, "source_bytes")
            output_bytes = _int_field(row, "output_bytes")
            if source_bytes is None or output_bytes is None:
                result.errors.append(
                    f"line {line_number}: source_bytes and output_bytes must be "
                    "non-negative integers"
                )
                continue
            validation = row.get("validation")
            if not isinstance(validation, dict):
                validation = {}
            result.records[asset_id] = TransformResult(
                asset_id=asset_id,
                source_path=text_fields["source_path"],
                source_bytes=source_bytes,
                source_sha256=text_fields["source_sha256"],
                output_path=text_fields["output_path"],
                output_bytes=output_bytes,
                output_sha256=text_fields["output_sha256"],
                decision=text_fields["decision"],
                validation=dict(validation),
                relative_path=str(row.get("relative_path", "") or ""),
                schema=schema,
            )
    return result


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _resolve_output(root: Path, declaration: str) -> Path:
    candidate = Path(declaration)
    absolute = candidate.is_absolute() or (
        len(declaration) >= 2 and declaration[1] == ":"
    )
    if absolute:
        resolved = candidate.resolve()
        base = root.resolve()
        if resolved != base and base not in resolved.parents:
            raise UnsafePath(
                f"result output {declaration!r} is outside the transform stage "
                f"root {str(base)!r}"
            )
        return resolved
    return resolve_under(root, declaration)


def apply_transform_results(
    dataset: ManifestDataset,
    results: ResultLoad,
    plan: StagingPlan,
    *,
    transform_root: str | Path,
    verify_source_hashes: bool = True,
    verify_output_hashes: bool = True,
) -> dict[str, Any]:
    """Overlay validated result rows onto the in-memory manifest.

    The manifest file itself is never rewritten.  The returned summary is
    diagnostic and is also stored on the plan.
    """
    root = Path(transform_root).expanduser()
    summary: dict[str, Any] = {
        "path": str(results.path),
        "rows_read": results.row_count,
        "accepted": 0,
        "rejected": 0,
        "applied_bytes": 0,
        "source_bytes": 0,
        "outputs": {},
        "transform_root": str(root.resolve()),
        "verify_source_hashes": verify_source_hashes,
        "verify_output_hashes": verify_output_hashes,
    }
    for error in results.errors:
        plan.add_blocker("transform_result_invalid", error)
        summary["rejected"] += 1
    if results.errors and not results.records:
        return summary

    outputs: dict[str, str] = {}
    for asset_id, item in results.records.items():
        record = dataset.by_asset_id.get(asset_id)
        if record is None:
            plan.add_blocker(
                "transform_result_unknown_asset",
                f"result asset {asset_id} is not present in the manifest",
            )
            summary["rejected"] += 1
            continue
        if record.is_member or record.is_container:
            plan.add_blocker(
                "transform_result_not_loose",
                (
                    f"result asset {record.relative_path!r} is an archive "
                    "container or member; whole-archive preservation refuses it"
                ),
                [record.relative_path],
            )
            summary["rejected"] += 1
            continue
        if item.decision != "transform":
            plan.add_blocker(
                "transform_result_decision_invalid",
                (
                    f"result asset {record.relative_path!r} declares decision "
                    f"{item.decision!r}; expected 'transform'"
                ),
                [record.relative_path],
            )
            summary["rejected"] += 1
            continue
        if _norm(item.source_path) != _norm(record.source_path):
            plan.add_blocker(
                "transform_result_source_mismatch",
                (
                    f"result asset {record.relative_path!r} names source "
                    f"{item.source_path!r}, manifest says {record.source_path!r}"
                ),
                [record.source_path],
            )
            summary["rejected"] += 1
            continue
        if item.source_bytes != record.bytes:
            plan.add_blocker(
                "transform_result_source_size_mismatch",
                (
                    f"result asset {record.relative_path!r} source size "
                    f"{item.source_bytes} != manifest {record.bytes}"
                ),
                [record.source_path],
            )
            summary["rejected"] += 1
            continue
        if record.sha256 and record.sha256.lower() != item.source_sha256.lower():
            plan.add_blocker(
                "transform_result_source_hash_mismatch",
                (
                    f"result asset {record.relative_path!r} source hash differs "
                    "from the manifest"
                ),
                [record.source_path],
            )
            summary["rejected"] += 1
            continue
        failed_flags = [
            flag
            for flag in REQUIRED_FLAGS
            if item.validation.get(flag) is not None
            and item.validation.get(flag) is not True
        ]
        if failed_flags:
            plan.add_blocker(
                "transform_result_validation_failed",
                (
                    f"result asset {record.relative_path!r} did not pass "
                    f"{', '.join(failed_flags)}"
                ),
                [record.relative_path],
            )
            summary["rejected"] += 1
            continue

        try:
            output = _resolve_output(root, item.output_path)
        except (UnsafePath, OSError) as exc:
            plan.add_blocker(
                "transform_result_output_escape",
                f"result asset {record.relative_path!r}: {exc}",
                [item.output_path],
            )
            summary["rejected"] += 1
            continue
        if not output.is_file():
            plan.add_blocker(
                "transform_result_output_missing",
                f"result asset {record.relative_path!r} output is missing: {output}",
                [str(output)],
            )
            summary["rejected"] += 1
            continue
        if output.stat().st_size != item.output_bytes:
            plan.add_blocker(
                "transform_result_output_size_mismatch",
                (
                    f"result asset {record.relative_path!r} output is "
                    f"{output.stat().st_size} bytes, declared {item.output_bytes}"
                ),
                [str(output)],
            )
            summary["rejected"] += 1
            continue
        if verify_output_hashes:
            computed = sha256_file(output)
            if computed.lower() != item.output_sha256.lower():
                plan.add_blocker(
                    "transform_result_output_hash_mismatch",
                    f"result asset {record.relative_path!r} output hash mismatch",
                    [str(output)],
                )
                summary["rejected"] += 1
                continue
        try:
            if os.path.samefile(output, Path(item.source_path)):
                plan.add_blocker(
                    "transform_result_output_is_source",
                    (
                        f"result asset {record.relative_path!r} output is the "
                        "source file; sources must stay immutable"
                    ),
                    [str(output)],
                )
                summary["rejected"] += 1
                continue
        except OSError:
            pass
        if verify_source_hashes:
            try:
                source_hash = sha256_file(item.source_path)
            except OSError as exc:
                plan.add_blocker(
                    "transform_result_source_unreadable",
                    f"result asset {record.relative_path!r}: {exc}",
                    [item.source_path],
                )
                summary["rejected"] += 1
                continue
            if source_hash.lower() != item.source_sha256.lower():
                plan.add_blocker(
                    "transform_result_source_hash_mismatch",
                    (
                        f"result asset {record.relative_path!r} source file hash "
                        "does not match the result record"
                    ),
                    [item.source_path],
                )
                summary["rejected"] += 1
                continue

        relative_output = output.relative_to(root.resolve()).as_posix()
        if relative_output in outputs:
            plan.add_blocker(
                "transform_result_output_collision",
                (
                    f"result asset {record.relative_path!r} output {relative_output!r} "
                    f"is also claimed by {outputs[relative_output]!r}"
                ),
                [relative_output],
            )
            summary["rejected"] += 1
            continue
        outputs[relative_output] = asset_id
        record.row["decision"] = "transform"
        record.row["output_path"] = relative_output
        record.row["output_bytes"] = item.output_bytes
        record.row["output_sha256"] = item.output_sha256
        summary["accepted"] += 1
        summary["applied_bytes"] += item.output_bytes
        summary["source_bytes"] += item.source_bytes
        summary.setdefault("accepted_assets", []).append(asset_id)
    summary["outputs"] = outputs
    return summary
