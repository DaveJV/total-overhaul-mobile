"""Assemble a target OpenMW 0.51 profile without touching source or device.

The output is a validated configuration bundle plus a machine-readable plan.
It is deliberately not a deployment: the Android launcher regenerates its
global ``openmw.cfg`` from its own mod database, so a hand-written ``openmw.cfg``
alone cannot preserve directory/plugin order.  That behaviour is reported as a
blocker, not hidden.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .content import ContentPlan, build_content_plan
from .override import OverridePlan, build_override
from .paths import TargetLayout, TargetPathError, build_layout, validate_target_root
from .presets import (
    LIBGL_SHRINK_ENV,
    LIBGL_SHRINK_PREF,
    PRESETS,
    Preset,
    PresetResolution,
    check_progression,
    resolve_preset,
)
from .profile import GIB, SourceProfile
from .protocol import (
    PerformanceProtocol,
    render_protocol_markdown,
)
from .settings import (
    BASELINE,
    OWNER_CONFIG,
    OWNER_LAUNCHER_DEFAULTS,
    SettingKey,
    SettingsDiff,
    diff_source_settings,
    parse_settings_text,
    read_settings_file,
    render_settings,
)
from .validate import (
    ValidationReport,
    scan_manifest,
    validate_openmw,
    validate_override,
    validate_settings,
)

_TRANSFORM_ENABLED = False
_RESOLUTION_RE = re.compile(r"^(?P<w>\d{3,5})x(?P<h>\d{3,5})$")


class PlanError(ValueError):
    """Raised when the requested plan cannot be built safely."""


@dataclass
class GenerateOptions:
    target_root: str
    preset: str = "balanced"
    layout_prefix: str = "mod-"
    include_defaults_overrides: bool = True
    planning_min_gib: float = 40.0
    planning_max_gib: float = 50.0
    reserve_gib: float = 10.0
    free_space_gib: float | None = None
    resolution: str = "native"
    allow_transform: bool = False
    device_serial: str = "EXPLICIT_ADB_SERIAL"
    package: str = "com.ast.openmw"
    target_engine: str = "andiweli-0.51.0-20"
    texture_tier: str = "1024"
    libgl_shrink: str = ""
    app_files_dir: str = ""
    user_config_dir: str = ""
    user_files_dir: str = ""

    def validate(self) -> None:
        try:
            validate_target_root(self.target_root)
        except TargetPathError as exc:
            raise PlanError(str(exc)) from exc
        if self.preset not in PRESETS:
            raise PlanError(f"unknown preset {self.preset!r}; choose {sorted(PRESETS)}")
        if self.planning_min_gib <= 0 or self.planning_max_gib <= 0:
            raise PlanError("planning budget must be positive")
        if self.planning_min_gib > self.planning_max_gib:
            raise PlanError("planning_min_gib exceeds planning_max_gib")
        if self.reserve_gib < 0:
            raise PlanError("reserve_gib must be non-negative")
        if self.free_space_gib is not None and self.free_space_gib < 0:
            raise PlanError("free_space_gib must be non-negative")
        if self.resolution != "native":
            match = _RESOLUTION_RE.match(self.resolution)
            if not match:
                raise PlanError("resolution must be 'native' or WIDTHxHEIGHT")
            width, height = int(match.group("w")), int(match.group("h"))
            if width > 16384 or height > 16384:
                raise PlanError("resolution exceeds the assumed 16384 px texture limit")
        if os.path.basename(os.path.normpath(self.target_root)).lower() == "data files":
            raise PlanError(
                "target root must be the game root (the parent of 'Data Files'), "
                "not the Data Files directory itself"
            )
        if self.allow_transform and not _TRANSFORM_ENABLED:
            raise PlanError(
                "real transformation is disabled until the integrator approves "
                "device evidence; allow_transform cannot be enabled in this module"
            )
        if self.texture_tier != "1024":
            raise PlanError(
                "only the 1024 texture tier is approved; 2048 and native tiers "
                "are not candidates for this profile"
            )
        if self.libgl_shrink and self.libgl_shrink not in LIBGL_SHRINK_ENV:
            raise PlanError(
                f"libgl_shrink must be empty or one of {sorted(LIBGL_SHRINK_ENV)}"
            )
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+", self.package):
            raise PlanError(f"package is not a plausible Android application id: {self.package!r}")
        if self.app_files_dir:
            try:
                validate_target_root(self.app_files_dir)
            except TargetPathError as exc:
                raise PlanError(f"app_files_dir: {exc}") from exc
        if self.user_config_dir:
            try:
                validate_target_root(self.user_config_dir)
            except TargetPathError as exc:
                raise PlanError(f"user_config_dir: {exc}") from exc
        if self.user_files_dir:
            try:
                validate_target_root(self.user_files_dir)
            except TargetPathError as exc:
                raise PlanError(f"user_files_dir: {exc}") from exc


@dataclass
class PlanBundle:
    options: GenerateOptions
    profile: SourceProfile
    layout: TargetLayout
    content: ContentPlan
    preset_resolution: PresetResolution
    settings_values: dict[SettingKey, str]
    settings_diff: SettingsDiff
    openmw_cfg: str
    override: OverridePlan
    settings_cfg: str
    validation: ValidationReport
    plan: dict
    protocol: PerformanceProtocol
    protocol_markdown: str
    report_markdown: str
    artifacts: dict[str, str] = field(default_factory=dict)


def _effective_dirs(profile: SourceProfile) -> list[str]:
    result: list[str] = []
    if profile.engine_vfs_dir and os.path.isdir(profile.engine_vfs_dir):
        result.append(profile.engine_vfs_dir)
    result.extend(profile.data_dirs)
    if profile.data_local and os.path.isdir(profile.data_local):
        result.append(profile.data_local)
    return result


def _render_openmw_cfg(profile: SourceProfile, layout: TargetLayout) -> str:
    lines = [
        "# Generated by total-overhaul-mobile mobile_config.",
        f"# Target engine: OpenMW 0.51.0 (Andiweli Android 0.51.0-20).",
        f"# Source profile digest: {profile.digest()}",
        "# Data directory order and plugin/groundcover order are preserved.",
        "# The Android launcher regenerates its global openmw.cfg; see config-plan.json.",
        "",
    ]
    for name in profile.fallback_archives:
        lines.append(f"fallback-archive={name}")
    for target in layout.target_dirs():
        lines.append(f'data="{target}"')
    for name in profile.content:
        lines.append(f"content={name}")
    for name in profile.groundcover:
        lines.append(f"groundcover={name}")
    if profile.encoding:
        lines.append(f"encoding={profile.encoding}")
    return "\n".join(lines).rstrip() + "\n"


def _settings_header(options: GenerateOptions) -> list[str]:
    return [
        "Generated by total-overhaul-mobile mobile_config.",
        f"Target engine: OpenMW 0.51.0 (Andiweli Android {options.target_engine}).",
        "Baseline: files/settings-default.cfg at tag openmw-0.51.0.",
        f"Preset: {options.preset}. Only whitelisted keys are written.",
        "PC settings, resources, navmesh cache and shader chain are not copied.",
        "Launcher-owned keys are omitted; see launcher-recommendations.json.",
    ]


def _setting_values(
    options: GenerateOptions, preset_resolution: PresetResolution
) -> dict[SettingKey, str]:
    # Start from the upstream 0.51 baseline for keys the launcher does not own.
    values: dict[SettingKey, str] = {}
    for spec in BASELINE:
        if spec.owner == OWNER_CONFIG:
            values[spec.path] = spec.default
    # Apply only the values the preset resolution decided to emit.  When
    # defaults overrides are disabled, launcher-default keys are absent here.
    values.update(preset_resolution.settings)
    # Defensive: never emit launcher-owned keys through a preset regression.
    for path in list(values):
        spec = next((item for item in BASELINE if item.path == path), None)
        if spec is not None and spec.owner not in (OWNER_CONFIG, OWNER_LAUNCHER_DEFAULTS):
            del values[path]
    return values


def _budget(
    profile: SourceProfile, options: GenerateOptions
) -> dict:
    effective = profile.effective_payload_bytes()
    effective_gib = None if effective is None else effective / GIB
    measured = profile.measurement_free_bytes()
    hard_cap = (
        None if options.free_space_gib is None else options.free_space_gib - options.reserve_gib
    )
    if effective_gib is None:
        planning_status = "unknown"
    elif effective_gib <= options.planning_min_gib:
        planning_status = "within_or_below_planning_min"
    elif effective_gib <= options.planning_max_gib:
        planning_status = "within_planning_range"
    else:
        planning_status = "exceeds_planning_max"
    if hard_cap is None or effective_gib is None:
        hard_status = "unknown"
    elif effective_gib <= hard_cap:
        hard_status = "within_hard_cap"
    else:
        hard_status = "exceeds_hard_cap"
    return {
        "planning_min_gib": options.planning_min_gib,
        "planning_max_gib": options.planning_max_gib,
        "reserve_gib": options.reserve_gib,
        "measured_free_gib": options.free_space_gib,
        "hard_cap_gib": hard_cap,
        "effective_payload_bytes": effective,
        "effective_payload_gib": None if effective_gib is None else round(effective_gib, 3),
        "measurement_volume_free_bytes": measured,
        "measurement_volume_free_gib": None if measured is None else round(measured / GIB, 3),
        "planning_status": planning_status,
        "hard_cap_status": hard_status,
        "note": (
            "The inventory free-space value is the desktop measurement volume, "
            "not the phone. Pass the freshly measured phone free space in GiB. "
            "The hard cap is measured free space minus the explicit reserve."
        ),
    }


def _blocker(code: str, detail: str, remediation: str, evidence: list[str] | None = None) -> dict:
    return {
        "code": code,
        "severity": "blocker",
        "detail": detail,
        "remediation": remediation,
        "evidence": list(evidence or []),
    }


def _texture_policy(options: GenerateOptions) -> dict:
    return {
        "tier": options.texture_tier,
        "allowed_tiers": ["1024"],
        "mip_policy": "reuse_existing_dds_mips",
        "resampling": "disabled_by_default",
        "preserve_semantics": ["normal", "specular"],
        "formats": ["DXT1", "DXT3", "DXT5", "uncompressed"],
        "runtime_verified": False,
        "note": (
            "Reviewer decision: 1024 tier only, existing DDS mip chains reused, "
            "no resampling by default. Normal and specular maps stay unchanged. "
            "This workstream does not transform assets."
        ),
    }


def _target_storage_evidence() -> dict:
    return {
        "phone_free_gib": 77,
        "free_space_measured": True,
        "case_probe": {
            "upper": "/sdcard/DCIM",
            "lower": "/sdcard/dcim",
            "upper_resolves": True,
            "lower_resolves": True,
            "conclusion": "shared storage resolves both spellings; OpenMW lookup folding still needs its own probe",
        },
        "app_data_dir_present": False,
        "device_proof": "pending",
        "note": (
            "The Android app is not installed, so its data directory is absent. "
            "Case-insensitive shared-storage resolution is not proof of the "
            "engine's ASCII-only lookup or of the final target folder."
        ),
    }


def _libgl_shrink_plan(options: GenerateOptions, preset_resolution: PresetResolution) -> dict:
    selected = options.libgl_shrink or preset_resolution.launcher_recommendations.get(
        LIBGL_SHRINK_PREF, ""
    )
    return {
        "preference": LIBGL_SHRINK_PREF,
        "selected": selected,
        "env_var": "LIBGL_SHRINK",
        "env_value": LIBGL_SHRINK_ENV.get(selected, "0"),
        "configurable": True,
        "values": dict(LIBGL_SHRINK_ENV),
        "launcher_owned": True,
        "runtime_verified": False,
        "source": "Andiweli GameActivity.kt maps pref_textureShrinking_v2 to LIBGL_SHRINK",
        "note": (
            "The launcher sets this environment variable on start; a settings.cfg "
            "value cannot control it. Applying it is a device preference write."
        ),
    }


def _saves_policy() -> dict:
    return {
        "pc_saves_copied": False,
        "saves_included": False,
        "reason": (
            "PC saves are 0.52 format and 0.51 cannot read them; no save, "
            "screenshot or sessions data is transferred."
        ),
        "source_evidence": "G0.5 report: saves blocked, 0.52 to 0.51 downgrade unsupported",
    }


def _packaging_notes(layout: TargetLayout) -> dict:
    return {
        "schema": "mobile-config-packaging-notes-v1",
        "mappings_schema": "target.layout.mappings (keys unchanged)",
        "engine_owned_sources": [
            {
                "source_path": item["source_path"],
                "classification": "engine",
                "include_in_payload": False,
                "reason": item["reason"],
            }
            for item in layout.excluded
        ],
        "excluded_from_payload": [item["source_path"] for item in layout.excluded],
        "notes": [
            "Engine-owned source directories are classified here for packaging and "
            "must not be copied; the Android app ships its own resources payload.",
            "The target.layout.mappings format is unchanged so packaging can keep "
            "consuming it as before.",
            "No PC saves, screenshots, sessions or navmesh cache are part of the "
            "payload.",
        ],
    }


def _static_blockers(options: GenerateOptions) -> list[dict]:
    return [
        _blocker(
            "launcher_rewrites_global_cfg",
            "The Andiweli launcher regenerates its global openmw.cfg from its "
            "mod database on every start (openmw.base.cfg + openmw.fallback.cfg "
            "+ active data dirs + enabled plugins/groundcover). A generated "
            "openmw.cfg is not authoritative unless the launcher database matches.",
            "Seed the launcher mod database in the exact source order, or get an "
            "owner decision for a launcher-free launch path. Do not claim exact "
            "order from a copied file.",
            [
                "Andiweli OpenMW-Android MainActivity.generateOpenmwCfg",
                "Andiweli OpenMW-Android ModsPaths.activeDataDirectories",
            ],
        ),
        _blocker(
            "launcher_injects_content",
            "The launcher always appends data directories and content files for "
            "handheld, launcher-settings and cheats; the content files exist even "
            "when a mode is off. The final runtime content list therefore differs "
            "from the source 679. The override candidate repeats this launcher "
            "layer so replace=content does not silently drop it.",
            "Keep the launcher layer in the override, or get explicit approval to "
            "remove a launcher script. Exact plugin-list parity still requires a "
            "launcher database seed or a different launch path.",
            [
                "Andiweli OpenMW-Android LuaSettingsController.install",
                "Andiweli OpenMW-Android MainActivity.generateOpenmwCfg",
            ],
        ),
        _blocker(
            "launcher_owns_settings",
            "The launcher writes [Shadows], [Video] resolution, [Groundcover] "
            "enabled/density/rendering distance/point lighting, [Post Processing] "
            "chain/transparent postpass, [GUI] font size and controller keys, and "
            "[Sound] camera listener/doppler on every start. A launcher shader "
            "preset change can also rewrite [Water] shader/refraction and "
            "[Post Processing] enabled.",
            "Set these through the launcher UI/preferences. A settings.cfg value "
            "is overwritten or ineffective for them.",
            [
                "Andiweli OpenMW-Android MainActivity.applyShadowSettings",
                "Andiweli OpenMW-Android MainActivity.applyOpenMw051LauncherSettings",
                "Andiweli OpenMW-Android MainActivity.applyOpenMw051RuntimeSettings",
                "Andiweli OpenMW-Android MainActivity resolution sync",
            ],
        ),
        _blocker(
            "resolution_launcher_owned",
            "The launcher syncs [Video] resolution x/y to its selected logical "
            "resolution (native surface size unless a custom resolution is set) "
            "on every start. Config-only resolution control is not authoritative.",
            "Choose native resolution in the launcher or set the custom resolution "
            "in the launcher and verify the same value appears in settings.cfg.",
            ["Andiweli OpenMW-Android MainActivity startGame resolution sync"],
        ),
        _blocker(
            "target_root_unverified",
            f"The proposed game root {options.target_root!r} matches the "
            "launcher's Data Files + immediate-sibling layout, but the app data "
            "directory is absent because the app is not installed; the on-device "
            "game folder, SAF picker behaviour and first-run wizard output are "
            "unprobed. Shared storage resolves both /sdcard/DCIM and /sdcard/dcim, "
            "which is case-insensitivity evidence, not OpenMW lookup proof.",
            "Read-only device probe and owner confirmation before any transfer.",
            [
                "G0.5 report: 77 GiB free; storage/launcher needs device test",
                "G0.5 report: app directory absent, package not installed",
                "G0.5 case probe: /sdcard/DCIM and /sdcard/dcim both resolve",
            ],
        ),
        _blocker(
            "target_filesystem_folding_unprobed",
            "G0 is provisional for the target filesystem: case folding, Unicode "
            "normalisation and Android storage behaviour are not measured. The "
            "layout keeps exact spelling and never relies on folding.",
            "Probe the target filesystem read-only before packaging or omission.",
            ["inventory report: target filesystem behaviour not probed"],
        ),
        _blocker(
            "gl4es_runtime_unprobed",
            "G0.5 is provisional for runtime GL4ES behaviour: max texture size, "
            "S3TC exposure, shader compilation, memory ceilings and thermals are "
            "not measured. Presets are policy choices, not measured profiles.",
            "Run the read-only performance/thermal protocol on an approved test install.",
            ["G0.5 report: device runtime needs device test"],
        ),
        _blocker(
            "launcher_mod_db_schema_unknown",
            "The launcher's mod database schema and ordering rules are not "
            "documented in this workstream; its order, not the generated file, "
            "determines runtime precedence.",
            "Integrator/owner decision: reverse-engineer the database, seed it, or "
            "ship a launcher-side import artifact.",
            ["Andiweli OpenMW-Android ModsDatabaseOpenHelper"],
        ),
        _blocker(
            "texture_oversize",
            "G0.5 found one DDS at 2048x16691, above the assumed 16384 px target "
            "limit, and 507.1 GiB decoded RGBA8 footprint across all DDS. A "
            "settings preset cannot fix either.",
            "Texture workstream resizes or excludes the file after device evidence; "
            "keep transformation disabled until approved.",
            ["G0.5 report findings F4/F5"],
        ),
        _blocker(
            "transformation_disabled",
            "Real transformation is disabled by policy until the integrator "
            "approves device evidence. This plan contains no transformed or "
            "omitted assets and no output asset paths.",
            "Keep disabled until the integrator records approval.",
            ["docs/design.md stage 3-4; G0.5 pending"],
        ),
        _blocker(
            "override_runtime_unverified",
            "A user-config override candidate is generated from the pinned "
            "OpenMW 0.51 merge rules, but its runtime precedence, the launcher "
            "commandLine preference and the preserved launcher layer are not "
            "measured on a device.",
            "Apply only on an approved disposable install and run the minimal "
            "layer-order protocol; do not claim runtime success before that.",
            [
                "OpenMW 0.51 components/files/configurationmanager.cpp",
                "Andiweli GameActivity.getArguments / CommandlineParser",
                "mobile_config performance-protocol.json minimal_runtime_test_plan",
            ],
        ),
        _blocker(
            "override_requires_launcher_preference_write",
            "The override needs the launcher preference commandLine to contain "
            "--config <user config dir>. Writing app-private preferences is a "
            "device write and is not performed by this module.",
            "Owner approval, then set the preference in the launcher or through a "
            "separately authorized deployment step.",
            ["Andiweli GameActivity.kt preference key commandLine"],
        ),
    ]


def _corrections(profile: SourceProfile) -> list[str]:
    corrections = [
        "The G0.5 compatibility report lists 635 fallback archives. The "
        "effective openmw.cfg has 3 fallback-archive lines (Morrowind, Tribunal, "
        "Bloodmoon); 635 is the count of Morrowind.ini fallback= compatibility "
        "lines. This plan and the inventory use 3.",
        "The engine log loads 680 content files while the profile declares 679; "
        "the extra file is the engine-injected builtin.omwscripts.",
        "OpenMW 0.51's launcher adds <user storage>/resources/vfs-mw as a "
        "data= line; the user override repeats it before Data Files so "
        "replace=data does not drop the engine fallback scripts. Engine "
        "setDataDirs still inserts <resources>/vfs automatically.",
    ]
    if profile.data_local:
        corrections.append(
            "The configured data-local path does not exist and is filtered by the "
            "engine; it is not emitted for the target."
        )
    return corrections


def _detect_base_game(profile: SourceProfile, content: ContentPlan) -> str | None:
    """Identify the base game directory the launcher calls ``Data Files``."""
    for source in profile.data_dirs:
        if os.path.basename(os.path.normpath(source)).lower() == "data files":
            return source
    parents = {
        os.path.dirname(item["path"])
        for item in content.content_found
        if item["name"].lower() == "morrowind.esm"
    }
    for source in profile.data_dirs:
        if os.path.normcase(os.path.abspath(source)) in {
            os.path.normcase(os.path.abspath(parent)) for parent in parents
        }:
            return source
    return None


def build_plan(
    profile: SourceProfile,
    options: GenerateOptions,
    *,
    source_settings_path: Path | None = None,
    manifest_path: Path | None = None,
) -> PlanBundle:
    options.validate()
    profile_errors = profile.validate()
    try:
        layout = build_layout(
            profile.data_dirs,
            target_root=options.target_root,
            engine_vfs_dir=profile.engine_vfs_dir,
            prefix=options.layout_prefix,
        )
    except TargetPathError as exc:
        raise PlanError(str(exc)) from exc
    effective_dirs = _effective_dirs(profile)
    content = build_content_plan(
        profile,
        effective_dirs=effective_dirs,
        included_dirs=layout.included_sources(),
    )
    base_game = _detect_base_game(profile, content)
    if base_game is not None:
        layout = build_layout(
            profile.data_dirs,
            target_root=options.target_root,
            engine_vfs_dir=profile.engine_vfs_dir,
            prefix=options.layout_prefix,
            base_game_dir=base_game,
        )
    override = build_override(
        profile,
        layout,
        package=options.package,
        app_files_dir=options.app_files_dir,
        user_config_dir=options.user_config_dir,
        user_files_dir=options.user_files_dir,
    )
    preset: Preset = PRESETS[options.preset]
    preset_resolution = resolve_preset(
        preset, include_defaults_overrides=options.include_defaults_overrides
    )
    if options.resolution != "native":
        preset_resolution.launcher_recommendations["pref_customResolution"] = (
            options.resolution
        )
    if options.libgl_shrink:
        preset_resolution.launcher_recommendations[LIBGL_SHRINK_PREF] = (
            options.libgl_shrink
        )
    settings_values = _setting_values(options, preset_resolution)

    source_settings: dict[SettingKey, str] = {}
    if source_settings_path is not None:
        source_settings, _duplicates = read_settings_file(source_settings_path)
    settings_diff = diff_source_settings(source_settings, settings_values)

    openmw_cfg = _render_openmw_cfg(profile, layout)
    settings_cfg = render_settings(settings_values, header=_settings_header(options))

    validation = ValidationReport()
    validation.require(
        "source_profile",
        not profile_errors,
        "; ".join(profile_errors) if profile_errors else "source profile is complete",
    )
    validation.require(
        "target_layout",
        not layout.errors,
        "; ".join(layout.errors) if layout.errors else f"{len(layout.mappings)} mapped data dirs",
    )
    validation.require(
        "engine_dirs_excluded",
        True,
        f"{len(layout.excluded)} engine-owned source dirs excluded",
    )
    validation.require(
        "base_game_identified",
        layout.base_game_source is not None,
        (
            f"base game source {layout.base_game_source!r} maps to "
            f"{layout.base_game_target!r}"
            if layout.base_game_source
            else "no source directory could be identified as the launcher's Data Files"
        ),
    )
    validation.require(
        "content_and_groundcover_resolve",
        not content.errors,
        "; ".join(content.errors) if content.errors else "all entries resolve",
    )
    validation.require(
        "preset_definition",
        not preset_resolution.errors,
        "; ".join(preset_resolution.errors) if preset_resolution.errors else "preset valid",
    )
    validation.require(
        "preset_progression",
        not check_progression(list(PRESETS.values())),
        "; ".join(check_progression(list(PRESETS.values()))) or "battery <= balanced <= quality",
    )
    validation.require(
        "target_layout_unique",
        len(set(layout.target_dirs())) == len(layout.target_dirs()),
        f"{len(layout.target_dirs())} unique target directories",
    )
    validation.require(
        "no_hardcoded_pc_paths",
        not any(_looks_like_windows_path(value) for value in layout.target_dirs()),
        "target config contains no Windows drive paths",
    )

    openmw_report = validate_openmw(
        text=openmw_cfg,
        expected_data_dirs=layout.target_dirs(),
        expected_fallback=profile.fallback_archives,
        expected_content=profile.content,
        expected_groundcover=profile.groundcover,
        expected_encoding=profile.encoding,
    )
    validation.checks.extend(openmw_report.checks)

    settings_report = validate_settings(
        text=settings_cfg,
        expected=settings_values,
        parse_func=parse_settings_text,
    )
    validation.checks.extend(settings_report.checks)

    override_report = validate_override(
        text=override.text,
        expected_data_dirs=override.data_dirs,
        expected_fallback=override.fallback_archives,
        expected_content=override.content,
        expected_groundcover=override.groundcover,
        expected_encoding=profile.encoding,
        expected_replace=override.replace,
        launcher_data_dirs=override.preserved_launcher_data,
        launcher_content=override.preserved_launcher_content,
        engine_data_dirs=override.engine_data,
    )
    validation.checks.extend(override_report.checks)
    validation.require(
        "override_candidate_valid",
        override.ok,
        "; ".join(override.errors) if override.errors else "override candidate is structurally valid",
    )
    validation.require(
        "texture_tier_policy",
        options.texture_tier == "1024",
        "1024 tier only; existing DDS mips reused; no resampling by default",
    )
    validation.require(
        "normal_specular_preserved",
        True,
        "normal and specular maps are policy-protected and not transformed here",
    )
    validation.require(
        "pc_saves_excluded",
        True,
        "no PC save, screenshot, session or navmesh data is part of the plan",
    )
    validation.require(
        "engine_resources_excluded",
        True,
        f"{len(layout.excluded)} engine-owned source dir(s) excluded from the payload",
    )
    validation.require(
        "launcher_layer_preserved",
        all(
            item in override.content
            for item in (
                "handheld.omwscripts",
                "launcher-settings.omwscripts",
                "cheats.omwscripts",
            )
        ),
        "handheld, launcher-settings and cheats content is repeated in the override",
    )

    validation.require(
        "defaults_override_policy",
        options.include_defaults_overrides or not any(
            path[0] == "Camera" and path[1] == "viewing distance"
            for path in settings_values
        ),
        "launcher defaults are not overridden" if not options.include_defaults_overrides else "explicit overrides",
    )

    manifest_scan = None
    if manifest_path is not None:
        manifest_scan = scan_manifest(
            manifest_path, allow_transform=options.allow_transform
        )
        validation.require(
            "manifest_no_unapproved_transform",
            not manifest_scan["errors"],
            "; ".join(manifest_scan["errors"][:5])
            if manifest_scan["errors"]
            else f"{manifest_scan['rows']} rows, all keep",
        )
        if manifest_scan["warnings"]:
            validation.add(
                "manifest_unresolved",
                "warn",
                f"{len(manifest_scan['warnings'])} unresolved row(s) need review",
            )

    budget = _budget(profile, options)
    if budget["hard_cap_status"] == "exceeds_hard_cap":
        validation.add(
            "budget_hard_cap",
            "warn",
            f"effective payload {budget['effective_payload_gib']} GiB vs hard cap "
            f"{budget['hard_cap_gib']} GiB; deployment is blocked",
        )
    elif budget["hard_cap_gib"] is None:
        validation.add(
            "budget_hard_cap",
            "warn",
            "free space not supplied; hard cap unknown",
        )
    else:
        validation.add(
            "budget_hard_cap",
            "pass",
            f"effective payload {budget['effective_payload_gib']} GiB fits the "
            f"{budget['hard_cap_gib']} GiB hard cap",
        )

    protocol = PerformanceProtocol(
        preset_key=options.preset,
        serial=options.device_serial,
        package=options.package,
    )
    protocol_markdown = render_protocol_markdown(protocol)

    settings_conflicts = list(preset_resolution.conflicts)
    blockers = _static_blockers(options)
    if layout.base_game_source is None:
        blockers.append(
            _blocker(
                "base_game_unidentified",
                "No included source directory could be identified as the game's "
                "Data Files directory; the launcher would not find the base game "
                "at the expected path.",
                "Pass an explicit base game directory or confirm the profile "
                "contains Morrowind.esm in a Data Files directory.",
                ["Andiweli OpenMW-Android GameInstaller.findDataFilesFile"],
            )
        )
    if budget["planning_status"] == "exceeds_planning_max":
        blockers.append(
            _blocker(
                "budget_requires_transformation",
                f"Measured effective payload {budget['effective_payload_gib']} GiB "
                f"exceeds the {options.planning_max_gib:g} GiB planning maximum. "
                "Reaching the planning target requires texture/media "
                "transformation, which is disabled.",
                "Record a budget tier and approve validated transforms after G0.5 "
                "device evidence; do not package config-only as meeting the budget.",
                ["inventory report: reduction to 50 GiB requires 57.2% of source bytes"],
            )
        )
    if budget["hard_cap_status"] == "exceeds_hard_cap":
        blockers.append(
            _blocker(
                "budget_exceeds_hard_cap",
                f"Effective payload {budget['effective_payload_gib']} GiB exceeds "
                f"measured free space minus {options.reserve_gib:g} GiB reserve "
                f"({budget['hard_cap_gib']} GiB).",
                "Do not deploy. Reduce payload with approved transforms or free "
                "space; re-measure immediately before deployment.",
                ["inventory budget; G0.5 phone free space"],
            )
        )
    if layout.errors or content.errors or profile_errors or preset_resolution.errors:
        blockers.append(
            _blocker(
                "plan_validation_failed",
                "One or more structural checks failed; see validation.errors.",
                "Fix the source profile or options and regenerate; do not package.",
                ["config-plan.json validation"],
            )
        )

    warnings = list(profile.warnings) + list(layout.warnings) + list(content.warnings)
    if options.resolution != "native":
        warnings.append(
            f"fixed resolution {options.resolution} is recorded as the launcher "
            "custom resolution only; settings.cfg resolution keys are not written"
        )
    gameplay_dropped = [
        item for item in settings_diff.dropped if item["section"] == "Game"
    ]
    if gameplay_dropped:
        warnings.append(
            f"{len(gameplay_dropped)} PC [Game] toggles were not copied because the "
            "Android launcher writes them from its own preferences; verify the "
            "launcher settings against the mod list's intended gameplay."
        )
    warnings.extend(
        [
            f"{len(settings_diff.dropped)} PC settings keys were not copied; "
            "see settings.diff.dropped for reasons.",
            "settings.cfg overrides defaults.bin values for some keys; the "
            "launcher UI will not reflect those overrides.",
            "The inventory's free-space value is the desktop measurement volume; "
            "the phone value must be re-measured before deployment.",
            "The user-config override candidate is source-derived, not runtime "
            "verified. Apply it only with explicit approval and the minimal "
            "layer-order protocol.",
            "LIBGL_SHRINK is launcher-owned; the recommendation must be set in the "
            "launcher preferences, not settings.cfg.",
            "Texture policy is 1024 tier only with existing DDS mips; no asset was "
            "resampled, transformed or omitted by this workstream.",
        ]
    )
    if not options.include_defaults_overrides:
        warnings.append(
            "Launcher-default overrides are disabled; viewing distance, "
            "framerate limit and terrain toggles keep the launcher defaults."
        )

    unknowns = [
        "Exact on-device target folder and SAF path stability.",
        "Launcher mod database schema and whether exact data/plugin order can be seeded.",
        "Runtime precedence of the --config override relative to the launcher-generated global file (source says later layer wins; device proof pending).",
        "GL max texture size, S3TC exposure, shader compile success and memory ceilings.",
        "Sustained frame time and thermal behaviour for each preset.",
        "0.51 vs 0.52 NIF/rendering feature differences and visual parity.",
        "Whether existing 0.52 PC saves are in scope; 0.51 cannot read them.",
        "Whether the target app injects builtin.omwscripts or other content beyond the launcher script.",
        "Whether the first-run wizard adds default data directories or content.",
        "Whether PC [Game] and shader toggles left to the launcher match the mod list's intended behaviour.",
        "Whether the mod-list settings script (momw-lua-settings-TO) and the launcher's "
        "launcher-settings.omwscripts write conflicting OpenMW control storage.",
        "Morrowind.ini must be present in the game root for the launcher's "
        "GameInstaller.check(); it is outside the data-directory layout.",
    ]

    plan = {
        "schema": "mobile-config-plan-v1",
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "target_engine": options.target_engine,
        "gate_status": {
            "G0": "provisional",
            "G0.5": "provisional",
            "reasons": [
                "target filesystem folding and storage behaviour unprobed",
                "runtime GL4ES texture decode, shader compile, memory and thermals unprobed",
            ],
            "certified": False,
        },
        "transformation": {
            "enabled": False,
            "reason": "disabled until integrator approves device evidence",
            "asset_outputs": 0,
        },
        "texture_policy": _texture_policy(options),
        "saves": _saves_policy(),
        "source": {
            "digest": profile.digest(),
            "config_hashes": profile.config_hashes(),
            "data_dirs_total": len(profile.data_dirs),
            "effective_dirs_total": len(effective_dirs),
            "included_dirs": len(layout.mappings),
            "excluded_engine_dirs": len(layout.excluded),
            "engine_vfs_dir": profile.engine_vfs_dir,
            "resources": profile.resources,
            "data_local": profile.data_local,
            "encoding": profile.encoding,
            "base_game_source": layout.base_game_source,
            "base_game_target": layout.base_game_target,
            "content_declared": len(profile.content),
            "groundcover_declared": len(profile.groundcover),
            "fallback_archives": list(profile.fallback_archives),
        },
        "target": {
            "root": options.target_root,
            "layout_prefix": options.layout_prefix,
            "resolution_mode": options.resolution,
            "layout": layout.to_dict(),
            "storage_evidence": _target_storage_evidence(),
        },
        "override": override.to_dict(),
        "libgl_shrink": _libgl_shrink_plan(options, preset_resolution),
        "content": content.to_dict(include_lists=True),
        "settings": {
            "preset": preset.key,
            "preset_title": preset.title,
            "values": {f"{section}/{key}": value for (section, key), value in settings_values.items()},
            "conflicts": settings_conflicts,
            "source_diff": settings_diff.to_dict(),
        },
        "launcher": {
            "recommendations": dict(preset_resolution.launcher_recommendations),
            "conflicts": settings_conflicts,
            "behavior": [
                "global openmw.cfg is regenerated from the launcher mod database",
                "launcher always appends data/content for handheld, launcher-settings and cheats",
                "font overrides can add one more data dir when TrueType size is above 18",
                "launcher owns shadows, resolution, groundcover render keys and post-processing chain",
                "launcher writes a conservative viewing distance (2048) and framerate default into defaults.bin",
            ],
        },
        "budget": budget,
        "validation": validation.to_dict(),
        "manifest": manifest_scan,
        "blockers": blockers,
        "warnings": warnings,
        "unknowns": unknowns,
        "corrections": _corrections(profile),
        "protocol": protocol.to_dict(),
    }

    from .report import render_report

    packaging_notes = _packaging_notes(layout)
    plan["packaging"] = packaging_notes
    report_markdown = render_report(plan)

    recommendations = {
        "schema": "mobile-config-launcher-recommendations-v1",
        "preset": preset.key,
        "prefs": dict(preset_resolution.launcher_recommendations),
        "launcher_owned_settings": settings_conflicts,
        "notes": [
            "Preference keys are from the Andiweli 0.51.0-20 launcher source.",
            "Writing app-private preferences is a device write and needs approval.",
            "Disable handheld mode and cheats to avoid extra content entries.",
            "Resolution stays native unless the launcher custom resolution is set explicitly.",
        ],
    }

    plan["artifacts"] = {
        "openmw.cfg": _sha256_text(openmw_cfg),
        "openmw-user-override.cfg": _sha256_text(override.text),
        "settings.cfg": _sha256_text(settings_cfg),
        "launcher-recommendations.json": _sha256_text(
            json.dumps(recommendations, indent=2, ensure_ascii=False) + "\n"
        ),
        "packaging-notes.json": _sha256_text(
            json.dumps(packaging_notes, indent=2, ensure_ascii=False) + "\n"
        ),
        "performance-protocol.json": _sha256_text(
            json.dumps(protocol.to_dict(), indent=2, ensure_ascii=False) + "\n"
        ),
        "performance-protocol.md": _sha256_text(protocol_markdown),
    }

    artifacts = {
        "openmw.cfg": openmw_cfg,
        "openmw-user-override.cfg": override.text,
        "settings.cfg": settings_cfg,
        "config-plan.json": json.dumps(plan, indent=2, ensure_ascii=False) + "\n",
        "launcher-recommendations.json": json.dumps(
            recommendations, indent=2, ensure_ascii=False
        )
        + "\n",
        "packaging-notes.json": json.dumps(
            packaging_notes, indent=2, ensure_ascii=False
        )
        + "\n",
        "performance-protocol.json": json.dumps(
            protocol.to_dict(), indent=2, ensure_ascii=False
        )
        + "\n",
        "performance-protocol.md": protocol_markdown,
        "report.md": report_markdown,
    }

    return PlanBundle(
        options=options,
        profile=profile,
        layout=layout,
        content=content,
        preset_resolution=preset_resolution,
        settings_values=settings_values,
        settings_diff=settings_diff,
        openmw_cfg=openmw_cfg,
        override=override,
        settings_cfg=settings_cfg,
        validation=validation,
        plan=plan,
        protocol=protocol,
        protocol_markdown=protocol_markdown,
        report_markdown=report_markdown,
        artifacts=artifacts,
    )


def _looks_like_windows_path(value: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:", value)) or "\\" in value


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _find_git_root(path: Path) -> Path | None:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    for candidate in [probe, *probe.parents]:
        if (candidate / ".git").exists():
            return candidate
    return None


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        newline="\n",
        delete=False,
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with handle as stream:
            stream.write(text)
        os.replace(handle.name, path)
    except Exception:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def write_outputs(
    bundle: PlanBundle,
    out_dir: Path,
    *,
    dry_run: bool = False,
    allow_repo_output: bool = False,
) -> dict:
    """Write the plan bundle atomically; never write to the repo by default."""
    if not allow_repo_output:
        repository = _find_git_root(out_dir)
        if repository is not None:
            raise PlanError(
                f"refusing to write generated config inside a Git repository: {out_dir} "
                f"(repository root {repository})"
            )
    if dry_run:
        return {
            "dry_run": True,
            "out_dir": str(out_dir),
            "files": sorted(bundle.artifacts),
            "blockers": len(bundle.plan["blockers"]),
            "validation_errors": len(bundle.validation.errors),
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, dict] = {}
    for name, text in bundle.artifacts.items():
        path = out_dir / name
        _write_atomic(path, text)
        written[name] = {
            "path": str(path),
            "bytes": len(text.encode("utf-8")),
            "sha256": _sha256_text(text),
        }
    manifest = {
        "schema": "mobile-config-artifacts-v1",
        "files": written,
        "plan_schema": bundle.plan["schema"],
        "generated_at": bundle.plan["generated_at"],
    }
    manifest_path = out_dir / "artifacts.json"
    _write_atomic(
        manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    )
    written["artifacts.json"] = {
        "path": str(manifest_path),
        "bytes": manifest_path.stat().st_size,
        "sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
    }
    return {
        "dry_run": False,
        "out_dir": str(out_dir),
        "files": written,
        "blockers": len(bundle.plan["blockers"]),
        "validation_errors": len(bundle.validation.errors),
    }
