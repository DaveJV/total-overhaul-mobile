"""Performance and thermal test protocol for the Android profile.

This is a protocol, not a device run.  It names scenarios, read-only probes,
acceptance criteria and stop conditions so the integrator can collect evidence
without guessing.  Any install, launch or file write needs separate approval.
"""

from __future__ import annotations

from dataclasses import dataclass, field

PROTOCOL_VERSION = "1"

DEVICE_REFERENCE = {
    "model": "Samsung SM-S928W (S24 Ultra)",
    "soc": "Qualcomm Snapdragon 8 Gen 3",
    "gpu": "Adreno 750, OpenGL ES 3.2",
    "ram_total_kib": 11350576,
    "storage_free_gib_at_g0_5": 77,
    "os": "Android 17 / API 37",
}

READ_ONLY_COMMANDS = {
    "thermal": "adb -s {serial} shell dumpsys thermalservice",
    "battery": "adb -s {serial} shell dumpsys battery",
    "memory": "adb -s {serial} shell dumpsys meminfo {package}",
    "gfx": "adb -s {serial} shell dumpsys gfxinfo {package} framestats",
    "storage": "adb -s {serial} shell df -h /storage/emulated/0",
    "device": "adb -s {serial} shell getprop ro.product.model",
    "engine_log": "adb -s {serial} shell \"run-as {package} cat /storage/emulated/0/Android/data/{package}/files/OpenMW/config/openmw.log\"",
}

SCENARIOS = (
    {
        "id": "startup",
        "description": "Cold start from a stopped app to the main menu; load a new 0.51 save.",
        "duration_seconds": 180,
        "accept": {
            "menu_ready_seconds_max": 120,
            "lua_errors_max": 0,
            "failed_content_loads_max": 0,
        },
    },
    {
        "id": "interior",
        "description": "Interior baseline: Seyda Neen Census and Excise Office, 3 minutes idle.",
        "duration_seconds": 180,
        "accept": {"p95_frame_time_ms_max_factor": 1.2, "pss_mib_max": 6144},
    },
    {
        "id": "exterior",
        "description": "Exterior baseline: Seyda Neen, slow 360-degree camera pan, 5 minutes.",
        "duration_seconds": 300,
        "accept": {"p95_frame_time_ms_max_factor": 1.2, "thermal_status_max": 2},
    },
    {
        "id": "groundcover_traversal",
        "description": "Walk the Seyda Neen road through grass and water edge for 10 minutes.",
        "duration_seconds": 600,
        "accept": {
            "p95_frame_time_ms_max_factor": 1.5,
            "thermal_status_max": 2,
            "battery_temperature_c_max": 42,
        },
    },
    {
        "id": "interiors_lights",
        "description": "Balmora tavern at night: 8+ light sources, 5 minutes.",
        "duration_seconds": 300,
        "accept": {"p95_frame_time_ms_max_factor": 1.3, "thermal_status_max": 2},
    },
    {
        "id": "water",
        "description": "Bitter Coast shoreline: water shader, reflection and refraction inspection.",
        "duration_seconds": 300,
        "accept": {"p95_frame_time_ms_max_factor": 1.3, "visual_artifacts_max": 0},
    },
    {
        "id": "fast_travel",
        "description": "Seyda Neen to Balmora by silt strider, then two door transitions.",
        "duration_seconds": 300,
        "accept": {"transition_seconds_max": 30, "crashes_max": 0},
    },
    {
        "id": "save_reload",
        "description": "Save, exit to menu, reload, verify position, inventory and weather.",
        "duration_seconds": 240,
        "accept": {"crashes_max": 0, "save_errors_max": 0},
    },
    {
        "id": "thermal_soak",
        "description": "Repeat exterior traversal until 30 minutes after the first thermal warning.",
        "duration_seconds": 1800,
        "accept": {
            "thermal_status_max": 2,
            "battery_temperature_c_max": 42,
            "sustained_fps_min_ratio": 0.8,
        },
    },
)

TEXTURE_TIER_PLAN = {
    "tier": "1024",
    "status": "protocol_only",
    "decision": "1024 tier only; 2048 is not a candidate for this phone profile",
    "mip_policy": "reuse the mips already present in each DDS",
    "resampling": "off by default; no blind resize and no filter choice is claimed",
    "preserve": ["normal", "specular"],
    "formats": ["DXT1", "DXT3", "DXT5", "uncompressed"],
    "runtime_libgl_shrink": "balanced preset recommends pref_textureShrinking_v2=medium (LIBGL_SHRINK=7)",
    "checks": [
        "Every transformed DDS keeps its existing mip chain, or loses only the "
        "tail mips made invalid by the smaller base level.",
        "Normal and specular maps keep their original dimensions, channels and "
        "mip count unless the texture workstream records a separate approval.",
        "No output is BC5/BC7/ASTC/ETC2/KTX; only the formats in this list are accepted.",
        "Representative 1024-tier interior, exterior, water and groundcover "
        "renders are compared with the untransformed baseline on the device.",
    ],
    "not_claimed": [
        "No texture was resampled or transformed by this workstream.",
        "No frame-time, memory or thermal improvement is measured or claimed.",
    ],
}

MINIMAL_RUNTIME_TEST_PLAN = {
    "id": "minimal-vanilla-plus-few-mods",
    "status": "protocol_only",
    "not_deployment": True,
    "purpose": (
        "Prove the effective configuration layer order and launcher-script "
        "preservation on a disposable install before trusting the override."
    ),
    "setup": {
        "base": ["Morrowind.esm", "Tribunal.esm", "Bloodmoon.esm"],
        "mods": [
            "one small texture-only mod",
            "one small plugin mod",
            "one small groundcover mod",
        ],
        "excluded": [
            "PC saves and settings.cfg",
            "PC navmesh cache",
            "PC engine resources",
            "the production mod profile",
        ],
        "approval": "install and launch need explicit owner approval; this module performs neither",
    },
    "layer_expectation": {
        "global": "<app files>/config/openmw.cfg (launcher-generated)",
        "user": "<user config dir>/openmw.cfg (override candidate, loaded last)",
        "base_game": "<target root>/Data Files",
        "mods": ["<target root>/mod-0000", "<target root>/mod-0001", "<target root>/mod-0002"],
        "launcher": [
            "<app files>/handheld",
            "<app files>/launcher-settings",
            "<app files>/cheats",
        ],
        "launcher_content": [
            "handheld.omwscripts",
            "launcher-settings.omwscripts",
            "cheats.omwscripts",
        ],
    },
    "exact_checks": [
        {
            "id": "config_load_order",
            "command": "adb -s {serial} shell \"run-as {package} cat /storage/emulated/0/Android/data/{package}/files/OpenMW/config/openmw.log\" | grep -E 'Loading config file|Loading config'",
            "expect": [
                "the launcher global openmw.cfg is loaded first",
                "the user override openmw.cfg is loaded after it",
                "no config file after the override",
            ],
        },
        {
            "id": "data_order",
            "command": "adb -s {serial} shell \"run-as {package} cat /storage/emulated/0/Android/data/{package}/files/OpenMW/config/openmw.log\" | grep '^data='",
            "expect": [
                "Data Files, mod-0000, mod-0001, mod-0002 in that order",
                "handheld, launcher-settings, cheats after the game data dirs",
            ],
        },
        {
            "id": "content_order",
            "command": "adb -s {serial} shell \"run-as {package} cat /storage/emulated/0/Android/data/{package}/files/OpenMW/config/openmw.log\" | grep '^content='",
            "expect": [
                "Morrowind.esm, Tribunal.esm, Bloodmoon.esm before mod plugins",
                "the three mod plugins in source order",
                "handheld.omwscripts, launcher-settings.omwscripts, cheats.omwscripts last",
            ],
        },
        {
            "id": "fallback_order",
            "command": "adb -s {serial} shell \"run-as {package} cat /storage/emulated/0/Android/data/{package}/files/OpenMW/config/openmw.log\" | grep '^fallback-archive='",
            "expect": ["Morrowind.bsa, Tribunal.bsa, Bloodmoon.bsa in source order"],
        },
        {
            "id": "groundcover_order",
            "command": "adb -s {serial} shell \"run-as {package} cat /storage/emulated/0/Android/data/{package}/files/OpenMW/config/openmw.log\" | grep '^groundcover='",
            "expect": ["the source groundcover order, unchanged"],
        },
        {
            "id": "launcher_scripts_present",
            "command": "adb -s {serial} shell run-as {package} ls files/launcher-settings files/handheld files/cheats",
            "expect": [
                "launcher-settings.omwscripts exists",
                "handheld.omwscripts exists",
                "cheats.omwscripts exists",
            ],
        },
        {
            "id": "no_pc_saves",
            "command": "adb -s {serial} shell \"run-as {package} ls /storage/emulated/0/Android/data/{package}/files/OpenMW/saves\"",
            "expect": ["only saves created by this disposable test install"],
            "fail_if": ["any source PC save name or .ess file copied from the PC profile"],
        },
        {
            "id": "normal_specular_unchanged",
            "command": "compare SHA-256 of a recorded normal and specular DDS against the source manifest",
            "expect": ["identical hashes for preserved normal/specular assets"],
            "fail_if": ["dimension, channel count or mip count changed"],
        },
        {
            "id": "texture_tier",
            "command": "inspect the staged DDS headers for the 1024 tier",
            "expect": [
                "no base dimension above 1024 for transformed diffuse assets",
                "existing mip chains retained",
                "normal/specular assets unchanged",
            ],
        },
    ],
    "stop_conditions": [
        "any config file other than the override loads last",
        "launcher-settings.omwscripts is missing",
        "any content list is empty or duplicated",
        "any copied PC save is present",
    ],
    "limits": [
        "This is a check list, not a device run.",
        "A passing run does not certify the full 679-plugin profile.",
    ],
}

METRICS = {
    "frame_time": {
        "source": "dumpsys gfxinfo framestats",
        "notes": "Report p50/p95/p99 over the sampling window after a 120 s warmup.",
    },
    "thermal": {
        "source": "dumpsys thermalservice",
        "notes": "Record status (none/light/moderate/severe/critical/emergency/shutdown) and the hottest zone.",
    },
    "battery_temperature": {
        "source": "dumpsys battery",
        "notes": "Record temperature in Celsius; 42 C is the policy ceiling.",
    },
    "memory": {
        "source": "dumpsys meminfo <package>",
        "notes": "Record TOTAL PSS; GL4ES expands DXT1/3/5 to RGBA8 in software, so texture memory is the main risk.",
    },
    "storage": {
        "source": "df -h /storage/emulated/0",
        "notes": "Require at least 10 GiB free after staging and after a save/reload cycle.",
    },
    "engine_log": {
        "source": "openmw.log",
        "notes": "Count Lua errors, failed content loads, missing archives and shader compile failures.",
    },
}


class ProtocolError(ValueError):
    pass


def frame_budget_ms(preset_key: str) -> float:
    budgets = {"battery": 1000 / 30, "balanced": 1000 / 45, "quality": 1000 / 60}
    if preset_key not in budgets:
        raise ProtocolError(f"unknown preset {preset_key!r}")
    return budgets[preset_key]


@dataclass
class PerformanceProtocol:
    preset_key: str
    serial: str
    package: str
    warmup_seconds: int = 120
    sample_seconds: int = 300
    scenarios: tuple[dict, ...] = field(default_factory=lambda: SCENARIOS)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        budget = frame_budget_ms(self.preset_key)
        return {
            "protocol_version": PROTOCOL_VERSION,
            "preset": self.preset_key,
            "device": dict(DEVICE_REFERENCE),
            "target": {"serial": self.serial, "package": self.package},
            "warmup_seconds": self.warmup_seconds,
            "sample_seconds": self.sample_seconds,
            "frame_budget_ms": round(budget, 3),
            "commands": {
                key: command.format(serial=self.serial, package=self.package)
                for key, command in READ_ONLY_COMMANDS.items()
            },
            "scenarios": list(self.scenarios),
            "texture_tier_plan": dict(TEXTURE_TIER_PLAN),
            "minimal_runtime_test_plan": dict(MINIMAL_RUNTIME_TEST_PLAN),
            "metrics": dict(METRICS),
            "stop_conditions": [
                "thermal status reaches severe (3) or higher",
                "battery temperature reaches 45 C",
                "TOTAL PSS reaches 7 GiB",
                "any crash, ANR, save failure or repeated shader compile failure",
                "free storage falls below 10 GiB",
            ],
            "limitations": list(self.limitations)
            or [
                "No device run is performed by this module.",
                "Thresholds are policy criteria, not measured device limits.",
                "Install, launch and any file write need explicit approval.",
                "G0 and G0.5 remain provisional for the target filesystem and "
                "runtime GL4ES behaviour.",
            ],
        }


def render_protocol_markdown(protocol: PerformanceProtocol) -> str:
    data = protocol.to_dict()
    lines = [
        "# Android performance and thermal test protocol",
        "",
        "Status: protocol only. No device run, install or write is performed by this module.",
        "",
        f"- Preset: `{protocol.preset_key}`",
        f"- Frame budget: {data['frame_budget_ms']} ms",
        f"- Device: {data['device']['model']} / {data['device']['gpu']} / "
        f"{data['device']['ram_total_kib'] / 1024**2:.1f} GiB RAM",
        f"- Warmup: {protocol.warmup_seconds} s; sample window: {protocol.sample_seconds} s",
        "",
        "## Read-only probes",
        "",
    ]
    for key, command in data["commands"].items():
        lines.append(f"- `{key}`: `{command}`")
    lines += ["", "## Scenarios", ""]
    for scenario in data["scenarios"]:
        lines.append(f"### {scenario['id']}")
        lines.append("")
        lines.append(scenario["description"])
        lines.append("")
        lines.append(f"- Duration: {scenario['duration_seconds']} s")
        for key, value in scenario["accept"].items():
            lines.append(f"- `{key}`: {value}")
        lines.append("")
    texture = data["texture_tier_plan"]
    lines += ["## 1024 texture tier", ""]
    lines.append(f"- Tier: `{texture['tier']}` only")
    lines.append(f"- Mips: {texture['mip_policy']}")
    lines.append(f"- Resampling: {texture['resampling']}")
    lines.append(f"- Preserved: {', '.join(texture['preserve'])}")
    lines.append("")
    for check in texture["checks"]:
        lines.append(f"- {check}")
    lines.append("")

    minimal = data["minimal_runtime_test_plan"]
    lines += ["## Minimal runtime layer-order plan", ""]
    lines.append(
        "Status: protocol only, not a deployment. It runs on a disposable "
        "vanilla-plus-three-mods install after explicit approval."
    )
    lines.append("")
    lines.append("Expected layer order:")
    lines.append("")
    for key, value in minimal["layer_expectation"].items():
        if isinstance(value, list):
            lines.append(f"- {key}: " + ", ".join(f"`{item}`" for item in value))
        else:
            lines.append(f"- {key}: `{value}`")
    lines.append("")
    lines.append("Exact checks:")
    lines.append("")
    for check in minimal["exact_checks"]:
        lines.append(f"### {check['id']}")
        lines.append("")
        lines.append(f"- Command: `{check['command']}`")
        for item in check["expect"]:
            lines.append(f"- Expect: {item}")
        for item in check.get("fail_if", []):
            lines.append(f"- Fail if: {item}")
        lines.append("")

    lines += ["## Metrics", ""]
    for key, metric in data["metrics"].items():
        lines.append(f"- **{key}**: {metric['source']} -- {metric['notes']}")
    lines += ["", "## Stop conditions", ""]
    for condition in data["stop_conditions"]:
        lines.append(f"- {condition}")
    lines += ["", "## Limitations", ""]
    for limitation in data["limitations"]:
        lines.append(f"- {limitation}")
    return "\n".join(lines).rstrip() + "\n"
