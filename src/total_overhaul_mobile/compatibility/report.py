"""Markdown rendering for the G0.5 compatibility audit."""

from __future__ import annotations

from typing import Mapping

from .audit import AuditResult

_STATUS_LABEL = {
    "verified": "verified",
    "needs_device_test": "needs device test",
    "blocked": "blocked",
}


def _table(rows: list[list[str]], header: list[str]) -> str:
    lines = ["| " + " | ".join(header) + " |"]
    lines.append("|" + "|".join("---" for _ in header) + "|")
    for row in rows:
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |")
    return "\n".join(lines)


def render_markdown(
    result: AuditResult,
    title: str = "G0.5 Android compatibility audit",
    context: Mapping[str, str] | None = None,
) -> str:
    """Render an audit result as a private, human-reviewable report."""
    context = dict(context or {})
    profile = result.profile
    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(
        "Status: evidence package only. This report does not self-certify G0.5 "
        "and does not claim device success."
    )
    lines.append("")

    if result.blockers:
        lines.append(f"Blockers: {len(result.blockers)}")
    else:
        lines.append("Blockers: none at source level")
    if result.warnings:
        lines.append(f"Warnings: {len(result.warnings)}")
    lines.append("")

    lines.append("## Target")
    lines.append("")
    lines.append(
        _table(
            [
                ["Profile", profile.key],
                ["Display name", profile.display_name],
                ["Engine", profile.engine_version],
                ["Lua API revision", str(profile.lua_api_revision)],
                ["Post-processing API revision", str(profile.postprocessing_api_revision)],
                ["ABI", profile.abi],
                ["Android SDK", f"min {profile.min_android_sdk} / target {profile.target_android_sdk}"],
                ["Graphics", profile.graphics_backend],
                ["OSG", profile.osg_revision],
                ["FFmpeg", profile.ffmpeg_version],
                ["Save format", profile.save_format],
            ],
            ["Field", "Value"],
        )
    )
    lines.append("")

    if context:
        lines.append("## Inputs")
        lines.append("")
        for key, value in context.items():
            lines.append(f"- **{key}**: {value}")
        lines.append("")

    lines.append("## Capability matrix")
    lines.append("")
    rows = [
        [
            capability.key,
            _STATUS_LABEL.get(capability.status.value, capability.status.value),
            capability.summary,
        ]
        for capability in result.capabilities
    ]
    lines.append(_table(rows, ["Capability", "Status", "Summary"]))
    lines.append("")

    lines.append("## Findings")
    lines.append("")
    if result.findings:
        for finding in result.findings:
            lines.append(f"### {finding.severity.upper()}: {finding.key}")
            lines.append("")
            lines.append(finding.message)
            if finding.remediation:
                lines.append("")
                lines.append(f"Remediation: {finding.remediation}")
            lines.append("")
    else:
        lines.append("No findings.")
        lines.append("")

    lines.append("## Evidence")
    lines.append("")
    for capability in result.capabilities:
        if not capability.evidence:
            continue
        lines.append(f"### {capability.key}")
        for evidence in capability.evidence:
            detail = f" - {evidence.detail}" if evidence.detail else ""
            lines.append(f"- {evidence.claim}: {evidence.source}{detail}")
        lines.append("")

    lines.append("## Unverified")
    lines.append("")
    lines.append(
        "- Anything marked needs device test or blocked above, including GL "
        "extension exposure, shader compilation, install/launch, storage "
        "behaviour, thermals, frame time and save/reload."
    )
    lines.append("- Runtime claims must come from a read-only device probe and "
                 "explicit approval for any install or launch.")
    lines.append("")
    return "\n".join(lines)
