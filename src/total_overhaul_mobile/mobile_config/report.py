"""Markdown rendering for the mobile config plan.

The report is private evidence.  It states blockers and unverified items and
does not certify G0, G0.5 or a release gate.
"""

from __future__ import annotations

from typing import Iterable


def _escape(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table(rows: Iterable[list[object]], header: list[str]) -> str:
    lines = ["| " + " | ".join(header) + " |"]
    lines.append("|" + "|".join("---" for _ in header) + "|")
    for row in rows:
        lines.append("| " + " | ".join(_escape(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_report(plan: dict) -> str:
    lines: list[str] = []
    lines.append("# Mobile config plan: OpenMW 0.51.0 Android")
    lines.append("")
    lines.append(
        "Status: evidence package only. G0 and G0.5 remain provisional for the "
        "target filesystem and runtime GL4ES behaviour. This plan does not "
        "certify a release gate and does not claim device success."
    )
    lines.append("")
    lines.append(f"Generated: {plan['generated_at']}")
    lines.append(f"Target engine: `{plan['target_engine']}`")
    lines.append("")

    gate = plan["gate_status"]
    lines.append("## Gate status")
    lines.append("")
    lines.append(
        _table(
            [
                ["G0", gate["G0"], "target filesystem folding/storage unprobed"],
                ["G0.5", gate["G0.5"], "runtime GL4ES texture/shader/memory/thermals unprobed"],
                ["Certified", str(gate["certified"]).lower(), "integrator records acceptance"],
            ],
            ["Gate", "Status", "Reason"],
        )
    )
    lines.append("")
    lines.append(
        "Real transformation is **disabled**: no assets were transformed or "
        "omitted and the plan contains no output asset paths."
    )
    lines.append("")

    source = plan["source"]
    lines.append("## Inputs")
    lines.append("")
    lines.append(
        _table(
            [
                ["Profile digest", source["digest"]],
                ["Config files", ", ".join(sorted(source["config_hashes"])) or "none"],
                ["Data dirs declared", source["data_dirs_total"]],
                ["Effective dirs", source["effective_dirs_total"]],
                ["Mapped target dirs", source["included_dirs"]],
                ["Excluded engine dirs", source["excluded_engine_dirs"]],
                ["Content declared", source["content_declared"]],
                ["Groundcover declared", source["groundcover_declared"]],
                ["Fallback archives", ", ".join(source["fallback_archives"])],
                ["Encoding", source["encoding"]],
            ],
            ["Item", "Value"],
        )
    )
    lines.append("")
    lines.append("Config SHA-256:")
    lines.append("")
    for name, digest in sorted(source["config_hashes"].items()):
        lines.append(f"- `{name}`: `{digest}`")
    lines.append("")

    target = plan["target"]
    layout = target["layout"]
    lines.append("## Target layout")
    lines.append("")
    lines.append(f"Proposed root: `{target['root']}`")
    lines.append("")
    if layout.get("base_game_target"):
        lines.append(f"Base game: `{layout['base_game_target']}`")
        lines.append("")
    lines.append(
        "The Android launcher discovers the base `Data Files` directory plus "
        "each immediate sibling directory. The layout therefore maps the base "
        "game to `<root>/Data Files` and each mod to one ordered "
        "`<root>/<prefix><NNNN>` sibling; nesting would hide directories from "
        "`ModsPaths.allDataDirectories`. Fixed-width numeric suffixes also sort "
        "in source order if the launcher enumerates directory names."
    )
    lines.append("")
    samples = layout["mappings"][:3]
    if samples:
        lines.append(
            _table(
                [
                    [mapping["target_relative"], mapping["label"], mapping["source_path"]]
                    for mapping in samples
                ],
                ["Target", "Label", "Source"],
            )
        )
        lines.append("")
    if layout["excluded"]:
        lines.append(f"Excluded engine-owned dirs: {len(layout['excluded'])}")
        lines.append("")
        for item in layout["excluded"][:5]:
            lines.append(f"- `{item['source_path']}`: {item['reason']}")
        lines.append("")

    storage = target.get("storage_evidence") or {}
    if storage:
        lines.append("### Target storage probe")
        lines.append("")
        lines.append(
            _table(
                [
                    ["Phone free space", f"{storage.get('phone_free_gib')} GiB"],
                    ["App data directory present", str(storage.get("app_data_dir_present")).lower()],
                    ["DCIM case probe", "both /sdcard/DCIM and /sdcard/dcim resolve"],
                    ["Device proof", storage.get("device_proof", "pending")],
                ],
                ["Item", "Value"],
            )
        )
        lines.append("")
        lines.append(storage.get("note", ""))
        lines.append("")

    content = plan["content"]
    lines.append("## Content, groundcover and archives")
    lines.append("")
    lines.append(
        _table(
            [
                ["Content entries", content["content_count"]],
                ["Content resolved", content["content_found"]],
                ["Content missing", len(content["content_missing"])],
                ["Groundcover entries", content["groundcover_count"]],
                ["Groundcover resolved", content["groundcover_found"]],
                ["Groundcover missing", len(content["groundcover_missing"])],
                ["Fallback archives", content["fallback_archive_count"]],
                ["Fallback resolved", len(content["fallback_resolved"])],
                ["Order preserved", str(content["order_preserved"]).lower()],
            ],
            ["Item", "Value"],
        )
    )
    lines.append("")
    if content["content"]:
        lines.append("Content order (first 5, last 5):")
        lines.append("")
        ordered = content["content"]
        for name in ordered[:5]:
            lines.append(f"- `{name}`")
        if len(ordered) > 10:
            lines.append("- ...")
        for name in ordered[-5:]:
            lines.append(f"- `{name}`")
        lines.append("")
    if content["fallback_resolved"]:
        lines.append("Fallback resolution:")
        lines.append("")
        for item in content["fallback_resolved"]:
            lines.append(f"- `{item['name']}` -> `{item['path']}`")
        lines.append("")

    settings = plan["settings"]
    values = settings["values"]
    lines.append("## Graphics preset")
    lines.append("")
    lines.append(f"Preset: **{settings['preset']}** ({settings['preset_title']})")
    lines.append("")
    lines.append(
        f"Resolution mode: **{target.get('resolution_mode', 'native')}** "
        "(resolution x/y are launcher-owned and are not written)."
    )
    lines.append("")

    texture = plan.get("texture_policy") or {}
    if texture:
        lines.append("### Texture policy")
        lines.append("")
        lines.append(
            _table(
                [
                    ["Tier", texture.get("tier")],
                    ["Allowed tiers", ", ".join(texture.get("allowed_tiers", []))],
                    ["Mips", texture.get("mip_policy")],
                    ["Resampling", texture.get("resampling")],
                    ["Preserved semantics", ", ".join(texture.get("preserve_semantics", []))],
                    ["Accepted formats", ", ".join(texture.get("formats", []))],
                    ["Runtime verified", str(texture.get("runtime_verified")).lower()],
                ],
                ["Item", "Value"],
            )
        )
        lines.append("")
        lines.append(texture.get("note", ""))
        lines.append("")

    saves = plan.get("saves") or {}
    if saves:
        lines.append("### Saves policy")
        lines.append("")
        lines.append(
            f"PC saves copied: **{str(saves.get('pc_saves_copied')).lower()}**. "
            f"{saves.get('reason', '')}"
        )
        lines.append("")
    keys = [
        ("Camera", "viewing distance"),
        ("Cells", "preload cell cache max"),
        ("Cells", "target framerate"),
        ("Shaders", "max lights"),
        ("Shaders", "maximum light distance"),
        ("General", "anisotropy"),
        ("Video", "framerate limit"),
        ("Water", "rtt size"),
        ("Navigator", "max nav mesh tiles cache size"),
        ("Navigator", "max navmeshdb file size"),
        ("Sound", "buffer cache max"),
    ]
    rows = []
    for section, key in keys:
        value = values.get(f"{section}/{key}")
        if value is not None:
            rows.append([f"{section}/{key}", value])
    lines.append(_table(rows, ["Setting", "Value"]))
    lines.append("")
    conflicts = settings.get("conflicts") or []
    applied = [item for item in conflicts if item.get("applied_in_settings")]
    omitted = [item for item in conflicts if not item.get("applied_in_settings")]
    lines.append(
        f"Launcher-owned/divergent keys: {len(conflicts)} "
        f"({len(applied)} written with an override, {len(omitted)} omitted)."
    )
    lines.append("")
    if omitted:
        lines.append("Omitted because the launcher rewrites them:")
        lines.append("")
        for item in omitted[:12]:
            lines.append(
                f"- `{item['section']}/{item['key']}` desired `{item['desired']}`: "
                f"{item['effect']}"
            )
        lines.append("")
    if applied:
        lines.append("Written with an explicit override (launcher UI will not reflect):")
        lines.append("")
        for item in applied[:12]:
            lines.append(
                f"- `{item['section']}/{item['key']}` = `{item['desired']}`: "
                f"{item['effect']}"
            )
        lines.append("")

    diff = settings["source_diff"]
    lines.append("### PC settings handling")
    lines.append("")
    lines.append(
        f"PC keys read: {diff['source_total']}. "
        f"Not copied: {diff['dropped_count']}. "
        f"Replaced by preset: {diff['replaced_count']}. "
        f"Same value: {diff['kept_same_count']}."
    )
    lines.append("")
    notable = [
        item
        for item in diff["dropped"]
        if (item["section"], item["key"])
        in {
            ("Navigator", "max navmeshdb file size"),
            ("Post Processing", "chain"),
            ("Video", "resolution x"),
            ("Video", "resolution y"),
            ("Shadows", "shadow map resolution"),
        }
    ]
    if notable:
        lines.append("Notable non-copied PC values:")
        lines.append("")
        for item in notable:
            lines.append(
                f"- `{item['section']}/{item['key']}` = `{item['pc_value']}`: "
                f"{item['reason']}"
            )
        lines.append("")
    notable_replaced = [
        item
        for item in diff["replaced"]
        if (item["section"], item["key"])
        in {
            ("Navigator", "max navmeshdb file size"),
            ("Camera", "viewing distance"),
            ("General", "anisotropy"),
            ("Video", "framerate limit"),
            ("Shaders", "max lights"),
            ("Cells", "preload cell cache max"),
        }
    ]
    if notable_replaced:
        lines.append("Notable PC values replaced by the preset:")
        lines.append("")
        for item in notable_replaced:
            lines.append(
                f"- `{item['section']}/{item['key']}`: `{item['pc_value']}` -> "
                f"`{item['target_value']}` ({item['reason']})"
            )
        lines.append("")

    launcher = plan["launcher"]
    lines.append("## Launcher behaviour")
    lines.append("")
    for item in launcher["behavior"]:
        lines.append(f"- {item}")
    lines.append("")
    recommendations = launcher.get("recommendations") or {}
    if recommendations:
        lines.append("Recommended launcher preferences:")
        lines.append("")
        lines.append(
            _table(
                [[key, value] for key, value in sorted(recommendations.items())],
                ["Preference", "Value"],
            )
        )
        lines.append("")

    override = plan.get("override") or {}
    if override:
        lines.append("## User-config override candidate")
        lines.append("")
        lines.append(
            "Status: source-derived candidate only. Runtime precedence and the "
            "launcher preference are **not** verified on a device."
        )
        lines.append("")
        lines.append(
            _table(
                [
                    ["Mechanism", override.get("mechanism")],
                    ["Command-line preference", override.get("commandline_value")],
                    ["Config directory", override.get("config_dir")],
                    ["Target filename", override.get("target_filename")],
                    ["replace directives", ", ".join(override.get("replace", []))],
                    ["replace=config", str(override.get("replace_config")).lower()],
                    ["Launcher data preserved", ", ".join(override.get("preserved_launcher_data", []))],
                    ["Launcher content preserved", ", ".join(override.get("preserved_launcher_content", []))],
                    ["Runtime verified", str(override.get("runtime_verified")).lower()],
                    ["Device write required", str(override.get("device_write_required")).lower()],
                ],
                ["Item", "Value"],
            )
        )
        lines.append("")
        lines.append("Source evidence:")
        lines.append("")
        for item in override.get("source_evidence", []):
            lines.append(f"- {item}")
        lines.append("")
        lines.append(
            "The override repeats the launcher-injected handheld, launcher-settings "
            "and cheats data/content layer because `replace=content` and "
            "`replace=data` would otherwise remove it. `replace=config` is never "
            "emitted."
        )
        lines.append("")

    shrink = plan.get("libgl_shrink") or {}
    if shrink:
        lines.append("## LIBGL_SHRINK")
        lines.append("")
        lines.append(
            _table(
                [
                    ["Launcher preference", shrink.get("preference")],
                    ["Selected", shrink.get("selected")],
                    ["Environment value", shrink.get("env_value")],
                    ["Configurable", str(shrink.get("configurable")).lower()],
                    ["Launcher owned", str(shrink.get("launcher_owned")).lower()],
                    ["Runtime verified", str(shrink.get("runtime_verified")).lower()],
                ],
                ["Item", "Value"],
            )
        )
        lines.append("")
        lines.append(shrink.get("note", ""))
        lines.append("")

    packaging = plan.get("packaging") or {}
    if packaging:
        lines.append("## Packaging notes")
        lines.append("")
        lines.append(
            f"Engine-owned source directories excluded from the payload: "
            f"{len(packaging.get('engine_owned_sources', []))}. "
            f"Mappings schema: {packaging.get('mappings_schema')}."
        )
        lines.append("")
        for item in packaging.get("engine_owned_sources", []):
            lines.append(
                f"- `{item['source_path']}`: classification `{item['classification']}`, "
                f"include_in_payload={str(item['include_in_payload']).lower()}"
            )
        lines.append("")

    budget = plan["budget"]
    lines.append("## Budget")
    lines.append("")
    lines.append(
        _table(
            [
                ["Planning range", f"{budget['planning_min_gib']:g}-{budget['planning_max_gib']:g} GiB"],
                ["Explicit reserve", f"{budget['reserve_gib']:g} GiB"],
                ["Measured phone free", f"{budget['measured_free_gib']}"],
                ["Hard cap (free - reserve)", f"{budget['hard_cap_gib']}"],
                ["Effective payload", f"{budget['effective_payload_gib']} GiB"],
                ["Planning status", budget["planning_status"]],
                ["Hard-cap status", budget["hard_cap_status"]],
            ],
            ["Item", "Value"],
        )
    )
    lines.append("")
    lines.append(budget["note"])
    lines.append("")

    validation = plan["validation"]
    lines.append("## Validation")
    lines.append("")
    lines.append(
        f"{sum(1 for check in validation['checks'] if check['status'] == 'pass')} passed, "
        f"{sum(1 for check in validation['checks'] if check['status'] == 'fail')} failed, "
        f"{sum(1 for check in validation['checks'] if check['status'] == 'warn')} warnings."
    )
    lines.append("")
    failed = [check for check in validation["checks"] if check["status"] == "fail"]
    if failed:
        lines.append("Failures:")
        lines.append("")
        for check in failed:
            lines.append(f"- **{check['name']}**: {check['detail']}")
        lines.append("")
    passed = [check for check in validation["checks"] if check["status"] == "pass"]
    lines.append("Passed checks:")
    lines.append("")
    for check in passed:
        lines.append(f"- `{check['name']}`: {check['detail']}")
    lines.append("")

    lines.append("## Blockers")
    lines.append("")
    for blocker in plan["blockers"]:
        lines.append(f"### {blocker['code']}")
        lines.append("")
        lines.append(blocker["detail"])
        lines.append("")
        lines.append(f"Remediation: {blocker['remediation']}")
        if blocker.get("evidence"):
            lines.append("")
            lines.append("Evidence: " + "; ".join(blocker["evidence"]))
        lines.append("")

    lines.append("## Unknowns")
    lines.append("")
    for item in plan["unknowns"]:
        lines.append(f"- {item}")
    lines.append("")

    lines.append("## Corrections to prior evidence")
    lines.append("")
    for item in plan["corrections"]:
        lines.append(f"- {item}")
    lines.append("")

    warnings = plan.get("warnings") or []
    if warnings:
        lines.append("## Warnings")
        lines.append("")
        for item in warnings:
            lines.append(f"- {item}")
        lines.append("")

    lines.append("## Limitations")
    lines.append("")
    lines.append(
        "- The module never writes to the source profile, the PC config or the phone."
    )
    lines.append(
        "- Target paths are a proposed mapping; the Android app's actual game-data folder "
        "and first-run wizard output are not verified."
    )
    lines.append(
        "- Presets are policy choices for GL4ES RAM and thermals, not measured device profiles."
    )
    lines.append(
        "- Exact plugin-list parity cannot be claimed while the launcher appends "
        "launcher-settings content and owns the mod database order."
    )
    lines.append(
        "- The 1024 texture tier is policy only; no DDS was resampled, transformed "
        "or omitted here."
    )
    lines.append(
        "- The override candidate is not runtime verified and no launcher "
        "preference was written."
    )
    lines.append(
        "- No device install, launch, transfer, save or thermal test was performed."
    )
    return "\n".join(lines).rstrip() + "\n"
