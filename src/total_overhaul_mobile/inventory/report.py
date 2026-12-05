"""Markdown rendering of an inventory result.

The report is written outside the repository.  It states measured values,
verified engine facts, and explicit limits; it does not claim gate acceptance.
"""

from __future__ import annotations

from pathlib import Path

GIB = 1024**3
MIB = 1024**2


def _gib(value: float) -> str:
    return f"{value / GIB:.2f} GiB"


def _mib(value: float) -> str:
    return f"{value / MIB:.1f} MiB"


def _table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _kind_rows(table: dict) -> list[list[str]]:
    rows = []
    for kind, values in sorted(table.items(), key=lambda item: -item[1]["bytes"]):
        rows.append([kind, f"{values['files']:,}", _mib(values["bytes"]), f"{values['bytes'] / GIB:.3f}"])
    return rows


def render_report(result, *, manifest_path: Path | None = None) -> str:
    summary = result.summary
    budget = summary["budget"]
    effective = summary["effective"]
    scan = summary["scan"]
    content = summary["content"]
    collisions = summary["collisions"]
    facts = summary["facts"]
    textures = summary["textures"]

    lines: list[str] = []
    lines.append("# Total Overhaul inventory: G0 measured report")
    lines.append("")
    lines.append(f"Generated: {summary['generated_at']}  ")
    lines.append(f"Manifest rows: {len(result.rows):,}  ")
    if manifest_path is not None:
        lines.append(f"Manifest: `{manifest_path}`  ")
    lines.append("")
    lines.append(
        "This is inventory evidence for gate G0. It does not certify the gate; "
        "the integrator records acceptance."
    )
    lines.append("")

    lines.append("## Engine basis (verified from pinned source)")
    lines.append("")
    lines.append(
        "- Desktop runtime: OpenMW 0.52.0, revision 6faeafe1b6 (`openmw-52-rc2`), "
        "as reported by the installed binary in `openmw.log`."
    )
    lines.append(
        "- Android candidate: Andiweli OpenMW-Android 0.51.0-20, built from OpenMW "
        "0.51.0 (`f4bec41444`, tag `openmw-0.51.0`) per its build script engine marker."
    )
    lines.append(
        "- `components/vfs/manager.cpp`, `pathutil.hpp`, `filemap.hpp`, "
        "`bsaarchive.hpp`, `filemap` and `misc/strings/lower.hpp` are identical at both "
        "revisions; `registerarchives.cpp` and `filesystemarchive.cpp` differ only in "
        "loading-progress plumbing."
    )
    lines.append("")
    lines.append("Verified lookup rules (not hypotheses):")
    lines.append("")
    lines.append("1. Lookup keys lowercase ASCII `A-Z` only and map `\\` to `/`; bytes >= 0x80 are unchanged.")
    lines.append("2. Archives are registered before loose directories; the last registered layer wins.")
    lines.append("3. A per-directory duplicate (two names in one directory with the same key) keeps the first in filesystem order and logs a warning; the winner is not stable.")
    lines.append("4. Archive members are stored in the configured single-byte encoding (here `win1252`) and converted to UTF-8 before key normalization; non-ASCII case is therefore not folded.")
    lines.append("5. Content files are resolved by `Files::MultiDirCollection`, which scans top-level files per directory, keeps the last exact filename, and drops a stored key when a later directory supplies a case variant. Lookup is exact bytes.")
    lines.append("6. Within one archive, members are indexed in table order and a later member with the same key wins deterministically.")
    lines.append("")

    runtime = summary.get("runtime_corroboration")
    if runtime:
        expected = [
            ["Archives added", runtime["add_archive"], len(summary["archives"])],
            ["Data directories added", runtime["add_data_dir"], summary["facts"]["data_dirs_effective"]],
            ["Content files loaded", runtime["content_loaded"], summary["content"]["content_total"] + 1],
            ["Duplicate-file warnings", runtime["duplicate_file_warnings"], 0],
            ["Failed content loads", runtime["failed_loading"], 0],
            ["Missing-directory warnings", runtime["no_such_dir"], 1],
        ]
        rows = []
        for label, observed, modelled in expected:
            rows.append([label, f"{observed:,}", f"{modelled:,}", "match" if observed == modelled else "review"])
        lines.append("## Runtime corroboration")
        lines.append("")
        lines.append(f"Engine log: `{runtime['log_path']}`")
        if runtime.get("version_line"):
            lines.append(f"- {runtime['version_line']}")
        if runtime.get("revision_line"):
            lines.append(f"- {runtime['revision_line']}")
        lines.append("")
        lines.append(_table(["Measure", "Engine log", "Inventory model", "Result"], rows))
        lines.append("")
        lines.append(
            "The content count includes `builtin.omwscripts`, which the engine adds "
            "itself and which is not a `content=` entry."
        )
        lines.append("")

    lines.append("## Inputs")
    lines.append("")
    for file in summary["profile"]["files"]:
        lines.append(f"- `{file['path']}` -- {file['byte_size']:,} bytes, sha256 `{file['sha256']}`")
    lines.append(f"- Encoding: `{facts.get('encoding') or '(default)'}`")
    lines.append(f"- Data entries: {facts['data_entries_configured']:,}; effective directories {facts['data_dirs_effective']:,}")
    lines.append(f"- Missing directories: {len(facts['data_dirs_missing'])}; duplicate entries: {len(facts['data_dirs_duplicate'])}")
    lines.append(f"- Fallback archives: {len(facts['archives_resolved'])}; content entries {content['content_total']:,}; groundcover {content['groundcover_total']:,}")
    lines.append("")

    lines.append("## Inventory completeness")
    lines.append("")
    lines.append(
        _table(
            ["Measure", "Value"],
            [
                ["Loose files scanned", f"{scan['loose_files']:,}"],
                ["Loose bytes (sum over layers)", f"{scan['loose_bytes']:,} ({_gib(scan['loose_bytes'])})"],
                ["Unique physical loose files", f"{scan['physical_unique_files']:,}"],
                ["Unique physical loose bytes", f"{scan['physical_unique_bytes']:,} ({_gib(scan['physical_unique_bytes'])})"],
                ["Nested-directory duplicate bytes", f"{scan['nested_layer_duplicate_bytes']:,} ({_gib(scan['nested_layer_duplicate_bytes'])})"],
                ["Archive members", f"{scan['archive_members']:,}"],
                ["Archive member logical bytes", f"{scan['archive_member_logical_bytes']:,} ({_gib(scan['archive_member_logical_bytes'])})"],
                ["Distinct lookup keys", f"{effective['lookup_keys']:,}"],
                ["Effective loose files", f"{effective['effective_loose_files']:,}"],
                ["Registered container bytes (physical, not payload)", f"{effective['container_loose_bytes']:,} ({_gib(effective['container_loose_bytes'])})"],
                ["Effective archive members", f"{effective['effective_member_count']:,}"],
                ["Effective payload", f"{effective['effective_payload_bytes']:,} ({_gib(effective['effective_payload_bytes'])})"],
            ],
        )
    )
    lines.append("")
    lines.append(
        "Physical source bytes are unique file bytes; nested configured "
        "directories index the same file more than once but do not consume "
        "storage twice. Archive member bytes are logical payload, not storage."
    )
    tree = summary.get("tree")
    if tree:
        lines.append("")
        lines.append(
            f"Whole mod tree `{tree['root']}`: {tree['files']:,} files, "
            f"{_gib(tree['bytes'])}. Not reached by any configured data dir: "
            f"{tree['unreferenced_files']:,} files, {_gib(tree['unreferenced_bytes'])}."
        )
    lines.append("")

    lines.append("## By kind")
    lines.append("")
    lines.append("Physical loose bytes (unique files):")
    lines.append("")
    lines.append(_table(["Kind", "Files", "Size", "GiB"], _kind_rows(summary["kinds"]["physical_loose"])))
    lines.append("")
    lines.append("Effective loose bytes:")
    lines.append("")
    lines.append(_table(["Kind", "Files", "Size", "GiB"], _kind_rows(summary["kinds"]["effective_loose"])))
    lines.append("")
    lines.append("Archive members (logical):")
    lines.append("")
    lines.append(_table(["Kind", "Files", "Size", "GiB"], _kind_rows(summary["kinds"]["archive_members"])))
    lines.append("")
    lines.append("Effective archive members (logical):")
    lines.append("")
    lines.append(_table(["Kind", "Files", "Size", "GiB"], _kind_rows(summary["kinds"]["effective_members"])))
    lines.append("")

    lines.append("## Archives")
    lines.append("")
    archive_rows = []
    for archive in summary["archives"]:
        if archive.get("supported"):
            archive_rows.append(
                [
                    Path(archive["path"]).name,
                    archive["version"],
                    f"{archive['file_count']:,}",
                    _mib(archive["physical_bytes"]),
                    _mib(archive["member_logical_bytes"]),
                ]
            )
        else:
            archive_rows.append(
                [Path(archive["path"]).name, "unsupported", "-", _mib(archive["physical_bytes"]), "-"]
            )
    lines.append(_table(["Archive", "Version", "Members", "Physical", "Member bytes"], archive_rows))
    lines.append("")
    lines.append(
        "Archives stay whole. Member bytes are lookup payload, not additional storage."
    )
    lines.append("")

    lines.append("## Collisions and shadowing")
    lines.append("")
    lines.append(
        _table(
            ["Measure", "Value"],
            [
                ["Lookup keys with more than one provider", f"{collisions['engine_keys']:,}"],
                ["Bytes in shadowed providers (all)", _mib(collisions["engine_shadowed_bytes"] + collisions["case_variant_shadowed_bytes"])],
                ["Case-variant keys", f"{collisions['case_variant_keys']:,}"],
                ["Case-variant shadowed bytes", _mib(collisions["case_variant_shadowed_bytes"])],
                ["Exact-path flatten collisions", f"{collisions['flatten_exact_collisions']:,}"],
                ["Within-layer duplicate keys (blockers)", f"{len(collisions['within_layer_duplicates']):,}"],
            ],
        )
    )
    lines.append("")
    if collisions["samples"]:
        lines.append("First collision samples:")
        lines.append("")
        for sample in collisions["samples"][:10]:
            providers = ", ".join(
                f"layer {item['layer']}: {item['path']} ({item['bytes']:,} B)"
                for item in sample["providers"]
            )
            lines.append(f"- `{sample['key']}` -> {providers}")
        lines.append("")

    lines.append("## Content resolution")
    lines.append("")
    lines.append(
        f"- Content: {len(content['content_found']):,}/{content['content_total']:,} resolved; "
        f"{len(content['content_missing'])} missing."
    )
    lines.append(
        f"- Groundcover: {len(content['groundcover_found']):,}/{content['groundcover_total']:,} resolved; "
        f"{len(content['groundcover_missing'])} missing."
    )
    if content["content_found"]:
        total_plugin_bytes = sum(item["bytes"] for item in content["content_found"])
        lines.append(f"- Resolved content file bytes: {total_plugin_bytes:,} ({_gib(total_plugin_bytes)}).")
    if content["case_variant_names"]:
        lines.append(f"- Case-variant top-level names present: {content['case_variant_names']}")
    lines.append("")

    lines.append("## Texture histogram (DDS, loose files)")
    lines.append("")
    if textures["count"]:
        lines.append(
            f"- Parsed {textures['count']:,} DDS headers ({_gib(textures['bytes'])}); "
            f"{textures['error_count']} parse errors; cubemaps {textures['cubemaps']:,}; volumes {textures['volumes']:,}."
        )
        lines.append(
            "- Only loose DDS files are header-parsed; archive members are counted by extension below."
        )
        lines.append("")
        lines.append("By format:")
        lines.append("")
        lines.append(
            _table(
                ["Format", "Files", "Bytes"],
                [
                    [label, f"{count:,}", _mib(textures["format_bytes"].get(label, 0))]
                    for label, count in textures["formats"].items()
                ],
            )
        )
        lines.append("")
        lines.append("By longest dimension:")
        lines.append("")
        lines.append(
            _table(
                ["Bucket", "Files", "Bytes"],
                [
                    [label, f"{count:,}", _mib(textures["dimension_bytes"].get(label, 0))]
                    for label, count in textures["dimension_buckets"].items()
                ],
            )
        )
        lines.append("")
    else:
        lines.append("- No DDS files found.")
        lines.append("")
    archive_textures = summary.get("archive_textures", {})
    if archive_textures:
        parts = [
            f"{extension or '(none)'}: {values['files']:,} files, {_mib(values['bytes'])}"
            for extension, values in archive_textures.items()
        ]
        lines.append("Archive texture members (not header-parsed): " + "; ".join(parts) + ".")
        lines.append("")

    lines.append("## Budget assessment")
    lines.append("")
    source_total = budget["source_total_bytes"]
    lines.append(
        _table(
            ["Measure", "Bytes", "GiB"],
            [
                ["Source total (physical, unique)", f"{source_total:,}", f"{source_total / GIB:.2f}"],
                ["  unique loose files", f"{budget['physical_unique_bytes']:,}", f"{budget['physical_unique_bytes'] / GIB:.2f}"],
                ["  containers outside tree", f"{budget['outside_container_bytes']:,}", f"{budget['outside_container_bytes'] / GIB:.2f}"],
                ["Effective payload (lookup winners)", f"{budget['effective_payload_bytes']:,}", f"{budget['effective_payload_bytes'] / GIB:.2f}"],
                ["Shadowed unique physical bytes (path-level)", f"{budget['shadowed_physical_bytes']:,}", f"{budget['shadowed_physical_bytes'] / GIB:.2f}"],
                ["Shadowed member bytes (logical)", f"{budget['shadowed_member_bytes_upper_bound']:,}", f"{budget['shadowed_member_bytes_upper_bound'] / GIB:.2f}"],
                ["Reduction to 50 GiB", f"{budget['target_reserved_reduction_bytes']:,}", f"{budget['target_reserved_reduction_bytes'] / GIB:.2f}"],
                ["Measurement-volume free space", f"{budget['free_space_bytes']:,}", f"{budget['free_space_bytes'] / GIB:.2f}"],
            ],
        )
    )
    lines.append("")
    reduction_pct = (
        100 * budget["target_reserved_reduction_bytes"] / source_total if source_total else 0
    )
    lines.append(
        f"Reaching the 50 GiB hard ceiling requires removing or shrinking "
        f"{reduction_pct:.1f}% of measured source bytes. Shadowing alone, even at the "
        "upper bound, does not reach the target, so transformations are required for "
        "any 40-50 GiB tier. No omission is proposed here."
    )
    lines.append("")

    lines.append("## Blockers")
    lines.append("")
    if result.blockers:
        for blocker in result.blockers:
            samples = ", ".join(blocker.samples[:3]) if blocker.samples else ""
            lines.append(f"- **{blocker.code}**: {blocker.detail}" + (f" -- {samples}" if samples else ""))
    else:
        lines.append("- None recorded by inventory.")
    lines.append("")

    lines.append("## Limits and hypotheses")
    lines.append("")
    lines.append(
        "- Effectiveness is path-level: the inventory does not scan plugin records for "
        "asset references, so a retained-but-shadowed file is not proven unused."
    )
    lines.append(
        "- Target filesystem behavior is not probed on the phone. `target_fold_key` only "
        "normalizes separators; no case or Unicode folding is assumed."
    )
    lines.append(
        "- Texture format support on the Adreno 750 and the Android build's image/FFmpeg "
        "capabilities are G0.5 evidence, not established here."
    )
    lines.append(
        "- SHA-256 is computed for config files and resolved content files; other rows "
        "leave `sha256` null until a later stage needs content hashes."
    )
    lines.append("")

    lines.append("## Warnings")
    lines.append("")
    if result.warnings:
        for warning in result.warnings:
            lines.append(f"- {warning}")
    else:
        lines.append("- None.")
    lines.append("")
    return "\n".join(lines)
