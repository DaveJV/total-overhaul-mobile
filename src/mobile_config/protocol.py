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
    "engine_log": "adb -s {serial} shell run-as {package} cat files/OpenMW/openmw.log",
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
