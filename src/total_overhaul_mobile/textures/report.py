"""Render the 1024 top-mip-strip texture plan as a non-certifying report."""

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


def _view_table(view: dict) -> list[str]:
    lines = [
        "| Semantic class | Files | Policy | Original GiB | Projected GiB | Saved GiB | Saved % | Runtime RGBA8 orig -> proj GiB | Proposed |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for semantic in sorted(view["by_class"]):
        bucket = view["by_class"][semantic]
        lines.append(
            f"| {semantic} | {bucket['files']:,} | {bucket['policy']} | "
            f"{_gib(bucket['original_bytes'])} | {_gib(bucket['projected_bytes'])} | "
            f"{_gib(bucket['saved_bytes'])} | {_pct(bucket['saved_bytes'], bucket['original_bytes'])} | "
            f"{_gib(bucket['runtime_original_bytes'])} -> {_gib(bucket['runtime_projected_bytes'])} | "
            f"{bucket['proposed_files']:,} |"
        )
    totals = view["totals"]
    lines.append(
        f"| **All DDS** | **{totals['files']:,}** | mixed | **{_gib(totals['original_bytes'])}** | "
        f"**{_gib(totals['projected_bytes'])}** | **{_gib(totals['saved_bytes'])}** | "
        f"**{_pct(totals['saved_bytes'], totals['original_bytes'])}** | "
        f"**{_gib(totals['runtime_original_bytes'])} -> {_gib(totals['runtime_projected_bytes'])}** | "
        f"**{totals['proposed_files']:,}** |"
    )
    return lines


def _format_table(view: dict, conservative: dict) -> list[str]:
    formats = view["by_format"]
    lines = [
        "| Format | Files | Original GiB | Conditional GiB | Conservative GiB |",
        "|---|---:|---:|---:|---:|",
    ]
    for label in sorted(formats, key=lambda item: -formats[item]["original_bytes"]):
        lines.append(
            f"| {label} | {formats[label]['files']:,} | {_gib(formats[label]['original_bytes'])} | "
            f"{_gib(formats[label]['projected_bytes'])} | "
            f"{_gib(conservative['by_format'].get(label, {}).get('projected_bytes'))} |"
        )
    return lines


def render_report(result: PlanResult, *, results_dir: Path) -> str:
    summary = result.summary
    coverage = summary["coverage"]
    model = summary["size_model_check"]
    oversized = summary["oversized"]
    budget = summary["budget_context"]
    transform = summary["transform"]
    tools = summary["tool_probe"]["tools"]
    available_tools = [name for name, info in tools.items() if info["available"]]
    tier = str(summary["tiers"][0])
    projection = summary["projections"][tier]
    conditional = projection["conditional"]
    conservative = projection["conservative"]

    lines = [
        "# Texture plan: 1024 byte-preserving top-mip strip",
        "",
        f"Generated: {summary['generated_at']}  ",
        f"Manifest: `{summary['manifest']}`  ",
        f"Results: `{results_dir}`",
        "",
        "This is texture-workstream planning evidence. It does not transform sources in bulk,",
        "does not resample pixels, and does not certify G0, G0.5, G1 or any release gate.",
        "Device proof remains pending.",
        "",
        "## Method",
        "",
        "- Read the inventory manifest read-only and select rows with `kind=texture` and `effective=true`.",
        "- Validate every loose DDS winner strictly: DDS magic and header size, 124-byte header,",
        "  32-byte pixel format, 2D single-surface geometry, header flags, declared mip count,",
        "  and an exact `file size = header + declared mip chain` payload match.",
        "- Accept only BC1/BC2/BC3 (legacy DXT or DX10) and legacy uncompressed 8/16/24/32-bit",
        "  RGB(A)/luminance formats. Volumes, cubemaps, arrays, unknown formats and malformed",
        "  payloads are kept whole.",
        "- For an eligible tier overflow, drop whole top mip levels until the longest side fits 1024.",
        "- Rewrite only width, height, mip count, pitch/linear-size and the matching mip/complex flags.",
        "- Copy the surviving encoded payload slice byte-for-byte. No pixel decode, resample,",
        "  normal renormalisation, alpha repack or format conversion is performed.",
        "- Protect UI, lookup, support, environment, special, volume/cubemap/array and unknown assets.",
        "- Keep no-mip and malformed assets whole and record explicit blockers; do not substitute",
        "  optimistic resize arithmetic for them.",
        "",
        "## Coverage",
        "",
        f"- Effective texture rows: {coverage['effective_texture_rows']:,}",
        f"- Loose DDS winners parsed: {coverage['loose_dds_files']:,} ({_gib(coverage['loose_dds_bytes'])} GiB)",
        f"- Archive texture members (whole-archive policy, excluded): {coverage['archive_texture_files']:,} ",
        f"  ({_gib(coverage['archive_texture_bytes'])} GiB logical)",
        f"- Non-DDS textures (protected, excluded): {coverage['non_dds_files']:,} ",
        f"  ({_gib(coverage['non_dds_bytes'])} GiB)",
        f"- Alpha-capable DDS winners: {summary['alpha_capable_files']:,}",
        "",
        "## Top-mip-strip eligibility",
        "",
        f"- Transform method: `{transform['method']}`; resampling: {transform['resampling']}.",
        f"- Eligible files: {transform['eligible_files']:,} "
        f"({_gib(transform['eligible_source_bytes'])} GiB source).",
        f"- Eligible output: {_gib(transform['eligible_output_bytes'])} GiB; "
        f"saved {_gib(transform['eligible_saved_bytes'])} GiB.",
        "",
        "Decision counts:",
        "",
        "| Decision | Files |",
        "|---|---:|",
    ]
    for decision, count in transform["decisions"].items():
        lines.append(f"| {decision} | {count:,} |")
    lines.extend(
        [
            "",
            "## 1024 projections",
            "",
            "### Conditional view (diffuse/detail/glow plus normal/specular/height/alpha/material)",
            "",
            *_view_table(conditional),
            "",
            "### Conservative view (diffuse/detail/glow only)",
            "",
            *_view_table(conservative),
            "",
            "The conditional view transforms conditional classes only when the surviving payload bytes",
            "are retained exactly. It is reported separately because it requires explicit approval and",
            "representative visual checks. The conservative view leaves every conditional and protected",
            "asset byte-identical.",
            "",
            "## No-mip and malformed exceptions",
            "",
        ]
    )
    no_mip = transform["no_mip_over_tier"]
    lines.append(
        f"- Single-mip assets above 1024 px kept whole: {no_mip['files']:,} "
        f"({_gib(no_mip['bytes'])} GiB)."
    )
    if no_mip["by_class"]:
        lines.append(
            "  By class: "
            + ", ".join(
                f"{semantic}={count:,} ({_gib(no_mip['by_bytes'].get(semantic))} GiB)"
                for semantic, count in no_mip["by_class"].items()
            )
            + "."
        )
    exceptions = transform["exceptions"]
    if exceptions:
        lines.append("")
        lines.append("| Exception | Files | GiB |")
        lines.append("|---|---:|---:|")
        for code, bucket in exceptions.items():
            lines.append(f"| `{code}` | {bucket['files']:,} | {_gib(bucket['bytes'])} |")
    lines.append("")
    lines.append(
        "These files stay at their original size in both projections. They are the reason the "
        "current arithmetic differs from the earlier all-eligible resize estimate."
    )

    anomalous = transform["anomalous_aspect"]
    lines.extend(["", "## Anomalous-aspect atlases", ""])
    if anomalous:
        lines.append(
            f"{len(anomalous)} assets exceed the aspect guard of 8:1 and are protected from mip stripping."
        )
        lines.append("")
        lines.append("| Relative path | Dimensions | Mips | Format | Class | MiB |")
        lines.append("|---|---|---:|---|---|---:|")
        for item in anomalous:
            lines.append(
                f"| `{item['relative_path']}` | {item['width']}x{item['height']} | {item['mipmaps']} | "
                f"{item['format']} | {item['semantic_class']} | {_mib(item['bytes'])} |"
            )
    else:
        lines.append("No assets exceed the aspect guard.")

    proposal = transform["pinned_encoder_proposal"]
    lines.extend(["", "## Pinned-encoder proposal (not installed)", ""])
    if proposal.get("required"):
        lines.extend(
            [
                f"- Asset: `{proposal['relative_path']}` ({proposal['source_width']}x"
                f"{proposal['source_height']} {proposal['source_format']}, "
                f"{proposal['source_mipmaps']} mip, {_gib(proposal['source_bytes'])} GiB).",
                f"- Why: {proposal['reason']}",
                f"- Proposed resampled target: {proposal['resampled_target_dimensions'][0]}x"
                f"{proposal['resampled_target_dimensions'][1]} at the 1024 tier.",
                f"- Proposal: {proposal['proposal']}",
                "- Status: proposed only. No encoder was installed or executed; no resampling was performed.",
            ]
        )
    else:
        lines.append(proposal.get("note", "No proposal required."))

    lines.extend(
        [
            "",
            "## Format retention",
            "",
            *_format_table(conditional, conservative),
            "",
            "BC1/BC2/BC3 are retained because the current target is S3TC-only at the engine/OSG layer.",
            "No ASTC/ETC2/BC5/BC7 conversion is planned.",
            "",
            "## Budget context (arithmetic only, not a budget certification)",
            "",
            f"- Inventory effective payload (all kinds): {_gib(budget['inventory_effective_payload_bytes'])} GiB.",
            f"- Loose DDS winners: {_gib(budget['loose_dds_winner_bytes'])} GiB.",
            f"- Conditional effective payload at 1024: "
            f"{_gib(budget['conditional_effective_payload_bytes'][tier])} GiB.",
            f"- Conservative effective payload at 1024: "
            f"{_gib(budget['conservative_effective_payload_bytes'][tier])} GiB.",
            f"- Planning target: {_gib(budget['planning_target_min_bytes'])}-"
            f"{_gib(budget['planning_target_max_bytes'])} GiB.",
            "- Hard cap: measured free space minus the deployment reserve. Free space is not re-read",
            "  here; these arithmetic results are not evidence that the target budget is met.",
            "",
            "## Oversized and special textures",
            "",
            f"- Files above the {oversized['policy_threshold']:,}px policy threshold: {oversized['files']:,} "
            f"({_gib(oversized['bytes'])} GiB).",
            f"- Files above the assumed {16384:,}px device limit: "
            f"{len(oversized['exceeding_assumed_device_limit'])}.",
            f"- Volume textures kept whole: {len(summary['volumes'])}.",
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
        for item in summary["volumes"]:
            lines.append(
                f"- `{item['relative_path']}` {item['width']}x{item['height']}x{item['depth']} "
                f"{item['format']} ({_gib(item['bytes'])} GiB), kept whole."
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
        ]
    )
    if model["top_mismatches"]:
        lines.append("| Relative path | Actual MiB | Model MiB | Delta bytes | Dimensions | Mips | Format |")
        lines.append("|---|---:|---:|---:|---|---:|---|")
        for item in model["top_mismatches"]:
            lines.append(
                f"| `{item['relative_path']}` | {_mib(item['actual_bytes'])} | {_mib(item['model_bytes'])} | "
                f"{item['delta_bytes']:,} | {item['width']}x{item['height']}x{item['depth']} | "
                f"{item['mipmaps']} | {item['format']} |"
            )
    else:
        lines.append("No size-model mismatch.")

    lines.extend(["", "## Staged transform samples", ""])
    sample = summary.get("sample_validation")
    if sample:
        lines.extend(
            [
                f"- Selected: {sample['selected']} of {sample['requested']} candidates; "
                f"emitted {sample['emitted']} ({_gib(sample['bytes_written'])} GiB) in "
                f"`{sample['staging_dir']}`.",
                f"- Payload preserved: {sample['all_hash_match']}; header matches plan: "
                f"{sample['all_metadata_match']}; sources unchanged: {sample['all_sources_unchanged']}; "
                f"sizes match: {sample['all_size_match']}; semantics preserved: "
                f"{sample['all_semantics_preserved']}; alpha capability preserved: "
                f"{sample['all_alpha_preserved']}.",
                "",
                "| Asset ID | Relative path | Output | Source MiB | Output MiB | Dropped | Payload SHA-256 |",
                "|---|---|---|---:|---:|---:|---|",
            ]
        )
        for item in sample["samples"]:
            if item.get("decision") != "transform":
                continue
            transform_info = item["transform"]
            lines.append(
                f"| `{item['asset_id'][:16]}...` | `{item['relative_path']}` | "
                f"`{Path(item['output_path']).name}` | {_mib(item['source_bytes'])} | "
                f"{_mib(item['output_bytes'])} | {transform_info['dropped_levels']} | "
                f"`{item['validation']['output_payload_sha256'][:16]}...` |"
            )
    else:
        lines.append("No transform samples were requested.")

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
            "- Projections are arithmetic over validated headers; only the small staged sample was",
            "  materialised. The full tier has not been executed or measured.",
            "- Effectiveness is path-level from the inventory. Plugin/reference scanning was not performed,",
            "  so projections are upper bounds on what the engine actually loads.",
            "- Single-mip and malformed assets cannot be reduced by this transform and stay whole. They are",
            "  blockers for reaching the tier, not silently removed.",
            "- Anomalous-aspect atlases are protected; the 2048x16691 normal atlas needs an explicitly",
            "  approved, pinned external encoder rather than mip stripping. Nothing was installed.",
            "- BC1/BC2/BC3 retention is provisional pending target format evidence and integrator approval.",
            "- GL4ES RGBA8 expansion is a source-level inference; device memory is unmeasured.",
            "- Archive texture members stay whole; v1 does not repack BSAs.",
            "- Device proof remains pending. Prior reviewer context records about 77 GiB free;",
            "  /sdcard/DCIM and /sdcard/dcim both resolve; the app directory is absent. Re-read free space",
            "  immediately before any packaging or deployment step.",
            "- No PC saves, launcher scripts, source assets or phone data were written.",
            "",
        ]
    )
    if result.blockers:
        lines.append(f"Recorded blockers: {len(result.blockers):,}.")
        for blocker in result.blockers[:20]:
            lines.append(f"- `{blocker['code']}`: {blocker['detail']}")
        if len(result.blockers) > 20:
            lines.append(f"- ... {len(result.blockers) - 20:,} more in the summary JSON")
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
