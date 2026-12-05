"""Render the texture plan as a human-readable, explicitly non-certifying report."""

from __future__ import annotations

from pathlib import Path

from .planner import PlanResult

GIB = 1024**3


def _gib(value: int | float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value / GIB:.2f}"


def _mib(value: int | float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value / (1024**2):.2f}"


def _pct(saved: int, original: int) -> str:
    if not original:
        return "n/a"
    return f"{100 * saved / original:.1f}%"


def _class_table(tier_summary: dict) -> list[str]:
    lines = [
        "| Semantic class | Files | Policy | Original GiB | Projected GiB | Saved GiB | Saved % | Runtime RGBA8 orig -> proj GiB | Proposed files |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for semantic in sorted(tier_summary["by_class"]):
        bucket = tier_summary["by_class"][semantic]
        lines.append(
            f"| {semantic} | {bucket['files']:,} | {bucket.get('policy', '')} | "
            f"{_gib(bucket['original_bytes'])} | {_gib(bucket['projected_bytes'])} | "
            f"{_gib(bucket['saved_bytes'])} | {_pct(bucket['saved_bytes'], bucket['original_bytes'])} | "
            f"{_gib(bucket['runtime_original_bytes'])} -> {_gib(bucket['runtime_projected_bytes'])} | "
            f"{bucket['proposed_files']:,} |"
        )
    totals = tier_summary["totals"]
    lines.append(
        f"| **All DDS** | **{totals['files']:,}** | mixed | **{_gib(totals['original_bytes'])}** | "
        f"**{_gib(totals['projected_bytes'])}** | **{_gib(totals['saved_bytes'])}** | "
        f"**{_pct(totals['saved_bytes'], totals['original_bytes'])}** | "
        f"**{_gib(totals['runtime_original_bytes'])} -> {_gib(totals['runtime_projected_bytes'])}** | "
        f"**{totals['proposed_files']:,}** |"
    )
    lines.append(
        f"| *Conservative (diffuse/detail/glow only)* | {totals['files']:,} | project-only | "
        f"{_gib(totals['original_bytes'])} | {_gib(totals['conservative_projected_bytes'])} | "
        f"{_gib(totals['conservative_saved_bytes'])} | "
        f"{_pct(totals['conservative_saved_bytes'], totals['original_bytes'])} | n/a | "
        f"{totals['conservative_proposed_files']:,} |"
    )
    return lines


def _format_table(summary: dict) -> list[str]:
    tiers = summary["tiers"]
    lines = [
        "| Format | Files | Original GiB | "
        + " | ".join(f"Projected {tier} GiB" for tier in tiers)
        + " |",
        "|---|---:|---:|" + "---:|" * len(tiers),
    ]
    formats = summary["projections"][str(tiers[0])]["by_format"]
    for label in sorted(formats, key=lambda item: -formats[item]["original_bytes"]):
        row = [f"| {label} | {formats[label]['files']:,} | {_gib(formats[label]['original_bytes'])}"]
        for tier in tiers:
            projected = summary["projections"][str(tier)]["by_format"].get(label, {}).get("projected_bytes")
            row.append(f"{_gib(projected)}")
        lines.append(" | ".join(row) + " |")
    return lines


def render_report(result: PlanResult, *, results_dir: Path) -> str:
    summary = result.summary
    coverage = summary["coverage"]
    model = summary["size_model_check"]
    oversized = summary["oversized"]
    budget = summary["budget_context"]
    tools = summary["tool_probe"]["tools"]
    available_tools = [name for name, info in tools.items() if info["available"]]

    lines = [
        "# Texture plan: effective-winner size projections",
        "",
        f"Generated: {summary['generated_at']}  ",
        f"Manifest: `{summary['manifest']}`  ",
        f"Results: `{results_dir}`",
        "",
        "This is texture-workstream planning evidence. It does not transform assets and does not certify",
        "G0, G0.5, G1 or any release gate. G0 and G0.5 remain provisional for the target",
        "filesystem and GL4ES runtime behavior.",
        "",
        "## Method",
        "",
        "- Read the inventory manifest read-only and select rows with `kind=texture` and `effective=true`.",
        "- Parse only DDS headers for loose winners; archive members and non-DDS textures are protected.",
        "- Classify by configurable filename suffixes and path roots. Normal, specular, height, alpha",
        "  and material maps are conditional; UI, lookup, support, environment and special formats are protected.",
        "- Clamp the longest side to each tier, preserve aspect ratio, never upscale, and keep the original",
        "  mip count capped by the projected full chain.",
        "- Retain BC1/BC2/BC3 and uncompressed formats. No ASTC/ETC2/BC5/BC7 selection is made.",
        "- Compute on-disk bytes analytically from the DDS header (8-byte BC1 blocks, 16-byte BC2/BC3 blocks,",
        "  uncompressed bit depth, volume depth halving per mip).",
        "- Compute RGBA8 runtime footprint separately, because GL4ES software-expands compressed textures",
        "  and the port avoids 16-bit uploads. This is a full-residency estimate, not a measurement.",
        "",
        "## Coverage",
        "",
        f"- Effective texture rows: {coverage['effective_texture_rows']:,}",
        f"- Loose DDS winners parsed: {coverage['loose_dds_files']:,} ({_gib(coverage['loose_dds_bytes'])} GiB)",
        f"- Archive texture members (whole-archive policy, excluded): {coverage['archive_texture_files']:,} "
        f"({_gib(coverage['archive_texture_bytes'])} GiB logical)",
        f"- Non-DDS textures (protected, excluded): {coverage['non_dds_files']:,} "
        f"({_gib(coverage['non_dds_bytes'])} GiB)",
        f"- Alpha-capable DDS winners: {summary['alpha_capable_files']:,}",
        "",
        "## Tier projections by semantic class",
        "",
    ]
    for tier in summary["tiers"]:
        lines.extend(
            [
                f"### {tier} tier",
                "",
                *_class_table(summary["projections"][str(tier)]),
                "",
            ]
        )
    lines.extend(
        [
            "`All DDS` transforms project and conditional classes. `Conservative` transforms only the",
            "project-policy classes (diffuse/detail/glow) and keeps normal/specular/height/alpha/material",
            "and protected assets unchanged.",
            "",
            "## Budget context (arithmetic only, not a budget certification)",
            "",
            f"- Inventory effective payload (all kinds): {_gib(budget['inventory_effective_payload_bytes'])} GiB.",
            f"- Loose DDS winners: {_gib(budget['loose_dds_winner_bytes'])} GiB; the remaining effective",
            f"  payload is {_gib(budget['inventory_effective_payload_bytes'] - budget['loose_dds_winner_bytes'])} GiB.",
        ]
    )
    for tier in summary["tiers"]:
        projected_payload = budget["projected_effective_payload_bytes"][str(tier)]
        conservative_payload = budget["conservative_effective_payload_bytes"][str(tier)]
        lines.append(
            f"- {tier} tier: all-eligible payload {_gib(projected_payload)} GiB; "
            f"conservative payload {_gib(conservative_payload)} GiB."
        )
    lines.extend(
        [
            f"- Planning target: {_gib(budget['planning_target_min_bytes'])}-{_gib(budget['planning_target_max_bytes'])} GiB.",
            "- Hard cap: measured free space minus the deployment reserve. Free space is not re-read here;",
            "  these arithmetic results are not evidence that the target budget is met.",
            "",
            "## Format retention",
            "",
            *_format_table(summary),
            "",
            "BC1/BC2/BC3 are retained because the target is S3TC-only at the engine/OSG layer. Converting",
            "to BC5/BC7/ASTC would break the current Android build, so it is not planned.",
            "",
            "## Oversized and special textures",
            "",
            f"- Files above the {oversized['policy_threshold']:,}px policy threshold: {oversized['files']:,} "
            f"({_gib(oversized['bytes'])} GiB).",
            f"- Files above the assumed {16384:,}px device limit: {len(oversized['exceeding_assumed_device_limit'])}.",
            f"- Volume textures: {len(summary['volumes'])}.",
            "",
        ]
    )
    for item in oversized["exceeding_assumed_device_limit"]:
        lines.append(
            f"  - `{item['relative_path']}` {item['width']}x{item['height']} {item['format']} "
            f"({_gib(item['bytes'])} GiB) - blocker until resized or the real limit is proven."
        )
    if summary["volumes"]:
        lines.append("")
        lines.append("Volume textures kept whole:")
        for item in summary["volumes"]:
            lines.append(
                f"- `{item['relative_path']}` {item['width']}x{item['height']}x{item['depth']} "
                f"{item['format']} ({_gib(item['bytes'])} GiB)"
            )
    lines.extend(
        [
            "",
            "Largest oversized DDS winners:",
            "",
            "| Relative path | Dimensions | Format | Class | Protected | GiB |",
            "|---|---|---|---|---|---:|",
        ]
    )
    for item in oversized["top"][:15]:
        lines.append(
            f"| `{item['relative_path']}` | {item['width']}x{item['height']} | {item['format']} | "
            f"{item['semantic_class']} | {item['protected']} | {_gib(item['bytes'])} |"
        )
    lines.extend(
        [
            "",
            "## Size model validation against real headers",
            "",
            f"- Parsed DDS winners: {model['parsed_files']:,}",
            f"- Exact actual-vs-model matches: {model['exact']:,} "
            f"({(model['exact_ratio'] or 0) * 100:.2f}%)",
            f"- Actual file larger than model: {model['actual_larger']:,}; smaller: {model['actual_smaller']:,}",
            f"- Largest absolute difference: {_mib(model['max_abs_delta_bytes'])} MiB",
            "",
            "Top mismatches are reported rather than hidden:",
            "",
        ]
    )
    if model["top_mismatches"]:
        lines.append("| Relative path | Actual MiB | Model MiB | Delta bytes | Delta MiB | Dimensions | Mips | Format |")
        lines.append("|---|---:|---:|---:|---:|---|---:|---|")
        for item in model["top_mismatches"]:
            lines.append(
                f"| `{item['relative_path']}` | {_mib(item['actual_bytes'])} | {_mib(item['model_bytes'])} | "
                f"{item['delta_bytes']:,} | {_mib(item['delta_bytes'])} | "
                f"{item['width']}x{item['height']}x{item['depth']} | "
                f"{item['mipmaps']} | {item['format']} |"
            )
    else:
        lines.append("No size-model mismatch.")
    lines.extend(
        [
            "",
            "## Staging sample validation",
            "",
        ]
    )
    sample = summary.get("sample_validation")
    if sample:
        lines.extend(
            [
                f"- Selected: {sample['selected']} of {sample['requested']} candidates "
                f"({_gib(sample['bytes'])} GiB) in `{sample['staging_dir']}`",
                f"- Hash match: {sample['all_hash_match']}; metadata match: {sample['all_metadata_match']}; "
                f"sources unchanged: {sample['all_sources_unchanged']}; copies removed: {sample['cleanup']}",
            ]
        )
    else:
        lines.append("Sample staging was not requested.")
    lines.extend(
        [
            "",
            "## Local tool probe (no installation)",
            "",
            "Available: " + (", ".join(available_tools) if available_tools else "none"),
            "",
            "| Tool | Available | Path | Version |",
            "|---|---|---|---|",
        ]
    )
    for name, info in tools.items():
        lines.append(
            f"| {name} | {info['available']} | {info['path'] or ''} | {info['version'] or ''} |"
        )
    lines.extend(
        [
            "",
            "Python modules: "
            + ", ".join(
                f"{name}={'yes' if present else 'no'}"
                for name, present in summary["tool_probe"]["python_modules"].items()
            ),
            "",
            "## Blockers and limitations",
            "",
            "- Projected bytes are analytical estimates. They are not measured encoder output and must not",
            "  be reported as measured savings.",
            "- Effectiveness is path-level from the inventory. Plugin/reference scanning was not performed,",
            "  so projections are upper bounds on what the engine actually loads.",
            "- BC1/BC2/BC3 retention is provisional pending target device format evidence and integrator approval.",
            "- GL4ES RGBA8 expansion is a source-level inference for the current Android build; runtime memory",
            "  must be measured on device before any budget claim.",
            "- Archive texture members stay whole; v1 does not repack BSAs.",
            "- Non-DDS textures are protected and excluded from projections.",
            "- Volume, cubemap, array, unknown and special textures are protected. The 16384px assumption",
            "  is not a device measurement.",
            "- No source asset was transformed, copied permanently, or written. Only the staging sample was",
            "  copied temporarily and removed.",
            "",
        ]
    )
    if result.blockers:
        lines.append("Recorded blockers:")
        for blocker in result.blockers[:20]:
            lines.append(f"- `{blocker['code']}`: {blocker['detail']}")
        if len(result.blockers) > 20:
            lines.append(f"- ... {len(result.blockers) - 20} more")
    else:
        lines.append("No blockers recorded by this planner.")
    lines.extend(
        [
            "",
            "## Reproduction",
            "",
            "```powershell",
            "$env:PYTHONPATH='src'",
            "python -m textures plan --manifest <manifest.jsonl> --results-dir <results> --sample-staging <staging>",
            "$env:PYTHONPATH='src;tests/textures'",
            "python -m unittest discover -s tests/textures -t tests/textures",
            "```",
            "",
        ]
    )
    return "\n".join(lines)
