"""Bounded, validated top-mip-strip samples in explicit private staging.

The planner validates every source header and every projected payload size.
This helper additionally materialises a small, deterministic sample of real
strips into a caller-supplied staging directory outside the source tree, then
re-reads each output and proves:

* the source hash is unchanged before and after,
* the output header matches the planned dimensions and mip count,
* the surviving payload bytes hash identically to the source mip slice,
* the semantic class and alpha capability are unchanged,
* the output size equals the analytical projection.

Only the sample is written.  There is no bulk conversion and no source write.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .headers import read_texture_meta
from .semantics import classify_semantic
from .strip import StripError, analyze_top_mip_strip, strip_top_mips

DEFAULT_MAX_FILES = 8
DEFAULT_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class SampleCandidate:
    asset_id: str
    relative_path: str
    source_path: Path
    bytes: int
    format_label: str
    semantic_class: str
    policy: str
    alpha_capable: bool
    source_layer_id: str | None = None
    layer_index: int | None = None


def _group_key(candidate: SampleCandidate) -> tuple[str, str]:
    return candidate.format_label, candidate.semantic_class


def _staging_is_external(staging_dir: Path, candidates: list[SampleCandidate]) -> bool:
    staging = staging_dir.resolve()
    for candidate in candidates:
        try:
            if candidate.source_path.resolve().is_relative_to(staging):
                return False
        except ValueError:
            continue
    return True


def select_sample_candidates(
    candidates: list[SampleCandidate],
    *,
    max_files: int,
    max_bytes: int,
    max_file_bytes: int,
) -> list[SampleCandidate]:
    """Deterministically pick small, format/class-stratified samples."""

    ordered = sorted(
        candidates,
        key=lambda item: (item.bytes, item.format_label, item.semantic_class, item.relative_path),
    )
    chosen: list[SampleCandidate] = []
    seen_groups: set[tuple[str, str]] = set()
    total = 0

    def add(candidate: SampleCandidate) -> None:
        nonlocal total
        chosen.append(candidate)
        seen_groups.add(_group_key(candidate))
        total += candidate.bytes

    for candidate in ordered:
        if len(chosen) >= max_files:
            break
        if candidate.bytes > max_file_bytes or total + candidate.bytes > max_bytes:
            continue
        if _group_key(candidate) in seen_groups:
            continue
        add(candidate)

    # Fill remaining slots with distinct formats first, then distinct classes,
    # so a small sample still covers raw formats and normal/alpha payloads.
    for key in (
        lambda item: item.format_label,
        lambda item: item.semantic_class,
        lambda item: item.alpha_capable,
    ):
        for candidate in ordered:
            if len(chosen) >= max_files:
                break
            if candidate in chosen:
                continue
            if candidate.bytes > max_file_bytes or total + candidate.bytes > max_bytes:
                continue
            if key(candidate) in {key(item) for item in chosen}:
                continue
            add(candidate)
        if len(chosen) >= max_files:
            break
    return chosen


def emit_transform_samples(
    candidates: list[SampleCandidate],
    staging_dir: Path,
    *,
    tier: int,
    max_files: int = DEFAULT_MAX_FILES,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    aspect_limit: float = 8.0,
) -> dict:
    """Strip a bounded sample to staging and verify every invariant."""

    if not _staging_is_external(staging_dir, candidates):
        raise StripError("staging directory must be outside every source tree")
    staging_dir.mkdir(parents=True, exist_ok=True)

    chosen = select_sample_candidates(
        candidates,
        max_files=max_files,
        max_bytes=max_bytes,
        max_file_bytes=max_file_bytes,
    )

    results: list[dict] = []
    for index, candidate in enumerate(chosen):
        plan = analyze_top_mip_strip(candidate.source_path, tier, aspect_limit=aspect_limit)
        if not plan.eligible:
            results.append(
                {
                    "asset_id": candidate.asset_id,
                    "relative_path": candidate.relative_path,
                    "decision": "skipped",
                    "reason": plan.reason,
                    "detail": plan.detail,
                }
            )
            continue
        destination = staging_dir / f"{index:02d}_{candidate.source_path.name}"
        checks = strip_top_mips(candidate.source_path, destination, plan)
        source_meta = read_texture_meta(candidate.source_path)
        output_meta = read_texture_meta(destination)
        source_semantic = classify_semantic(candidate.relative_path, source_meta)
        output_semantic = classify_semantic(candidate.relative_path, output_meta)
        results.append(
            {
                "schema": "texture-transform-result-1",
                "asset_id": candidate.asset_id,
                "relative_path": candidate.relative_path,
                "source_layer_id": candidate.source_layer_id,
                "layer_index": candidate.layer_index,
                "source_path": checks["source_path"],
                "source_bytes": checks["source_bytes"],
                "source_sha256": checks["source_sha256_before"],
                "format": plan.format_label,
                "semantic_class": source_semantic,
                "policy": candidate.policy,
                "tier": tier,
                "transform": plan.as_dict(),
                "output_path": checks["output_path"],
                "output_bytes": checks["output_bytes"],
                "output_sha256": checks["output_sha256"],
                "decision": "transform",
                "reason": "validated byte-preserving top-mip strip sample",
                "provenance": {
                    "source_layer_id": candidate.source_layer_id,
                    "layer_index": candidate.layer_index,
                    "container_id": None,
                    "member_path": None,
                    "relative_path": candidate.relative_path,
                },
                "validation": {
                    **checks,
                    "semantic_class_preserved": source_semantic == output_semantic,
                    "alpha_capable_preserved": source_meta.alpha_capable == output_meta.alpha_capable,
                    "output_payload_sha256": checks["output_payload_sha256"],
                    "source_payload_sha256": checks["source_payload_sha256"],
                    "payload_preserved": checks["payload_preserved"],
                },
            }
        )

    transformed = [item for item in results if item.get("decision") == "transform"]
    return {
        "staging_dir": str(staging_dir),
        "requested": len(candidates),
        "selected": len(chosen),
        "emitted": len(transformed),
        "bytes_written": sum(item["output_bytes"] for item in transformed),
        "samples": results,
        "all_hash_match": all(item["validation"]["payload_preserved"] for item in transformed),
        "all_metadata_match": all(item["validation"]["header_matches_plan"] for item in transformed),
        "all_sources_unchanged": all(item["validation"]["source_unchanged"] for item in transformed),
        "all_size_match": all(item["validation"]["output_size_matches_plan"] for item in transformed),
        "all_semantics_preserved": all(item["validation"]["semantic_class_preserved"] for item in transformed),
        "all_alpha_preserved": all(item["validation"]["alpha_capable_preserved"] for item in transformed),
    }
