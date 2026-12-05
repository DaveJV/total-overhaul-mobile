"""Independent validation of generated config artifacts.

Validation parses the rendered files back with the inventory workstream's
engine-faithful parser rules and compares exact ordered lists.  It also guards
against PC leakage, launcher-owned keys and any manifest row that would imply a
real asset transformation while that remains disabled.
"""

from __future__ import annotations

import collections
import json
from dataclasses import dataclass, field
from pathlib import Path

from total_overhaul_mobile.inventory.config import ConfigError, iter_config_entries

from .settings import SettingKey, SPEC_BY_KEY, SettingsError, check_no_pc_leak


@dataclass
class Check:
    name: str
    status: str
    detail: str

    def to_dict(self) -> dict:
        return {"name": self.name, "status": self.status, "detail": self.detail}


@dataclass
class ValidationReport:
    checks: list[Check] = field(default_factory=list)

    @property
    def errors(self) -> list[str]:
        return [
            f"{check.name}: {check.detail}"
            for check in self.checks
            if check.status == "fail"
        ]

    @property
    def warnings(self) -> list[str]:
        return [
            f"{check.name}: {check.detail}"
            for check in self.checks
            if check.status == "warn"
        ]

    def add(self, name: str, status: str, detail: str = "") -> None:
        self.checks.append(Check(name=name, status=status, detail=detail))

    def require(self, name: str, condition: bool, detail: str = "") -> None:
        self.add(name, "pass" if condition else "fail", detail)

    def to_dict(self) -> dict:
        return {
            "checks": [check.to_dict() for check in self.checks],
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def parse_openmw_text(text: str) -> dict:
    """Parse rendered openmw.cfg text with the engine's key semantics."""
    result = {
        "data_dirs": [],
        "fallback_archives": [],
        "content": [],
        "groundcover": [],
        "encoding": "",
        "replace": [],
        "unknown": [],
        "error": None,
    }
    try:
        entries = list(iter_config_entries(text, allow_sections=False))
    except ConfigError as exc:
        result["error"] = str(exc)
        return result
    for key, value in entries:
        if key == "data":
            result["data_dirs"].append(_unquote(value))
        elif key == "fallback-archive":
            result["fallback_archives"].append(_unquote(value))
        elif key == "content":
            result["content"].append(_unquote(value))
        elif key == "groundcover":
            result["groundcover"].append(_unquote(value))
        elif key == "encoding":
            result["encoding"] = value
        elif key == "replace":
            result["replace"].append(value)
        else:
            result["unknown"].append((key, value))
    return result


def validate_openmw(
    *,
    text: str,
    expected_data_dirs: list[str],
    expected_fallback: list[str],
    expected_content: list[str],
    expected_groundcover: list[str],
    expected_encoding: str,
) -> ValidationReport:
    report = ValidationReport()
    parsed = parse_openmw_text(text)
    if parsed["error"]:
        report.add("openmw_parse", "fail", parsed["error"])
        return report
    report.add("openmw_parse", "pass", "rendered config parses as openmw.cfg")

    report.require(
        "data_order",
        parsed["data_dirs"] == expected_data_dirs,
        f"{len(parsed['data_dirs'])} data dirs in target order",
    )
    report.require(
        "fallback_archive_order",
        parsed["fallback_archives"] == expected_fallback,
        f"{len(parsed['fallback_archives'])} fallback archives in source order",
    )
    report.require(
        "content_order",
        parsed["content"] == expected_content,
        f"{len(parsed['content'])} content entries in source order",
    )
    report.require(
        "groundcover_order",
        parsed["groundcover"] == expected_groundcover,
        f"{len(parsed['groundcover'])} groundcover entries in source order",
    )
    report.require(
        "encoding",
        parsed["encoding"] == expected_encoding,
        f"encoding={parsed['encoding']!r}",
    )
    report.require(
        "no_unknown_keys",
        not parsed["unknown"],
        f"{len(parsed['unknown'])} unexpected openmw.cfg keys",
    )
    for forbidden in ("resources", "data-local"):
        report.require(
            f"no_{forbidden.replace('-', '_')}",
            not any(key == forbidden for key, _ in parsed["unknown"]),
            f"{forbidden} is owned by the Android app",
        )
    duplicates = [
        name
        for name, count in collections.Counter(parsed["content"]).items()
        if count > 1
    ]
    report.require(
        "content_not_duplicated",
        not duplicates,
        f"duplicate content entries: {duplicates[:5]}",
    )
    report.require(
        "global_cfg_has_no_replace",
        not parsed["replace"],
        f"replace directives in the launcher global file: {parsed['replace']}",
    )
    return report


def validate_override(
    *,
    text: str,
    expected_data_dirs: list[str],
    expected_fallback: list[str],
    expected_content: list[str],
    expected_groundcover: list[str],
    expected_encoding: str,
    expected_replace: list[str],
    launcher_data_dirs: list[str],
    launcher_content: list[str],
    engine_data_dirs: list[str] | None = None,
) -> ValidationReport:
    """Verify the user-config override candidate, not its runtime effect."""
    report = ValidationReport()
    parsed = parse_openmw_text(text)
    if parsed["error"]:
        report.add("override_parse", "fail", parsed["error"])
        return report
    report.add("override_parse", "pass", "override candidate parses as openmw.cfg")

    report.require(
        "override_replace_directives",
        parsed["replace"] == list(expected_replace),
        f"replace directives in order: {parsed['replace']}",
    )
    report.require(
        "override_no_replace_config",
        "config" not in parsed["replace"],
        "replace=config would discard lower-priority config layers",
    )
    report.require(
        "override_data_order",
        parsed["data_dirs"] == expected_data_dirs,
        f"{len(parsed['data_dirs'])} data dirs including the launcher layer",
    )
    report.require(
        "override_fallback_order",
        parsed["fallback_archives"] == expected_fallback,
        f"{len(parsed['fallback_archives'])} fallback archives",
    )
    report.require(
        "override_content_order",
        parsed["content"] == expected_content,
        f"{len(parsed['content'])} content entries including the launcher layer",
    )
    report.require(
        "override_groundcover_order",
        parsed["groundcover"] == expected_groundcover,
        f"{len(parsed['groundcover'])} groundcover entries",
    )
    report.require(
        "override_encoding",
        parsed["encoding"] == expected_encoding,
        f"encoding={parsed['encoding']!r}",
    )
    report.require(
        "override_no_unknown_keys",
        not parsed["unknown"],
        f"{len(parsed['unknown'])} unexpected keys",
    )
    report.require(
        "override_launcher_content_preserved",
        all(name in parsed["content"] for name in launcher_content),
        "launcher-injected content files are repeated, not silently dropped",
    )
    report.require(
        "override_launcher_data_preserved",
        all(path in parsed["data_dirs"] for path in launcher_data_dirs),
        "launcher-injected data directories are repeated",
    )
    if engine_data_dirs is not None:
        report.require(
            "override_engine_data_preserved",
            all(path in parsed["data_dirs"] for path in engine_data_dirs),
            "OpenMW 0.51 vfs-mw data directory is repeated before the game data",
        )
        report.require(
            "override_engine_data_first",
            parsed["data_dirs"][: len(engine_data_dirs)] == list(engine_data_dirs),
            "engine data directories are the first data entries",
        )
    duplicates = [
        name
        for name, count in collections.Counter(parsed["content"]).items()
        if count > 1
    ]
    report.require(
        "override_content_not_duplicated",
        not duplicates,
        f"duplicate content entries: {duplicates[:5]}",
    )
    forbidden = [
        key
        for key, _ in parsed["unknown"]
        if key in ("resources", "data-local", "user-data", "config")
    ]
    report.require(
        "override_no_engine_or_userdata_keys",
        not forbidden,
        f"engine/user-data keys must stay in the launcher file: {forbidden}",
    )
    save_hits = [
        path
        for path in parsed["data_dirs"] + parsed["content"]
        if "/saves" in path.lower() or path.lower().endswith((".ess", ".omwsave"))
    ]
    report.require(
        "override_no_pc_saves",
        not save_hits,
        f"save paths/content are excluded: {save_hits[:5]}",
    )
    return report


def validate_override_against_plan(plan: dict, text: str) -> ValidationReport:
    """Validate an override file against a ``mobile-config-plan-v1`` mapping.

    The expected data order comes from ``target.layout.mappings`` (the same
    mapping packaging consumes), not from the override block recorded in the
    plan.  This catches a stale or hand-edited override that no longer matches
    the planned target directories.
    """
    try:
        mappings = plan["target"]["layout"]["mappings"]
        content_block = plan["content"]
        override_block = plan["override"]
        expected_mapping = [item["target_path"] for item in mappings]
        expected_content = list(content_block["content"])
        expected_groundcover = list(content_block.get("groundcover") or [])
        expected_fallback = list(content_block.get("fallback_archives") or [])
        engine_data = list(override_block.get("engine_data_dirs") or [])
        launcher_data = list(override_block.get("preserved_launcher_data") or [])
        launcher_content = list(override_block.get("preserved_launcher_content") or [])
        expected_replace = list(override_block.get("replace") or [])
        expected_encoding = str(plan.get("source", {}).get("encoding") or "")
    except (KeyError, TypeError) as exc:
        raise ValueError(f"plan is missing override validation data: {exc}") from exc

    expected_data = list(engine_data)
    for path in expected_mapping:
        if path not in expected_data and path not in launcher_data:
            expected_data.append(path)
    for path in launcher_data:
        if path not in expected_data:
            expected_data.append(path)
    for name in launcher_content:
        if name not in expected_content:
            expected_content.append(name)

    report = validate_override(
        text=text,
        expected_data_dirs=expected_data,
        expected_fallback=expected_fallback,
        expected_content=expected_content,
        expected_groundcover=expected_groundcover,
        expected_encoding=expected_encoding,
        expected_replace=expected_replace,
        launcher_data_dirs=launcher_data,
        launcher_content=launcher_content,
        engine_data_dirs=engine_data,
    )
    parsed = parse_openmw_text(text)
    report.require(
        "override_mapping_count",
        len(parsed["data_dirs"])
        == len(expected_data),
        f"{len(parsed['data_dirs'])} data dirs vs {len(expected_data)} planned",
    )
    drive_leaks = [
        path
        for path in parsed["data_dirs"] + parsed["content"]
        if "\\" in path or (len(path) > 1 and path[1] == ":")
    ]
    report.require(
        "override_no_windows_paths",
        not drive_leaks,
        f"Windows or backslash paths in the override: {drive_leaks[:5]}",
    )
    return report


def validate_settings(
    *,
    text: str,
    expected: dict[SettingKey, str],
    parse_func,
) -> ValidationReport:
    report = ValidationReport()
    try:
        parsed, duplicates = parse_func(text)
    except SettingsError as exc:
        report.add("settings_parse", "fail", str(exc))
        return report
    report.add("settings_parse", "pass", "rendered settings.cfg parses")
    report.require(
        "settings_no_duplicates",
        not duplicates,
        f"duplicate keys: {duplicates}",
    )
    report.require(
        "settings_exact_values",
        parsed == expected,
        f"{len(parsed)} keys; expected {len(expected)}",
    )

    unknown = [path for path in parsed if path not in SPEC_BY_KEY]
    report.require("settings_whitelist", not unknown, f"keys outside whitelist: {unknown}")

    leak_errors = check_no_pc_leak(parsed)
    report.require(
        "settings_no_pc_leak",
        not leak_errors,
        "; ".join(leak_errors) if leak_errors else "no PC-only or launcher-owned keys",
    )

    launcher_keys = [
        path
        for path in parsed
        if path in SPEC_BY_KEY and SPEC_BY_KEY[path].owner not in ("config", "launcher_defaults")
    ]
    report.require(
        "settings_no_ineffective_launcher_keys",
        not launcher_keys,
        f"launcher-owned keys emitted: {launcher_keys}",
    )

    empty_sections = {
        path[0] for path in parsed
    }
    report.require(
        "settings_has_content",
        bool(parsed),
        f"{len(empty_sections)} sections, {len(parsed)} keys",
    )
    return report


def scan_manifest(
    path: Path,
    *,
    allow_transform: bool = False,
    limit: int = 20,
) -> dict:
    """Reject manifest rows that imply an unapproved transformation or omission.

    The inventory manifest is JSON Lines and can be large; rows are streamed.
    """
    stats = {
        "rows": 0,
        "decisions": {},
        "output_rows": 0,
        "errors": [],
        "warnings": [],
    }
    decisions: collections.Counter[str] = collections.Counter()
    with path.open("r", encoding="utf-8") as stream:
        for number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                if len(stats["errors"]) < limit:
                    stats["errors"].append(f"line {number}: invalid JSON: {exc}")
                continue
            if not isinstance(row, dict):
                if len(stats["errors"]) < limit:
                    stats["errors"].append(f"line {number}: row is not a JSON object")
                continue
            stats["rows"] += 1
            decision = row.get("decision")
            decisions[str(decision)] += 1
            if row.get("output_path") or row.get("output_bytes") is not None:
                stats["output_rows"] += 1
                if len(stats["errors"]) < limit:
                    stats["errors"].append(
                        f"line {number}: row already has transformation output fields"
                    )
            if decision in ("transform", "omit"):
                if decision == "transform" and allow_transform:
                    continue
                if len(stats["errors"]) < limit:
                    stats["errors"].append(
                        f"line {number}: decision={decision!r} while real "
                        "transformation is disabled"
                    )
            elif decision == "unresolved":
                if len(stats["warnings"]) < limit:
                    stats["warnings"].append(
                        f"line {number}: unresolved asset requires review"
                    )
    stats["decisions"] = dict(decisions)
    return stats
