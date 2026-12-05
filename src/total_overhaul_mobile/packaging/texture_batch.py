"""Load and validate full-layer texture batch results.

The texture worker emits ``texture-batch-result-1`` rows for every loose texture
row.  Packaging consumes those rows as an immutable result set; it does not
rerun texture planning or resampling.

Decisions are explicit:

* ``copy_exception`` / ``copy_protected`` / ``copy_non_dds`` copy bytes
  unchanged and must declare byte identity;
* ``transform_strip`` is the byte-preserving top-mip strip and must declare
  payload preservation;
* ``transform_override`` is the separately validated atlas resample.  It is
  deliberately not byte-preserving and is marked as an override;
* ``skip_engine`` rows are engine-owned and must never appear in the payload.

Any malformed row, duplicate asset id, duplicate staging path or missing
validation flag is a hard error.  The caller must fail closed.
"""

from __future__ import annotations

import json
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = "texture-batch-result-1"
COPY_DECISIONS = ("copy_exception", "copy_protected", "copy_non_dds")
TRANSFORM_STRIP = "transform_strip"
TRANSFORM_OVERRIDE = "transform_override"
SKIP_ENGINE = "skip_engine"
STAGED_DECISIONS = (*COPY_DECISIONS, TRANSFORM_STRIP, TRANSFORM_OVERRIDE)
ALL_DECISIONS = (*STAGED_DECISIONS, SKIP_ENGINE)


@dataclass(frozen=True)
class TextureBatchResult:
    asset_id: str
    decision: str
    relative_path: str
    source_path: str
    source_layer_id: str
    layer_index: int
    target_layer: str | None
    staging_path: str | None
    source_bytes: int
    output_bytes: int | None
    source_sha256: str | None
    output_sha256: str | None
    validation: dict[str, Any]
    transform: dict[str, Any]
    format: str
    semantic_class: str
    effective: bool | None
    raw: dict[str, Any]

    @property
    def staged(self) -> bool:
        return self.decision in STAGED_DECISIONS

    @property
    def is_override(self) -> bool:
        return self.decision == TRANSFORM_OVERRIDE

    @property
    def is_transform(self) -> bool:
        return self.decision in (TRANSFORM_STRIP, TRANSFORM_OVERRIDE)


@dataclass
class BatchLoad:
    path: Path
    sha256: str = ""
    records: list[TextureBatchResult] = field(default_factory=list)
    by_id: dict[str, TextureBatchResult] = field(default_factory=dict)
    by_staging_path: dict[str, TextureBatchResult] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    source_bytes: int = 0
    output_bytes: int = 0
    saved_bytes: int = 0


def _norm_slashes(value: str) -> str:
    return value.replace("\\", "/")


def _norm_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value))


def _int(row: dict[str, Any], name: str) -> int | None:
    value = row.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _validation(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("validation")
    return dict(value) if isinstance(value, dict) else {}


def _check_row(row: dict[str, Any], line: int) -> tuple[TextureBatchResult | None, list[str]]:
    problems: list[str] = []
    if row.get("schema") != SCHEMA:
        problems.append(f"schema is {row.get('schema')!r}")
    asset_id = row.get("asset_id")
    if not isinstance(asset_id, str) or not asset_id:
        problems.append("asset_id is missing")
        asset_id = ""
    decision = row.get("decision")
    if decision not in ALL_DECISIONS:
        problems.append(f"decision {decision!r} is not known")
    relative_path = row.get("relative_path")
    source_path = row.get("source_path")
    source_layer_id = row.get("source_layer_id")
    for name, value in (
        ("relative_path", relative_path),
        ("source_path", source_path),
        ("source_layer_id", source_layer_id),
    ):
        if not isinstance(value, str) or not value:
            problems.append(f"{name} is missing")
    layer_index = _int(row, "layer_index")
    if layer_index is None:
        problems.append("layer_index is missing or invalid")
    source_bytes = _int(row, "source_bytes")
    if source_bytes is None:
        problems.append("source_bytes is missing or invalid")
    validation = _validation(row)
    target_layer = row.get("target_layer")
    staging_path = row.get("staging_path")
    source_sha = row.get("source_sha256")
    output_sha = row.get("output_sha256")
    output_bytes = _int(row, "output_bytes")

    if decision == SKIP_ENGINE:
        if target_layer is not None or staging_path is not None:
            problems.append("skip_engine row has a target layer or staging path")
        if row.get("layer_assignment") != "engine":
            problems.append("skip_engine row is not marked layer_assignment=engine")
    elif decision in STAGED_DECISIONS:
        if validation.get("source_unchanged") is not True:
            problems.append("validation.source_unchanged is not true")
        if not isinstance(target_layer, str) or not target_layer:
            problems.append("target_layer is missing")
        if not isinstance(staging_path, str) or not staging_path:
            problems.append("staging_path is missing")
        if output_bytes is None:
            problems.append("output_bytes is missing or invalid")
        if not isinstance(source_sha, str) or len(source_sha) != 64:
            problems.append("source_sha256 is missing or invalid")
        if not isinstance(output_sha, str) or len(output_sha) != 64:
            problems.append("output_sha256 is missing or invalid")
        if decision in COPY_DECISIONS:
            if validation.get("byte_identical") is not True:
                problems.append("copy decision lacks byte_identical validation")
            if output_bytes != source_bytes:
                problems.append("copy output_bytes differs from source_bytes")
            if source_sha and output_sha and source_sha.lower() != output_sha.lower():
                problems.append("copy source and output hashes differ")
        elif decision == TRANSFORM_STRIP:
            if validation.get("payload_preserved") is not True:
                problems.append("transform_strip lacks payload_preserved validation")
            if validation.get("output_size_matches_plan") is not True:
                problems.append("transform_strip lacks output_size_matches_plan")
            if validation.get("header_matches_plan") is not True:
                problems.append("transform_strip lacks header_matches_plan")
            for name in ("source_sha256_before", "source_sha256_after"):
                if validation.get(name) != source_sha:
                    problems.append(f"transform_strip {name} does not match source_sha256")
            if validation.get("output_sha256") != output_sha:
                problems.append("transform_strip validation output hash differs")
            if validation.get("output_bytes") not in (None, output_bytes):
                problems.append("transform_strip validation output size differs")
        else:  # transform_override
            transform = row.get("transform")
            if not isinstance(transform, dict):
                problems.append("transform_override has no transform object")
                transform = {}
            if transform.get("method") != "external_aspect_preserving_resize":
                problems.append("override method is not external_aspect_preserving_resize")
            if transform.get("resampling") is not True:
                problems.append("override does not declare resampling")
            if validation.get("byte_identical") is not False:
                problems.append("override must declare byte_identical=false")
            if validation.get("output_size_matches_plan") is not True:
                problems.append("override lacks output_size_matches_plan")
            if validation.get("header_matches_plan") is not True:
                problems.append("override lacks header_matches_plan")
            if not validation.get("visual_review"):
                problems.append("override lacks visual review evidence")
            if not validation.get("decoded_pixel_validation"):
                problems.append("override lacks decoded pixel validation")
            for name in ("output_width", "output_height"):
                value = transform.get(name)
                if not isinstance(value, int) or value <= 0:
                    problems.append(f"override {name} is invalid")
    if problems:
        return None, [f"line {line}: {problem}" for problem in problems]
    return (
        TextureBatchResult(
            asset_id=asset_id,
            decision=str(decision),
            relative_path=str(relative_path),
            source_path=str(source_path),
            source_layer_id=str(source_layer_id),
            layer_index=int(layer_index),
            target_layer=str(target_layer) if target_layer else None,
            staging_path=_norm_slashes(staging_path) if staging_path else None,
            source_bytes=int(source_bytes),
            output_bytes=int(output_bytes) if output_bytes is not None else None,
            source_sha256=source_sha,
            output_sha256=output_sha,
            validation=validation,
            transform=dict(row.get("transform") or {}),
            format=str(row.get("format", "") or ""),
            semantic_class=str(row.get("semantic_class", "") or ""),
            effective=row.get("effective"),
            raw=row,
        ),
        [],
    )


def load_batch(path: str | Path) -> BatchLoad:
    source = Path(path)
    result = BatchLoad(path=source)
    if not source.is_file():
        result.errors.append(f"texture batch manifest does not exist: {source}")
        return result
    counts: dict[str, int] = {decision: 0 for decision in ALL_DECISIONS}
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for line_number, raw in enumerate(stream, start=1):
            digest.update(raw)
            if not raw.strip():
                result.errors.append(f"line {line_number}: blank line")
                continue
            try:
                row = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                result.errors.append(f"line {line_number}: invalid JSON: {exc}")
                continue
            if not isinstance(row, dict):
                result.errors.append(f"line {line_number}: row is not an object")
                continue
            record, problems = _check_row(row, line_number)
            if problems:
                result.errors.extend(problems)
                continue
            assert record is not None
            if record.asset_id in result.by_id:
                result.errors.append(
                    f"line {line_number}: duplicate asset_id {record.asset_id}"
                )
                continue
            result.records.append(record)
            result.by_id[record.asset_id] = record
            counts[record.decision] += 1
            if record.decision == SKIP_ENGINE:
                continue
            assert record.staging_path is not None
            if record.staging_path in result.by_staging_path:
                result.errors.append(
                    f"line {line_number}: duplicate staging_path "
                    f"{record.staging_path!r}"
                )
                continue
            result.by_staging_path[record.staging_path] = record
            result.source_bytes += record.source_bytes
            result.output_bytes += int(record.output_bytes or 0)
            result.saved_bytes += max(
                record.source_bytes - int(record.output_bytes or 0), 0
            )
    result.counts = counts
    result.sha256 = digest.hexdigest()
    return result


def load_batch_summary(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def is_engine_source(source: str) -> bool:
    parts = _norm_slashes(source).lower().split("/")
    for index in range(len(parts) - 1):
        if parts[index] == "resources" and parts[index + 1] in {"vfs", "vfs-mw"}:
            return True
    return False
