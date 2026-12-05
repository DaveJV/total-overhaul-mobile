"""Human and machine-readable plan output."""

from __future__ import annotations

import json
from pathlib import Path

from .budget import GIB
from .model import StagingPlan


def _gib(value: int | None) -> str:
    if value is None:
        return "unmeasured"
    return f"{value / GIB:.2f} GiB"


def render_report(plan: StagingPlan) -> str:
    lines: list[str] = []
    lines.append("# Packaging dry-run plan")
    lines.append("")
    lines.append(f"Generated: {plan.generated_at}  ")
    lines.append(f"Target device: `{plan.device_serial}`  ")
    lines.append(f"Target game root: `{plan.target_root or 'unset'}`  ")
    lines.append(f"Status: **{plan.status}**  ")
    lines.append("Gate certification: **not certified** (G0/G0.5 remain provisional)  ")
    lines.append("Deployment enabled: **false**")
    lines.append("")
    lines.append("This plan does not write, copy or deploy anything. Blockers are")
    lines.append("conditions that must be resolved before staging or transfer.")
    lines.append("")

    counts = plan.counts
    lines.append("## Summary")
    lines.append("")
    lines.append("| Measure | Value |")
    lines.append("|---|---|")
    lines.append(f"| Planned entries | {counts['entries']} |")
    lines.append(f"| Loose entries | {counts['loose_entries']} |")
    lines.append(f"| Whole containers | {counts['container_entries']} |")
    lines.append(f"| Authorized omissions | {counts['omitted']} |")
    lines.append(f"| Required bytes | {_gib(plan.required_bytes)} |")
    lines.append(f"| Blockers | {counts['blockers']} |")
    lines.append("")

    budget = plan.budget
    if budget:
        lines.append("## Budget and free-space gate")
        lines.append("")
        lines.append("| Measure | Value |")
        lines.append("|---|---|")
        lines.append(f"| Planning target minimum | {_gib(budget.get('target_min_bytes'))} |")
        lines.append(f"| Planning target maximum | {_gib(budget.get('target_max_bytes'))} |")
        lines.append(f"| Required | {_gib(budget.get('required_bytes'))} |")
        lines.append(f"| Measured free | {_gib(budget.get('measured_free_bytes'))} |")
        lines.append(f"| Reserve | {_gib(budget.get('reserve_bytes'))} |")
        lines.append(f"| Hard cap (free minus reserve) | {_gib(budget.get('hard_cap_bytes'))} |")
        lines.append(f"| Headroom | {_gib(budget.get('headroom_bytes'))} |")
        lines.append(f"| Within target | {budget.get('within_target')} |")
        lines.append(f"| Within hard cap | {budget.get('within_hard_cap')} |")
        lines.append("")

    lines.append("## Load order")
    lines.append("")
    lines.append(
        f"Fallback archives: {len(plan.archive_order)}; "
        f"content: {len(plan.content_order)}; "
        f"groundcover: {len(plan.groundcover_order)}."
    )
    if plan.layer_order:
        lines.append("")
        lines.append("Ordered target layers: " + ", ".join(
            f"`{item['target_relative']}` ({item['kind']})"
            for item in plan.layer_order[:16]
        ) + (" ..." if len(plan.layer_order) > 16 else ""))
    if plan.archive_order:
        lines.append("")
        lines.append("Archives in declared order: " + ", ".join(
            f"`{item['name']}`" for item in plan.archive_order
        ))
    if plan.content_order:
        lines.append("")
        lines.append(
            "Content order: "
            + ", ".join(f"`{item['name']}`" for item in plan.content_order[:12])
            + (" ..." if len(plan.content_order) > 12 else "")
        )
    if plan.groundcover_order:
        lines.append("")
        lines.append(
            "Groundcover order: "
            + ", ".join(f"`{item['name']}`" for item in plan.groundcover_order[:12])
            + (" ..." if len(plan.groundcover_order) > 12 else "")
        )
    lines.append("")

    collisions = plan.collisions
    if collisions:
        lines.append("## Target collision check")
        lines.append("")
        lines.append(f"Filesystem mode: `{collisions.get('filesystem_mode')}`  ")
        lines.append(f"Distinct target paths: {collisions.get('checked_paths')}  ")
        lines.append(
            f"Exact collisions: {len(collisions.get('exact_collisions', []))}; "
            f"case-variant groups: {len(collisions.get('case_groups', []))}; "
            f"file/directory conflicts: "
            f"{len(collisions.get('prefix_conflicts', []))}"
        )
        lines.append("")

    coverage = plan.hash_coverage
    if coverage:
        lines.append("## Hash coverage")
        lines.append("")
        lines.append("| Measure | Value |")
        lines.append("|---|---|")
        lines.append(f"| Mode | `{coverage.get('mode')}` |")
        lines.append(f"| Entries | {coverage.get('entries')} |")
        lines.append(f"| Verified | {coverage.get('verified')} |")
        lines.append(f"| Matched | {coverage.get('matched')} |")
        lines.append(f"| Missing declared hash | {coverage.get('missing_hash')} |")
        lines.append(f"| Mismatches | {len(coverage.get('mismatched', []))} |")
        lines.append(f"| Missing files | {len(coverage.get('missing_files', []))} |")
        lines.append("")

    if plan.excluded_engine_assets:
        lines.append("## Excluded desktop engine assets")
        lines.append("")
        lines.append(
            f"{len(plan.excluded_engine_assets)} PC engine-owned asset(s) are never "
            "transferred; the Android app provides its own resources."
        )
        lines.append("")
        for item in plan.excluded_engine_assets[:10]:
            lines.append(
                f"- `{item['relative_path']}` ({item['kind']}, {item['bytes']} bytes): "
                f"{item['reason']}"
            )
        if len(plan.excluded_engine_assets) > 10:
            lines.append(f"- ... {len(plan.excluded_engine_assets) - 10} more")
        lines.append("")

    if plan.omission_requests:
        lines.append("## Deferred omission requests")
        lines.append("")
        lines.append(
            f"{len(plan.omission_requests)} requested omission(s) are not applied; "
            "every row is retained until device proof exists."
        )
        lines.append("")
        for item in plan.omission_requests:
            lines.append(
                f"- `{item['relative_path']}` ({item['bytes']} bytes); "
                f"authorization present: {item['authorization_present']}; "
                f"applied: false"
            )
        lines.append("")

    projection = plan.shadow_projection
    if projection:
        lines.append("## Shadow omission projection (conditional only)")
        lines.append("")
        lines.append(
            f"Target folding mode: `{projection.get('target_filesystem_mode')}`; "
            f"structural candidates: {projection.get('conditional_count', 0)}; "
            f"fully eligible: {projection.get('eligible_count', 0)}; "
            f"no omission applied: true"
        )
        lines.append("")
        if projection.get("candidates"):
            lines.append("| Shadowed asset | Winner | Missing proof |")
            lines.append("|---|---|---|")
            for item in projection["candidates"][:20]:
                lines.append(
                    f"| `{item['relative_path']}` | "
                    f"`{item['winner_relative_path']}` | "
                    f"{', '.join(item['required_proofs']) or 'none'} |"
                )
            lines.append("")
        withheld = projection.get("withheld") or []
        if withheld:
            lines.append(f"{len(withheld)} shadowed row(s) are withheld from the projection:")
            for item in withheld[:10]:
                lines.append(
                    f"- `{item['relative_path']}`: "
                    f"{', '.join(item['disqualifiers'])}"
                )
            lines.append("")

    lines.append("## Layer size account")
    lines.append("")
    account = plan.size_account
    if account:
        lines.append("| Measure | Value |")
        lines.append("|---|---|")
        lines.append(f"| Files | {account.get('files')} |")
        lines.append(f"| Baseline (all source copies) | {_gib(account.get('baseline_bytes'))} |")
        lines.append(f"| Staged (validated transforms applied) | {_gib(account.get('staged_bytes'))} |")
        lines.append(f"| Projected (planning records only) | {_gib(account.get('projected_bytes'))} |")
        lines.append(f"| Physical unique source | {_gib(account.get('physical_unique_bytes'))} |")
        lines.append(f"| Physical alias extra copies | {_gib(account.get('alias_extra_bytes'))} |")
        lines.append(
            f"| Whole archive containers | {account.get('container_files')} "
            f"({_gib(account.get('container_bytes'))}, counted once) |"
        )
        lines.append(f"| Transformed files | {account.get('transformed_files')} |")
        lines.append("")
        layers = account.get("layers") or []
        if layers:
            lines.append("| # | Target layer | Kind | Files | Baseline | Staged | Projected | Alias extra |")
            lines.append("|---:|---|---|---:|---:|---:|---:|---:|")
            for position, item in enumerate(layers, start=1):
                lines.append(
                    f"| {position} | `{item['target_relative']}` | {item['kind']} | "
                    f"{item['files']} | {_gib(item['baseline_bytes'])} | "
                    f"{_gib(item['staged_bytes'])} | {_gib(item['projected_bytes'])} | "
                    f"{_gib(item['alias_extra_bytes'])} |"
                )
            lines.append("")
    lines.append("")

    projection = plan.projection
    if projection and projection.get("path"):
        lines.append("## Transform projection (not executed)")
        lines.append("")
        lines.append("| Measure | Value |")
        lines.append("|---|---|")
        lines.append(f"| Source | `{projection.get('path')}` |")
        lines.append(f"| Tier | `{projection.get('tier')}` |")
        lines.append(f"| Baseline | {_gib(projection.get('baseline_bytes'))} |")
        lines.append(f"| Staged | {_gib(projection.get('staged_bytes'))} |")
        lines.append(f"| Projected | {_gib(projection.get('projected_bytes'))} |")
        lines.append(f"| Saved vs baseline | {_gib(projection.get('saved_vs_baseline_bytes'))} |")
        lines.append(f"| Hard cap | {_gib(projection.get('hard_cap_bytes'))} |")
        lines.append(f"| Projection headroom | {_gib(projection.get('headroom_bytes'))} |")
        lines.append(f"| Within hard cap | {projection.get('within_hard_cap')} |")
        lines.append(f"| Unexecuted projected files | {projection.get('unexecuted_files')} |")
        lines.append("")
        if projection.get("within_hard_cap") and projection.get("unexecuted_files"):
            lines.append(
                "The post-transform projection fits the cap, so omission is not "
                "required; the full payload stays blocked until the projected "
                "transforms have validated worker results."
            )
            lines.append("")

    results = plan.transform_results
    if results and results.get("path"):
        lines.append("## Validated worker transform results")
        lines.append("")
        lines.append("| Measure | Value |")
        lines.append("|---|---|")
        lines.append(f"| Source | `{results.get('path')}` |")
        lines.append(f"| Rows read | {results.get('rows_read')} |")
        lines.append(f"| Accepted | {results.get('accepted')} |")
        lines.append(f"| Rejected | {results.get('rejected')} |")
        lines.append(f"| Stage root | `{results.get('transform_root')}` |")
        lines.append(f"| Accepted source bytes | {_gib(results.get('source_bytes'))} |")
        lines.append(f"| Accepted output bytes | {_gib(results.get('applied_bytes'))} |")
        lines.append("")

    lines.append("## Blockers")
    lines.append("")
    if not plan.blockers:
        lines.append("None.")
    for blocker in plan.blockers:
        lines.append(f"- **{blocker.code}**: {blocker.detail}")
        for sample in blocker.samples[:5]:
            lines.append(f"  - `{sample}`")
    lines.append("")

    lines.append("## Warnings")
    lines.append("")
    if not plan.warnings:
        lines.append("None.")
    for warning in plan.warnings:
        lines.append(f"- {warning}")
    lines.append("")

    lines.append("## Limitations")
    lines.append("")
    for limitation in plan.limitations:
        lines.append(f"- {limitation}")
    lines.append("")

    if plan.target_filesystem:
        lines.append("## Target filesystem proof")
        lines.append("")
        lines.append(f"Mode: `{plan.target_filesystem.get('mode')}`  ")
        lines.append(
            f"Probe: {plan.target_filesystem.get('evidence') or 'none'}"
        )
        lines.append("")

    if plan.compatibility:
        lines.append("## Compatibility clearance")
        lines.append("")
        lines.append(
            f"Gate: `{plan.compatibility.get('gate', '')}`; "
            f"source: {plan.compatibility.get('source', '') or 'none'}"
        )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_outputs(plan: StagingPlan, out_dir: str | Path) -> dict[str, str]:
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)
    plan_path = destination / "packaging-plan.json"
    report_path = destination / "packaging-report.md"
    plan_path.write_text(
        json.dumps(plan.to_json(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report_path.write_text(render_report(plan), encoding="utf-8", newline="\n")
    return {"plan": str(plan_path), "report": str(report_path)}
