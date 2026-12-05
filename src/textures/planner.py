"""Build a read-only texture plan from an inventory manifest and DDS headers.

The plan is a projection, not a conversion.  It selects effective loose DDS
winners, classifies them, protects UI/lookup/unknown/special assets, and
computes conservative 1024/2048 long-side tiers with mip and format retention.
Actual source bytes, real header metadata and an analytical size model are all
kept so estimates are never presented as measured savings.
"""

from __future__ import annotations

import collections
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .headers import DdsError, read_texture_meta
from .manifest import iter_manifest
from .probe import probe_tools
from .sample import SampleCandidate, validate_sample
from .semantics import (
    DEFAULT_CONFIG,
    POLICY_CONDITIONAL,
    POLICY_PROJECT,
    SemanticConfig,
    classify_semantic,
    policy_for,
    protection_reasons,
)
from .sizing import (
    DEFAULT_TIERS,
    projection_for_tier,
    original_runtime_rgba8_bytes,
    original_storage_bytes,
)

OVERSIZED_POLICY_DIMENSION = 4096
ASSUMED_DEVICE_MAX_DIMENSION = 16384
ANOMALOUS_ASPECT_RATIO = 8.0
GIB = 1024**3


@dataclass
class TierProjection:
    tier: int
    width: int
    height: int
    mipmaps: int
    projected_bytes: int
    runtime_rgba8_bytes: int
    decision: str
    requires_validation: bool
    saved_bytes: int

    def as_dict(self) -> dict:
        return {
            "tier": self.tier,
            "width": self.width,
            "height": self.height,
            "mipmaps": self.mipmaps,
            "projected_bytes": self.projected_bytes,
            "runtime_rgba8_bytes": self.runtime_rgba8_bytes,
            "decision": self.decision,
            "requires_validation": self.requires_validation,
            "saved_bytes": self.saved_bytes,
        }


@dataclass
class PlanRow:
    asset_id: str
    relative_path: str
    source_path: str
    actual_bytes: int
    is_dds: bool
    in_archive: bool
    semantic_class: str
    policy: str
    protected: bool
    protect_reasons: list[str]
    format_label: str | None = None
    width: int | None = None
    height: int | None = None
    depth: int | None = None
    mipmaps: int | None = None
    alpha_capable: bool = False
    cubemap: bool = False
    volume: bool = False
    array_size: int = 1
    oversized: bool = False
    exceeds_assumed_limit: bool = False
    anomalous_aspect: bool = False
    model_original_bytes: int | None = None
    model_delta_bytes: int | None = None
    original_runtime_rgba8_bytes: int = 0
    error: str | None = None
    tiers: dict[int, TierProjection] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "asset_id": self.asset_id,
            "relative_path": self.relative_path,
            "source_path": self.source_path,
            "actual_bytes": self.actual_bytes,
            "is_dds": self.is_dds,
            "in_archive": self.in_archive,
            "semantic_class": self.semantic_class,
            "policy": self.policy,
            "protected": self.protected,
            "protect_reasons": self.protect_reasons,
            "format": self.format_label,
            "width": self.width,
            "height": self.height,
            "depth": self.depth,
            "mipmaps": self.mipmaps,
            "alpha_capable": self.alpha_capable,
            "cubemap": self.cubemap,
            "volume": self.volume,
            "array_size": self.array_size,
            "oversized": self.oversized,
            "exceeds_assumed_limit": self.exceeds_assumed_limit,
            "anomalous_aspect": self.anomalous_aspect,
            "model_original_bytes": self.model_original_bytes,
            "model_delta_bytes": self.model_delta_bytes,
            "original_runtime_rgba8_bytes": self.original_runtime_rgba8_bytes,
            "error": self.error,
            "tiers": {str(tier): value.as_dict() for tier, value in self.tiers.items()},
        }


@dataclass
class PlanResult:
    rows: list[PlanRow]
    summary: dict
    blockers: list[dict]
    warnings: list[str]
    tools: dict
    sample: dict | None = None


def _empty_class_bucket() -> dict:
    return {
        "files": 0,
        "original_bytes": 0,
        "projected_bytes": 0,
        "saved_bytes": 0,
        "runtime_original_bytes": 0,
        "runtime_projected_bytes": 0,
        "project_files": 0,
        "conditional_files": 0,
        "protected_files": 0,
        "proposed_files": 0,
    }


def _aggregate(rows: Iterable[PlanRow], tier: int) -> dict:
    by_class: dict[str, dict] = {}
    formats: dict[str, dict] = {}
    totals = {
        "files": 0,
        "original_bytes": 0,
        "projected_bytes": 0,
        "saved_bytes": 0,
        "runtime_original_bytes": 0,
        "runtime_projected_bytes": 0,
        "proposed_files": 0,
        "conservative_projected_bytes": 0,
        "conservative_saved_bytes": 0,
        "conservative_proposed_files": 0,
    }
    for row in rows:
        if not row.is_dds or row.error or tier not in row.tiers:
            continue
        projection = row.tiers[tier]
        bucket = by_class.setdefault(row.semantic_class, _empty_class_bucket())
        fmt = formats.setdefault(row.format_label or "UNKNOWN", {"files": 0, "original_bytes": 0, "projected_bytes": 0})
        bucket["files"] += 1
        bucket["original_bytes"] += row.actual_bytes
        bucket["projected_bytes"] += projection.projected_bytes
        bucket["saved_bytes"] += projection.saved_bytes
        bucket["runtime_original_bytes"] += row.original_runtime_rgba8_bytes
        bucket["runtime_projected_bytes"] += projection.runtime_rgba8_bytes
        if row.policy == POLICY_PROJECT:
            bucket["project_files"] += 1
        elif row.policy == POLICY_CONDITIONAL:
            bucket["conditional_files"] += 1
        else:
            bucket["protected_files"] += 1
        if projection.decision == "propose_resize":
            bucket["proposed_files"] += 1

        fmt["files"] += 1
        fmt["original_bytes"] += row.actual_bytes
        fmt["projected_bytes"] += projection.projected_bytes

        totals["files"] += 1
        totals["original_bytes"] += row.actual_bytes
        totals["projected_bytes"] += projection.projected_bytes
        totals["saved_bytes"] += projection.saved_bytes
        totals["runtime_original_bytes"] += row.original_runtime_rgba8_bytes
        totals["runtime_projected_bytes"] += projection.runtime_rgba8_bytes
        if projection.decision == "propose_resize":
            totals["proposed_files"] += 1
        conservative = projection.projected_bytes if row.policy == POLICY_PROJECT else row.actual_bytes
        totals["conservative_projected_bytes"] += conservative
        totals["conservative_saved_bytes"] += max(row.actual_bytes - conservative, 0)
        if projection.decision == "propose_resize" and row.policy == POLICY_PROJECT:
            totals["conservative_proposed_files"] += 1

    for bucket in by_class.values():
        bucket["policy"] = _dominant_policy(bucket)
    totals["conservative_saved_bytes"] = max(
        totals["original_bytes"] - totals["conservative_projected_bytes"], 0
    )
    return {
        "tier": tier,
        "totals": totals,
        "by_class": by_class,
        "by_format": formats,
    }


def _dominant_policy(bucket: dict) -> str:
    """Label the dominant policy in an aggregate class bucket."""

    if bucket["project_files"] and not bucket["conditional_files"] and not bucket["protected_files"]:
        return POLICY_PROJECT
    if bucket["conditional_files"]:
        return POLICY_CONDITIONAL
    if bucket["protected_files"]:
        return "protect"
    return POLICY_PROJECT


def build_plan(
    manifest_path: Path,
    *,
    tiers: Iterable[int] = DEFAULT_TIERS,
    config: SemanticConfig = DEFAULT_CONFIG,
    sample_staging: Path | None = None,
    sample_max_files: int = 8,
    sample_max_bytes: int = 32 * 1024 * 1024,
) -> PlanResult:
    tiers = tuple(sorted({int(tier) for tier in tiers}))
    if not tiers or any(tier <= 0 for tier in tiers):
        raise ValueError("tiers must be positive integers")

    rows: list[PlanRow] = []
    blockers: list[dict] = []
    warnings: list[str] = []
    archive_texture_bytes = 0
    archive_texture_files = 0
    archive_extensions: collections.Counter[str] = collections.Counter()
    non_dds_bytes = 0
    non_dds_files = 0
    non_dds_extensions: collections.Counter[str] = collections.Counter()
    dds_files = 0
    dds_bytes = 0
    effective_payload_bytes = 0
    effective_archive_container_bytes = 0
    sample_candidates: list[SampleCandidate] = []

    for source in iter_manifest(manifest_path):
        if source.get("effective") is True:
            source_bytes = int(source.get("bytes", 0))
            if source.get("kind") == "archive":
                effective_archive_container_bytes += source_bytes
            else:
                effective_payload_bytes += source_bytes
        if source.get("kind") != "texture" or source.get("effective") is not True:
            continue
        relative_path = str(source.get("relative_path", ""))
        asset_id = str(source.get("asset_id", ""))
        source_path = str(source.get("source_path", ""))
        actual_bytes = int(source.get("bytes", 0))
        extension = relative_path.replace("\\", "/").rsplit(".", 1)[-1].lower()
        in_archive = source.get("container_id") is not None

        if in_archive:
            archive_texture_files += 1
            archive_texture_bytes += actual_bytes
            archive_extensions[extension] += 1
            semantic = classify_semantic(relative_path, None, config)
            rows.append(
                PlanRow(
                    asset_id=asset_id,
                    relative_path=relative_path,
                    source_path=source_path,
                    actual_bytes=actual_bytes,
                    is_dds=extension == "dds",
                    in_archive=True,
                    semantic_class=semantic,
                    policy="protect",
                    protected=True,
                    protect_reasons=["archive_member_whole_archive"],
                )
            )
            continue

        if extension != "dds":
            non_dds_files += 1
            non_dds_bytes += actual_bytes
            non_dds_extensions[extension] += 1
            semantic = classify_semantic(relative_path, None, config)
            rows.append(
                PlanRow(
                    asset_id=asset_id,
                    relative_path=relative_path,
                    source_path=source_path,
                    actual_bytes=actual_bytes,
                    is_dds=False,
                    in_archive=False,
                    semantic_class=semantic,
                    policy="protect",
                    protected=True,
                    protect_reasons=["non_dds_texture"],
                )
            )
            continue

        dds_files += 1
        dds_bytes += actual_bytes
        semantic = classify_semantic(relative_path, None, config)
        try:
            meta = read_texture_meta(Path(source_path))
        except (DdsError, OSError) as exc:
            rows.append(
                PlanRow(
                    asset_id=asset_id,
                    relative_path=relative_path,
                    source_path=source_path,
                    actual_bytes=actual_bytes,
                    is_dds=True,
                    in_archive=False,
                    semantic_class=semantic,
                    policy="protect",
                    protected=True,
                    protect_reasons=["texture_parse_error"],
                    error=str(exc),
                )
            )
            blockers.append(
                {
                    "code": "texture_parse_error",
                    "detail": f"{relative_path}: {exc}",
                }
            )
            continue

        semantic = classify_semantic(relative_path, meta, config)
        policy = policy_for(semantic)
        reasons = protection_reasons(relative_path, meta, semantic, is_dds=True, config=config)
        protected = bool(reasons)
        model_original = original_storage_bytes(meta)
        model_delta = None if model_original is None else actual_bytes - model_original
        original_runtime = original_runtime_rgba8_bytes(meta)
        aspect = max(meta.width, meta.height) / max(1, min(meta.width, meta.height))
        oversized = meta.max_dimension > OVERSIZED_POLICY_DIMENSION
        exceeds_limit = meta.max_dimension > ASSUMED_DEVICE_MAX_DIMENSION
        anomalous_aspect = aspect > ANOMALOUS_ASPECT_RATIO

        row = PlanRow(
            asset_id=asset_id,
            relative_path=relative_path,
            source_path=source_path,
            actual_bytes=actual_bytes,
            is_dds=True,
            in_archive=False,
            semantic_class=semantic,
            policy=policy,
            protected=protected,
            protect_reasons=reasons,
            format_label=meta.format_label,
            width=meta.width,
            height=meta.height,
            depth=meta.depth,
            mipmaps=meta.mipmaps,
            alpha_capable=meta.alpha_capable,
            cubemap=meta.cubemap,
            volume=meta.volume,
            array_size=meta.array_size,
            oversized=oversized,
            exceeds_assumed_limit=exceeds_limit,
            anomalous_aspect=anomalous_aspect,
            model_original_bytes=model_original,
            model_delta_bytes=model_delta,
            original_runtime_rgba8_bytes=original_runtime,
        )

        for tier in tiers:
            projection = projection_for_tier(meta, tier)
            if protected:
                projected_bytes = actual_bytes
                runtime = original_runtime
                decision = "protected_keep"
                requires_validation = False
            elif projection.storage_bytes is None:
                projected_bytes = actual_bytes
                runtime = original_runtime
                decision = "unsupported_keep"
                requires_validation = False
            elif not projection.resized:
                projected_bytes = actual_bytes
                runtime = original_runtime
                decision = "noop_within_tier"
                requires_validation = False
            elif projection.storage_bytes >= actual_bytes:
                projected_bytes = actual_bytes
                runtime = original_runtime
                decision = "noop_no_savings"
                requires_validation = False
            else:
                projected_bytes = projection.storage_bytes
                runtime = projection.runtime_rgba8_bytes
                decision = "propose_resize"
                requires_validation = policy == POLICY_CONDITIONAL
            row.tiers[tier] = TierProjection(
                tier=tier,
                width=projection.width,
                height=projection.height,
                mipmaps=projection.mipmaps,
                projected_bytes=projected_bytes,
                runtime_rgba8_bytes=runtime,
                decision=decision,
                requires_validation=requires_validation,
                saved_bytes=max(actual_bytes - projected_bytes, 0),
            )

        if not protected and policy != "protect":
            sample_candidates.append(
                SampleCandidate(
                    asset_id=asset_id,
                    relative_path=relative_path,
                    source_path=Path(source_path),
                    bytes=actual_bytes,
                    format_label=meta.format_label,
                    semantic_class=semantic,
                )
            )
        if exceeds_limit:
            blockers.append(
                {
                    "code": "exceeds_assumed_device_max",
                    "detail": (
                        f"{relative_path}: {meta.width}x{meta.height} exceeds the assumed "
                        f"{ASSUMED_DEVICE_MAX_DIMENSION}px Adreno limit; resize or prove the real limit"
                    ),
                }
            )
        if meta.volume and meta.depth > 1:
            blockers.append(
                {
                    "code": "volume_texture",
                    "detail": (
                        f"{relative_path}: volume {meta.width}x{meta.height}x{meta.depth}; "
                        "kept whole pending target validation"
                    ),
                }
            )
        rows.append(row)

    sample_candidates.sort(key=lambda item: (item.format_label, item.semantic_class, -item.bytes, item.relative_path))
    sample_result = None
    if sample_staging is not None:
        sample_result = validate_sample(
            sample_candidates,
            sample_staging,
            max_files=sample_max_files,
            max_bytes=sample_max_bytes,
        )

    tiers_summary = {str(tier): _aggregate(rows, tier) for tier in tiers}
    model_checks = _model_check(rows)
    oversized = sorted(
        (row for row in rows if row.is_dds and row.oversized and not row.error),
        key=lambda row: (-row.actual_bytes, row.relative_path),
    )
    volumes = [
        row for row in rows if row.is_dds and row.volume and not row.error
    ]

    if archive_texture_files:
        warnings.append(
            f"{archive_texture_files} effective texture members live inside whole archives; "
            "v1 does not repack archives, so they are excluded from projections"
        )
    if non_dds_files:
        warnings.append(
            f"{non_dds_files} effective non-DDS textures are protected and excluded from DDS projections"
        )
    warnings.append(
        "Effectiveness is path-level from the inventory; plugin reference scanning was not performed, "
        "so projections are upper bounds on runtime-reachable textures"
    )
    warnings.append(
        "Projected bytes are analytical estimates, not measured encoder output; no source asset was transformed"
    )
    warnings.append(
        "BC1/BC2/BC3 retention is provisional until target device formats and GL4ES behavior are approved"
    )
    warnings.append(
        "Runtime RGBA8 footprint assumes GL4ES expands compressed textures and avoids 16-bit uploads; "
        "it is a full-residency estimate, not a measured device memory ceiling"
    )

    summary = {
        "schema": "texture-plan-1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "manifest": str(manifest_path),
        "tiers": list(tiers),
        "config": config.to_dict(),
        "coverage": {
            "effective_texture_rows": len(rows),
            "loose_dds_files": dds_files,
            "loose_dds_bytes": dds_bytes,
            "archive_texture_files": archive_texture_files,
            "archive_texture_bytes": archive_texture_bytes,
            "archive_textures_by_extension": dict(archive_extensions),
            "non_dds_files": non_dds_files,
            "non_dds_bytes": non_dds_bytes,
            "non_dds_by_extension": dict(non_dds_extensions),
        },
        "projections": tiers_summary,
        "budget_context": {
            "inventory_effective_payload_bytes": effective_payload_bytes,
            "effective_archive_container_bytes_excluded": effective_archive_container_bytes,
            "loose_dds_winner_bytes": dds_bytes,
            "protected_texture_bytes": archive_texture_bytes + non_dds_bytes,
            "projected_effective_payload_bytes": {
                str(tier): effective_payload_bytes
                - dds_bytes
                + tiers_summary[str(tier)]["totals"]["projected_bytes"]
                for tier in tiers
            },
            "conservative_effective_payload_bytes": {
                str(tier): effective_payload_bytes
                - dds_bytes
                + tiers_summary[str(tier)]["totals"]["conservative_projected_bytes"]
                for tier in tiers
            },
            "planning_target_min_bytes": 40 * GIB,
            "planning_target_max_bytes": 50 * GIB,
            "hard_cap_note": (
                "Hard cap is measured free space minus the deployment reserve; "
                "free space must be re-read immediately before packaging/deployment."
            ),
            "estimate_only": True,
        },
        "size_model_check": model_checks,
        "oversized": {
            "policy_threshold": OVERSIZED_POLICY_DIMENSION,
            "files": len(oversized),
            "bytes": sum(row.actual_bytes for row in oversized),
            "exceeding_assumed_device_limit": [
                {
                    "relative_path": row.relative_path,
                    "width": row.width,
                    "height": row.height,
                    "format": row.format_label,
                    "bytes": row.actual_bytes,
                }
                for row in oversized
                if row.exceeds_assumed_limit
            ],
            "top": [
                {
                    "relative_path": row.relative_path,
                    "width": row.width,
                    "height": row.height,
                    "format": row.format_label,
                    "bytes": row.actual_bytes,
                    "semantic_class": row.semantic_class,
                    "protected": row.protected,
                }
                for row in oversized[:50]
            ],
        },
        "volumes": [
            {
                "relative_path": row.relative_path,
                "width": row.width,
                "height": row.height,
                "depth": row.depth,
                "format": row.format_label,
                "bytes": row.actual_bytes,
            }
            for row in volumes
        ],
        "alpha_capable_files": sum(1 for row in rows if row.is_dds and row.alpha_capable),
        "blockers": blockers,
        "warnings": warnings,
        "sample_validation": sample_result,
        "tool_probe": probe_tools(),
    }

    return PlanResult(
        rows=rows,
        summary=summary,
        blockers=blockers,
        warnings=warnings,
        tools=summary["tool_probe"],
        sample=sample_result,
    )


def _model_check(rows: Iterable[PlanRow]) -> dict:
    parsed = [row for row in rows if row.is_dds and not row.error and row.model_original_bytes is not None]
    exact = 0
    larger = 0
    smaller = 0
    mismatches: list[dict] = []
    max_abs_delta = 0
    for row in parsed:
        delta = row.model_delta_bytes or 0
        if delta == 0:
            exact += 1
        elif delta > 0:
            larger += 1
        else:
            smaller += 1
        max_abs_delta = max(max_abs_delta, abs(delta))
        if delta != 0:
            mismatches.append(
                {
                    "relative_path": row.relative_path,
                    "actual_bytes": row.actual_bytes,
                    "model_bytes": row.model_original_bytes,
                    "delta_bytes": delta,
                    "width": row.width,
                    "height": row.height,
                    "depth": row.depth,
                    "mipmaps": row.mipmaps,
                    "format": row.format_label,
                }
            )
    mismatches.sort(key=lambda item: -abs(item["delta_bytes"]))
    return {
        "parsed_files": len(parsed),
        "exact": exact,
        "exact_ratio": (exact / len(parsed)) if parsed else None,
        "actual_larger": larger,
        "actual_smaller": smaller,
        "max_abs_delta_bytes": max_abs_delta,
        "tolerance_bytes": 0,
        "top_mismatches": mismatches[:10],
    }


def write_outputs(result: PlanResult, results_dir: Path) -> dict:
    results_dir.mkdir(parents=True, exist_ok=True)
    plan_path = results_dir / "texture-plan.jsonl"
    with plan_path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in result.rows:
            stream.write(json.dumps(row.as_dict(), ensure_ascii=False) + "\n")
    summary_path = results_dir / "texture-summary.json"
    summary_path.write_text(json.dumps(result.summary, indent=2, ensure_ascii=False), encoding="utf-8")
    from .report import render_report

    report_path = results_dir / "texture-report.md"
    report_path.write_text(render_report(result, results_dir=results_dir), encoding="utf-8")
    return {
        "plan": str(plan_path),
        "plan_rows": len(result.rows),
        "summary": str(summary_path),
        "report": str(report_path),
    }
