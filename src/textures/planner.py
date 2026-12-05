"""Build a read-only 1024 texture plan using byte-preserving top-mip stripping.

The plan is a projection, not a bulk conversion.  It selects effective loose
DDS winners, classifies them, protects UI/lookup/special assets, validates each
candidate's complete header and mip payload geometry, and computes:

* a conservative projection that transforms only diffuse/detail/glow classes,
* a conditional projection that also transforms normal/specular/height/alpha/
  material classes when their payload bytes survive exactly,
* accurate keeps for no-mip, malformed, oversized, unsupported and protected
  assets, including the previously optimistic no-mip exceptions.

No pixels are resampled.  Actual outputs are limited to a small, explicitly
staged sample that is re-read and hash-verified.
"""

from __future__ import annotations

import collections
import json
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable

from .headers import DdsError, read_texture_meta
from .manifest import iter_manifest
from .probe import probe_tools
from .sample import SampleCandidate, emit_transform_samples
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
    original_runtime_rgba8_bytes,
    original_storage_bytes,
    rgba8_chain_bytes,
)
from .strip import DEFAULT_ASPECT_LIMIT, StripPlan, analyze_top_mip_strip

OVERSIZED_POLICY_DIMENSION = 4096
ASSUMED_DEVICE_MAX_DIMENSION = 16384
ANOMALOUS_ASPECT_RATIO = DEFAULT_ASPECT_LIMIT
GIB = 1024**3

BLOCKER_CODES = {
    "no_mipmaps": "no_mip_oversized",
    "insufficient_mipmaps": "insufficient_mips_for_tier",
    "anomalous_aspect": "anomalous_aspect_protected",
    "payload_geometry_mismatch": "payload_geometry_mismatch",
    "unsupported_format": "unsupported_strip_format",
    "unsupported_bit_count": "unsupported_strip_format",
    "unsupported_container": "unsupported_container",
    "invalid_flags": "invalid_header_flags",
    "manifest_size_mismatch": "manifest_size_mismatch",
    "too_small": "texture_parse_error",
    "bad_magic": "texture_parse_error",
    "bad_header_size": "texture_parse_error",
    "bad_pixel_format": "texture_parse_error",
    "zero_dimension": "texture_parse_error",
}


@dataclass
class TierProjection:
    tier: int
    eligible: bool
    reason: str | None
    detail: str | None
    width: int | None
    height: int | None
    mipmaps: int | None
    dropped_levels: int
    payload_offset: int | None
    payload_bytes: int | None
    projected_bytes: int
    runtime_rgba8_bytes: int
    decision: str
    requires_validation: bool
    saved_bytes: int

    def as_dict(self) -> dict:
        return {
            "tier": self.tier,
            "eligible": self.eligible,
            "reason": self.reason,
            "detail": self.detail,
            "width": self.width,
            "height": self.height,
            "mipmaps": self.mipmaps,
            "dropped_levels": self.dropped_levels,
            "payload_offset": self.payload_offset,
            "payload_bytes": self.payload_bytes,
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
    source_layer_id: str | None
    layer_index: int | None
    actual_bytes: int
    is_dds: bool
    in_archive: bool
    semantic_class: str
    policy: str
    protected: bool
    protect_reasons: list[str]
    format_label: str | None = None
    family: str | None = None
    width: int | None = None
    height: int | None = None
    depth: int | None = None
    mipmaps: int | None = None
    alpha_capable: bool = False
    cubemap: bool = False
    volume: bool = False
    array_size: int = 1
    header_bytes: int | None = None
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
            "source_layer_id": self.source_layer_id,
            "layer_index": self.layer_index,
            "actual_bytes": self.actual_bytes,
            "is_dds": self.is_dds,
            "in_archive": self.in_archive,
            "semantic_class": self.semantic_class,
            "policy": self.policy,
            "protected": self.protected,
            "protect_reasons": self.protect_reasons,
            "format": self.format_label,
            "family": self.family,
            "width": self.width,
            "height": self.height,
            "depth": self.depth,
            "mipmaps": self.mipmaps,
            "alpha_capable": self.alpha_capable,
            "cubemap": self.cubemap,
            "volume": self.volume,
            "array_size": self.array_size,
            "header_bytes": self.header_bytes,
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
        "proposed_files": 0,
        "project_files": 0,
        "conditional_files": 0,
        "protected_files": 0,
    }


def _aggregate(rows: Iterable[PlanRow], tier: int, *, include_conditional: bool) -> dict:
    """Aggregate one projection view.

    ``include_conditional=True`` is the conditional projection; ``False`` is
    the conservative projection that transforms only project-policy classes.
    """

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
        "project_files": 0,
        "conditional_files": 0,
        "protected_files": 0,
    }
    for row in rows:
        if not row.is_dds or row.error or tier not in row.tiers:
            continue
        projection = row.tiers[tier]
        transforms = row.policy == POLICY_PROJECT or (
            include_conditional and row.policy == POLICY_CONDITIONAL
        )
        use_strip = transforms and projection.decision == "propose_strip"
        projected_bytes = projection.projected_bytes if use_strip else row.actual_bytes
        runtime = projection.runtime_rgba8_bytes if use_strip else row.original_runtime_rgba8_bytes
        saved = max(row.actual_bytes - projected_bytes, 0)

        bucket = by_class.setdefault(row.semantic_class, _empty_class_bucket())
        fmt = formats.setdefault(
            row.format_label or "UNKNOWN",
            {"files": 0, "original_bytes": 0, "projected_bytes": 0, "saved_bytes": 0},
        )
        for target in (bucket, totals):
            target["files"] += 1
            target["original_bytes"] += row.actual_bytes
            target["projected_bytes"] += projected_bytes
            target["saved_bytes"] += saved
            target["runtime_original_bytes"] += row.original_runtime_rgba8_bytes
            target["runtime_projected_bytes"] += runtime
            if use_strip:
                target["proposed_files"] += 1
        for target in (bucket, totals):
            if row.policy == POLICY_PROJECT:
                target["project_files"] += 1
            elif row.policy == POLICY_CONDITIONAL:
                target["conditional_files"] += 1
            else:
                target["protected_files"] += 1
        fmt["files"] += 1
        fmt["original_bytes"] += row.actual_bytes
        fmt["projected_bytes"] += projected_bytes
        fmt["saved_bytes"] += saved

    for semantic, bucket in by_class.items():
        bucket["policy"] = policy_for(semantic)
    return {"totals": totals, "by_class": by_class, "by_format": formats}


def _decision_for(protected: bool, plan: StripPlan) -> str:
    if protected:
        return "protected_keep"
    if plan.eligible:
        return "propose_strip"
    return {
        "already_within_tier": "noop_within_tier",
        "no_mipmaps": "noop_no_mipmaps",
        "insufficient_mipmaps": "noop_insufficient_mipmaps",
        "anomalous_aspect": "noop_anomalous_aspect",
        "payload_geometry_mismatch": "noop_geometry_mismatch",
        "unsupported_format": "unsupported_keep",
        "unsupported_bit_count": "unsupported_keep",
        "unsupported_container": "unsupported_keep",
        "invalid_flags": "noop_invalid_flags",
    }.get(plan.reason or "", "noop_not_eligible")


def _pinned_encoder_proposal(rows: Iterable[PlanRow]) -> dict:
    targets = [
        row
        for row in rows
        if row.is_dds
        and row.relative_path.lower().endswith("tx_imperial_atlas1_n.dds")
    ]
    if not targets:
        return {
            "required": False,
            "status": "not_applicable",
            "note": "The 2048x16691 normal atlas was not present in this manifest.",
        }
    row = targets[0]
    width, height = row.width or 0, row.height or 0
    long_side = 1024
    if height >= width:
        target_w, target_h = max(1, round(long_side * width / height)), long_side
    else:
        target_w, target_h = long_side, max(1, round(long_side * height / width))
    return {
        "required": True,
        "status": "proposed_not_installed",
        "asset_id": row.asset_id,
        "relative_path": row.relative_path,
        "source_width": width,
        "source_height": height,
        "source_format": row.format_label,
        "source_bytes": row.actual_bytes,
        "source_mipmaps": row.mipmaps,
        "target_tier": 1024,
        "resampled_target_dimensions": [target_w, target_h],
        "reason": (
            "Single-mip 2048x16691 normal atlas cannot reach the 1024 tier by mip "
            "stripping, and its aspect ratio is outside the safe strip guard."
        ),
        "proposal": (
            "Encode this one asset with a single version-pinned external encoder chosen "
            "and recorded by the integrator, with decoded-pixel and normal-vector "
            "validation. No encoder was installed or run for this plan."
        ),
        "resampling": True,
        "performed": False,
    }


def build_plan(
    manifest_path: Path,
    *,
    tiers: Iterable[int] = DEFAULT_TIERS,
    config: SemanticConfig = DEFAULT_CONFIG,
    sample_staging: Path | None = None,
    sample_max_files: int = 8,
    sample_max_bytes: int = 16 * 1024 * 1024,
    sample_max_file_bytes: int = 2 * 1024 * 1024,
) -> PlanResult:
    tiers = tuple(sorted({int(tier) for tier in tiers}))
    if not tiers or any(tier <= 0 for tier in tiers):
        raise ValueError("tiers must be positive integers")
    primary_tier = tiers[0]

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
    exception_counts: dict[str, dict] = {}
    decision_counts: collections.Counter[str] = collections.Counter()
    no_mip_rows: list[PlanRow] = []

    def note_exception(code: str, row: PlanRow) -> None:
        bucket = exception_counts.setdefault(code, {"files": 0, "bytes": 0})
        bucket["files"] += 1
        bucket["bytes"] += row.actual_bytes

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
        base = dict(
            asset_id=asset_id,
            relative_path=relative_path,
            source_path=source_path,
            source_layer_id=source.get("source_layer_id"),
            layer_index=source.get("layer_index"),
            actual_bytes=actual_bytes,
            in_archive=in_archive,
        )

        if in_archive:
            archive_texture_files += 1
            archive_texture_bytes += actual_bytes
            archive_extensions[extension] += 1
            semantic = classify_semantic(relative_path, None, config)
            rows.append(
                PlanRow(
                    **base,
                    is_dds=extension == "dds",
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
                    **base,
                    is_dds=False,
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
                    **base,
                    is_dds=True,
                    semantic_class=semantic,
                    policy="protect",
                    protected=True,
                    protect_reasons=["texture_parse_error"],
                    error=str(exc),
                )
            )
            blockers.append(
                {"code": "texture_parse_error", "detail": f"{relative_path}: {exc}"}
            )
            note_exception("texture_parse_error", rows[-1])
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
            **base,
            is_dds=True,
            semantic_class=semantic,
            policy=policy,
            protected=protected,
            protect_reasons=reasons,
            format_label=meta.format_label,
            family=None,
            width=meta.width,
            height=meta.height,
            depth=meta.depth,
            mipmaps=meta.mipmaps,
            alpha_capable=meta.alpha_capable,
            cubemap=meta.cubemap,
            volume=meta.volume,
            array_size=meta.array_size,
            header_bytes=meta.header_bytes,
            oversized=oversized,
            exceeds_assumed_limit=exceeds_limit,
            anomalous_aspect=anomalous_aspect,
            model_original_bytes=model_original,
            model_delta_bytes=model_delta,
            original_runtime_rgba8_bytes=original_runtime,
        )

        for tier in tiers:
            plan = analyze_top_mip_strip(
                Path(source_path),
                tier,
                aspect_limit=ANOMALOUS_ASPECT_RATIO,
            )
            if plan.source_bytes != actual_bytes:
                plan = replace(
                    plan,
                    eligible=False,
                    reason="manifest_size_mismatch",
                    detail=(
                        f"manifest bytes {actual_bytes}, current file size "
                        f"{plan.source_bytes}"
                    ),
                )
            if row.family is None and plan.family is not None:
                row.family = plan.family
            decision = _decision_for(protected, plan)
            decision_counts[decision] += 1
            if decision == "propose_strip":
                projected_bytes = int(plan.output_bytes or actual_bytes)
                runtime = rgba8_chain_bytes(
                    int(plan.output_width),
                    int(plan.output_height),
                    int(plan.output_mipmaps),
                    depth=meta.depth,
                    faces=meta.faces,
                    array_size=meta.array_size,
                )
            else:
                projected_bytes = actual_bytes
                runtime = original_runtime
            if projected_bytes >= actual_bytes and decision == "propose_strip":
                decision = "noop_no_savings"
                projected_bytes = actual_bytes
                runtime = original_runtime
                decision_counts["noop_no_savings"] += 1
            row.tiers[tier] = TierProjection(
                tier=tier,
                eligible=plan.eligible,
                reason=plan.reason,
                detail=plan.detail,
                width=plan.output_width if decision == "propose_strip" else meta.width,
                height=plan.output_height if decision == "propose_strip" else meta.height,
                mipmaps=plan.output_mipmaps if decision == "propose_strip" else meta.mipmaps,
                dropped_levels=plan.dropped_levels,
                payload_offset=plan.payload_offset,
                payload_bytes=plan.payload_bytes,
                projected_bytes=projected_bytes,
                runtime_rgba8_bytes=runtime,
                decision=decision,
                requires_validation=(decision == "propose_strip" and policy == POLICY_CONDITIONAL),
                saved_bytes=max(actual_bytes - projected_bytes, 0),
            )

            if decision != "propose_strip":
                code = BLOCKER_CODES.get(plan.reason or "")
                if code and not protected:
                    blockers.append(
                        {
                            "code": code,
                            "detail": (
                                f"{relative_path}: {plan.reason}: {plan.detail}; "
                                f"kept at {actual_bytes} bytes"
                            ),
                        }
                    )
                    note_exception(code, row)

        if not protected and any(
            projection.decision == "propose_strip" for projection in row.tiers.values()
        ):
            sample_candidates.append(
                SampleCandidate(
                    asset_id=asset_id,
                    relative_path=relative_path,
                    source_path=Path(source_path),
                    bytes=actual_bytes,
                    format_label=meta.format_label,
                    semantic_class=semantic,
                    policy=policy,
                    alpha_capable=meta.alpha_capable,
                    source_layer_id=source.get("source_layer_id"),
                    layer_index=source.get("layer_index"),
                )
            )

        if exceeds_limit:
            blockers.append(
                {
                    "code": "exceeds_assumed_device_max",
                    "detail": (
                        f"{relative_path}: {meta.width}x{meta.height} exceeds the assumed "
                        f"{ASSUMED_DEVICE_MAX_DIMENSION}px Adreno limit; kept whole"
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
        if not protected and row.tiers[primary_tier].reason == "no_mipmaps":
            no_mip_rows.append(row)
        rows.append(row)

    sample_result = None
    if sample_staging is not None:
        sample_result = emit_transform_samples(
            sample_candidates,
            sample_staging,
            tier=primary_tier,
            max_files=sample_max_files,
            max_bytes=sample_max_bytes,
            max_file_bytes=sample_max_file_bytes,
            aspect_limit=ANOMALOUS_ASPECT_RATIO,
        )

    projections = {
        str(tier): {
            "tier": tier,
            "conditional": _aggregate(rows, tier, include_conditional=True),
            "conservative": _aggregate(rows, tier, include_conditional=False),
        }
        for tier in tiers
    }
    model_checks = _model_check(rows)
    oversized = sorted(
        (row for row in rows if row.is_dds and row.oversized and not row.error),
        key=lambda row: (-row.actual_bytes, row.relative_path),
    )
    volumes = [row for row in rows if row.is_dds and row.volume and not row.error]
    anomalous_rows = sorted(
        (
            row
            for row in rows
            if row.is_dds
            and row.anomalous_aspect
            and not row.error
            and max(row.width or 0, row.height or 0) > primary_tier
        ),
        key=lambda row: (-row.actual_bytes, row.relative_path),
    )
    eligible_rows = [
        row
        for row in rows
        if row.is_dds and row.tiers.get(primary_tier) and row.tiers[primary_tier].decision == "propose_strip"
    ]
    no_mip_bytes = sum(row.actual_bytes for row in no_mip_rows)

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
        "The transform drops existing top mip levels and copies the remaining encoded bytes unchanged; "
        "it does not resample pixels, renormalise normals or repack alpha"
    )
    warnings.append(
        "No-mip files that exceed the tier are kept whole and recorded as explicit blockers. "
        "They are included as actual bytes in both projections"
    )
    warnings.append(
        "Non-power-of-two dimensions can undershoot the tier because only whole mip levels are dropped"
    )
    warnings.append(
        "Output byte counts are exact for the byte-slice transform model; only the bounded staged "
        "samples were materialised and re-read"
    )
    warnings.append(
        "BC1/BC2/BC3 retention is provisional until target device formats and GL4ES behavior are approved"
    )
    warnings.append(
        "Runtime RGBA8 footprint assumes GL4ES expands compressed textures and avoids 16-bit uploads; "
        "it is a full-residency estimate, not a measured device memory ceiling"
    )
    warnings.append(
        "Device proof remains pending; no Android write or deployment was performed. Prior reviewer "
        "context: about 77 GiB free, /sdcard/DCIM and /sdcard/dcim both resolve, app dir absent"
    )

    transform_summary = {
        "tier": primary_tier,
        "method": "drop_top_mips",
        "resampling": False,
        "eligible_files": len(eligible_rows),
        "eligible_source_bytes": sum(row.actual_bytes for row in eligible_rows),
        "eligible_output_bytes": sum(
            row.tiers[primary_tier].projected_bytes for row in eligible_rows
        ),
        "eligible_saved_bytes": sum(
            row.tiers[primary_tier].saved_bytes for row in eligible_rows
        ),
        "decisions": dict(sorted(decision_counts.items())),
        "exceptions": dict(sorted(exception_counts.items())),
        "no_mip_over_tier": {
            "files": len(no_mip_rows),
            "bytes": no_mip_bytes,
            "by_class": dict(
                sorted(
                    collections.Counter(row.semantic_class for row in no_mip_rows).items()
                )
            ),
            "by_bytes": dict(
                sorted(
                    {
                        semantic: sum(
                            row.actual_bytes for row in no_mip_rows if row.semantic_class == semantic
                        )
                        for semantic in {row.semantic_class for row in no_mip_rows}
                    }.items()
                )
            ),
            "note": (
                "Single-mip assets cannot be reduced by top-mip stripping. They stay byte-identical "
                "and are excluded from the savings in this projection."
            ),
        },
        "anomalous_aspect": [
            {
                "asset_id": row.asset_id,
                "relative_path": row.relative_path,
                "width": row.width,
                "height": row.height,
                "mipmaps": row.mipmaps,
                "format": row.format_label,
                "semantic_class": row.semantic_class,
                "bytes": row.actual_bytes,
                "protection": "excluded from top-mip strip by aspect guard",
            }
            for row in anomalous_rows
        ],
        "pinned_encoder_proposal": _pinned_encoder_proposal(rows),
    }

    summary = {
        "schema": "texture-plan-2-top-mip-strip",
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
        "transform": transform_summary,
        "projections": projections,
        "budget_context": {
            "inventory_effective_payload_bytes": effective_payload_bytes,
            "effective_archive_container_bytes_excluded": effective_archive_container_bytes,
            "loose_dds_winner_bytes": dds_bytes,
            "protected_texture_bytes": archive_texture_bytes + non_dds_bytes,
            "conditional_effective_payload_bytes": {
                str(tier): effective_payload_bytes
                - dds_bytes
                + projections[str(tier)]["conditional"]["totals"]["projected_bytes"]
                for tier in tiers
            },
            "conservative_effective_payload_bytes": {
                str(tier): effective_payload_bytes
                - dds_bytes
                + projections[str(tier)]["conservative"]["totals"]["projected_bytes"]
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
    transform_results_path = results_dir / "texture-transform-results.jsonl"
    samples = []
    if result.sample:
        samples = [item for item in result.sample.get("samples", []) if item.get("decision") == "transform"]
    with transform_results_path.open("w", encoding="utf-8", newline="\n") as stream:
        for item in samples:
            stream.write(json.dumps(item, ensure_ascii=False) + "\n")
    from .report import render_report

    report_path = results_dir / "texture-report.md"
    report_path.write_text(render_report(result, results_dir=results_dir), encoding="utf-8")
    return {
        "plan": str(plan_path),
        "plan_rows": len(result.rows),
        "summary": str(summary_path),
        "transform_results": str(transform_results_path),
        "transform_samples": len(samples),
        "report": str(report_path),
    }
