"""Target OpenMW 0.51 settings whitelist, validation and rendering.

The baseline values are the upstream defaults from
``files/settings-default.cfg`` at tag ``openmw-0.51.0``.  Only keys in this
registry may be written.  PC ``settings.cfg`` values are never copied: the
generator reports what it dropped and why.

Owner classes matter for correctness on the Andiweli Android port:

* ``config`` -- the port does not rewrite this key, so ``settings.cfg`` wins.
* ``launcher_defaults`` -- the port writes a default into ``defaults.bin`` on
  every start; a value in ``settings.cfg`` overrides it, but the launcher UI
  will then show a different value.  Emitted only with an explicit warning.
* ``launcher_settings`` -- the port writes the key into ``settings.cfg`` on
  every start (or on a preset change), so a generated value would be
  overwritten.  Never emitted; surfaced as a launcher recommendation.
* ``launcher_conditional`` -- the port may rewrite the key when a shader or
  water preset changes.  Not emitted; surfaced as a recommendation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from total_overhaul_mobile.inventory.config import ConfigError, iter_config_entries

OWNER_CONFIG = "config"
OWNER_LAUNCHER_DEFAULTS = "launcher_defaults"
OWNER_LAUNCHER_SETTINGS = "launcher_settings"
OWNER_LAUNCHER_CONDITIONAL = "launcher_conditional"

OWNERS = (
    OWNER_CONFIG,
    OWNER_LAUNCHER_DEFAULTS,
    OWNER_LAUNCHER_SETTINGS,
    OWNER_LAUNCHER_CONDITIONAL,
)

SettingKey = tuple[str, str]


class SettingsError(ValueError):
    """Raised for a whitelist or value violation."""


@dataclass(frozen=True)
class SettingSpec:
    section: str
    key: str
    kind: str
    default: str
    owner: str = OWNER_CONFIG
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] | None = None
    note: str = ""

    @property
    def path(self) -> SettingKey:
        return (self.section, self.key)

    def validate(self, value: object) -> str:
        if self.kind == "bool":
            return _validate_bool(self.path, value)
        if self.kind == "int":
            return _validate_int(self.path, value, self.minimum, self.maximum)
        if self.kind == "float":
            return _validate_float(self.path, value, self.minimum, self.maximum)
        if self.kind == "enum":
            return _validate_enum(self.path, value, self.choices or ())
        if self.kind == "string":
            if not isinstance(value, str):
                raise SettingsError(f"{self.path}: expected a string")
            return value
        raise SettingsError(f"{self.path}: unknown setting kind {self.kind!r}")


def _validate_bool(path: SettingKey, value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "false"):
            return lowered
    raise SettingsError(f"{path}: expected true or false, got {value!r}")


def _validate_int(
    path: SettingKey, value: object, minimum: float | None, maximum: float | None
) -> str:
    if isinstance(value, bool):
        raise SettingsError(f"{path}: boolean is not an integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        try:
            number = int(value.strip(), 10)
        except ValueError as exc:
            raise SettingsError(f"{path}: expected an integer, got {value!r}") from exc
    else:
        raise SettingsError(f"{path}: expected an integer, got {value!r}")
    if minimum is not None and number < minimum:
        raise SettingsError(f"{path}: {number} is below {minimum:g}")
    if maximum is not None and number > maximum:
        raise SettingsError(f"{path}: {number} is above {maximum:g}")
    return str(number)


def _validate_float(
    path: SettingKey, value: object, minimum: float | None, maximum: float | None
) -> str:
    if isinstance(value, bool):
        raise SettingsError(f"{path}: boolean is not a number")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError as exc:
            raise SettingsError(f"{path}: expected a number, got {value!r}") from exc
    else:
        raise SettingsError(f"{path}: expected a number, got {value!r}")
    if not math.isfinite(number):
        raise SettingsError(f"{path}: value must be finite")
    if minimum is not None and number < minimum:
        raise SettingsError(f"{path}: {number:g} is below {minimum:g}")
    if maximum is not None and number > maximum:
        raise SettingsError(f"{path}: {number:g} is above {maximum:g}")
    return str(value).strip() if isinstance(value, str) else _format_float(number)


def _format_float(number: float) -> str:
    text = f"{number:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _validate_enum(path: SettingKey, value: object, choices: tuple[str, ...]) -> str:
    if not isinstance(value, str):
        raise SettingsError(f"{path}: expected one of {choices}")
    lowered = value.strip().lower()
    for choice in choices:
        if choice.lower() == lowered:
            return choice
    raise SettingsError(f"{path}: {value!r} is not one of {choices}")


def _spec(
    section: str,
    key: str,
    kind: str,
    default: str,
    *,
    owner: str = OWNER_CONFIG,
    minimum: float | None = None,
    maximum: float | None = None,
    choices: tuple[str, ...] | None = None,
    note: str = "",
) -> SettingSpec:
    return SettingSpec(
        section=section,
        key=key,
        kind=kind,
        default=default,
        owner=owner,
        minimum=minimum,
        maximum=maximum,
        choices=choices,
        note=note,
    )


# Upstream OpenMW 0.51 defaults.  Keep this list explicit: a missing key is not
# written, so the engine default still applies.
BASELINE: tuple[SettingSpec, ...] = (
    _spec("Camera", "near clip", "float", "1", minimum=0.01, maximum=18),
    _spec("Camera", "small feature culling", "bool", "true"),
    _spec("Camera", "small feature culling pixel size", "float", "2.0", minimum=0, maximum=1000),
    _spec(
        "Camera",
        "viewing distance",
        "float",
        "7168.0",
        owner=OWNER_LAUNCHER_DEFAULTS,
        minimum=1,
        maximum=100000,
        note="the Android launcher writes 2048.0 into defaults.bin on every start",
    ),
    _spec("Camera", "field of view", "float", "60.0", minimum=30, maximum=110),
    _spec("Cells", "preload enabled", "bool", "true"),
    _spec("Cells", "preload num threads", "int", "1", minimum=0, maximum=8),
    _spec("Cells", "preload exterior grid", "bool", "true"),
    _spec("Cells", "preload fast travel", "bool", "false"),
    _spec("Cells", "preload doors", "bool", "true"),
    _spec("Cells", "preload distance", "float", "1000", minimum=0, maximum=100000),
    _spec("Cells", "preload instances", "bool", "true"),
    _spec("Cells", "preload cell cache min", "int", "12", minimum=1, maximum=100),
    _spec("Cells", "preload cell cache max", "int", "20", minimum=1, maximum=100),
    _spec("Cells", "preload cell expiry delay", "int", "5", minimum=0, maximum=600),
    _spec("Cells", "prediction time", "float", "1", minimum=0, maximum=10),
    _spec("Cells", "cache expiry delay", "int", "5", minimum=0, maximum=600),
    _spec("Cells", "target framerate", "int", "60", minimum=10, maximum=1000),
    _spec(
        "Terrain",
        "distant terrain",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_DEFAULTS,
        note="the launcher writes this toggle into defaults.bin",
    ),
    _spec("Terrain", "lod factor", "float", "1.0", minimum=0.1, maximum=10),
    _spec("Terrain", "vertex lod mod", "int", "0", minimum=-10, maximum=10),
    _spec("Terrain", "composite map level", "int", "0", minimum=-3, maximum=3),
    _spec("Terrain", "composite map resolution", "int", "512", minimum=128, maximum=2048),
    _spec("Terrain", "max composite geometry size", "float", "4.0", minimum=1, maximum=64),
    _spec("Terrain", "object paging", "bool", "true"),
    _spec(
        "Terrain",
        "object paging active grid",
        "bool",
        "true",
        owner=OWNER_LAUNCHER_DEFAULTS,
        note="the launcher writes this toggle into defaults.bin",
    ),
    _spec("Terrain", "object paging merge factor", "int", "250", minimum=0, maximum=1000),
    _spec(
        "Terrain",
        "object paging min size",
        "float",
        "0.01",
        owner=OWNER_LAUNCHER_DEFAULTS,
        minimum=0,
        maximum=1000,
        note="the launcher writes this value into defaults.bin",
    ),
    _spec("Terrain", "object paging min size merge factor", "float", "0.3", minimum=0, maximum=10),
    _spec("Terrain", "object paging min size cost multiplier", "int", "25", minimum=0, maximum=1000),
    _spec("Terrain", "water culling", "bool", "true"),
    _spec("Map", "global map cell size", "int", "18", minimum=12, maximum=24),
    _spec("Map", "local map resolution", "int", "256", minimum=128, maximum=1024),
    _spec("Map", "local map widget size", "int", "512", minimum=256, maximum=1024),
    _spec("Map", "max local viewing distance", "int", "10", minimum=1, maximum=100),
    _spec("General", "anisotropy", "int", "4", minimum=0, maximum=16),
    _spec("General", "texture mag filter", "enum", "linear", choices=("nearest", "linear")),
    _spec("General", "texture min filter", "enum", "linear", choices=("nearest", "linear")),
    _spec(
        "General",
        "texture mipmap",
        "enum",
        "nearest",
        choices=("none", "nearest", "linear"),
    ),
    _spec("Shaders", "force per pixel lighting", "bool", "false"),
    _spec("Shaders", "clamp lighting", "bool", "true"),
    _spec(
        "Shaders",
        "auto use object normal maps",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_DEFAULTS,
    ),
    _spec(
        "Shaders",
        "auto use object specular maps",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_DEFAULTS,
    ),
    _spec(
        "Shaders",
        "auto use terrain normal maps",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_DEFAULTS,
    ),
    _spec(
        "Shaders",
        "auto use terrain specular maps",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_DEFAULTS,
    ),
    _spec(
        "Shaders",
        "lighting method",
        "enum",
        "shaders compatibility",
        choices=("shaders compatibility", "shaders"),
    ),
    _spec("Shaders", "classic falloff", "bool", "false"),
    _spec("Shaders", "light bounds multiplier", "float", "1.65", minimum=0, maximum=100),
    _spec("Shaders", "maximum light distance", "float", "8192", minimum=0, maximum=100000),
    _spec("Shaders", "light fade start", "float", "0.85", minimum=0, maximum=1),
    _spec("Shaders", "max lights", "int", "8", minimum=0, maximum=64),
    _spec("Shaders", "minimum interior brightness", "float", "0.08", minimum=0, maximum=1),
    _spec("Shaders", "antialias alpha test", "bool", "false"),
    _spec("Shaders", "adjust coverage for alpha test", "bool", "true"),
    _spec(
        "Shaders",
        "soft particles",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_DEFAULTS,
    ),
    _spec("Shaders", "weather particle occlusion", "bool", "false"),
    _spec(
        "Shaders",
        "weather particle occlusion small feature culling pixel size",
        "float",
        "4.0",
        minimum=0,
        maximum=1000,
    ),
    _spec(
        "Water",
        "shader",
        "bool",
        "false",
        note="an OMWFX/water preset change can rewrite this key",
    ),
    _spec("Water", "rtt size", "enum", "512", choices=("512", "1024", "2048")),
    _spec(
        "Water",
        "refraction",
        "bool",
        "false",
        note="an OMWFX/water preset change can rewrite this key",
    ),
    _spec("Water", "reflection detail", "int", "2", minimum=0, maximum=3),
    _spec("Water", "rain ripple detail", "int", "1", minimum=0, maximum=2),
    _spec("Water", "small feature culling pixel size", "float", "20.0", minimum=0, maximum=1000),
    _spec("Water", "refraction scale", "float", "1.0", minimum=0, maximum=1),
    _spec("Water", "sunlight scattering", "bool", "true"),
    _spec("Water", "wobbly shores", "bool", "true"),
    _spec(
        "Video",
        "resolution x",
        "int",
        "800",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=1,
        maximum=16384,
        note="the launcher syncs this to the selected logical resolution on every start",
    ),
    _spec(
        "Video",
        "resolution y",
        "int",
        "600",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=1,
        maximum=16384,
        note="the launcher syncs this to the selected logical resolution on every start",
    ),
    _spec("Video", "antialiasing", "int", "0", minimum=0, maximum=16),
    _spec("Video", "vsync mode", "int", "0", minimum=0, maximum=2),
    _spec(
        "Video",
        "framerate limit",
        "float",
        "300.0",
        owner=OWNER_LAUNCHER_DEFAULTS,
        minimum=0,
        maximum=1000,
        note="the launcher writes the launcher-selected cap into defaults.bin",
    ),
    _spec(
        "Groundcover",
        "enabled",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_SETTINGS,
    ),
    _spec(
        "Groundcover",
        "density",
        "float",
        "1.0",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=0,
        maximum=1,
    ),
    _spec(
        "Groundcover",
        "rendering distance",
        "float",
        "6144.0",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=0,
        maximum=100000,
    ),
    _spec("Groundcover", "stomp mode", "int", "2", minimum=0, maximum=2),
    _spec("Groundcover", "stomp intensity", "int", "1", minimum=0, maximum=2),
    _spec(
        "Groundcover",
        "point lighting",
        "bool",
        "true",
        owner=OWNER_LAUNCHER_SETTINGS,
    ),
    _spec(
        "Post Processing",
        "enabled",
        "bool",
        "false",
        note="a launcher shader-preset change or F2 can rewrite this key",
    ),
    _spec(
        "Post Processing",
        "chain",
        "string",
        "",
        owner=OWNER_LAUNCHER_SETTINGS,
        note="the launcher writes a preset chain on every start",
    ),
    _spec(
        "Post Processing",
        "transparent postpass",
        "bool",
        "true",
        owner=OWNER_LAUNCHER_SETTINGS,
    ),
    _spec("Sound", "buffer cache min", "int", "56", minimum=0, maximum=4096),
    _spec("Sound", "buffer cache max", "int", "64", minimum=0, maximum=4096),
    _spec(
        "Sound",
        "camera listener",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_SETTINGS,
    ),
    _spec(
        "Sound",
        "doppler factor",
        "float",
        "0.25",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=0,
        maximum=10,
    ),
    _spec("Lua", "lua num threads", "int", "1", minimum=0, maximum=8),
    _spec("Lua", "lua profiler", "bool", "false"),
    _spec("Lua", "gc steps per frame", "int", "100", minimum=0, maximum=10000),
    _spec("Navigator", "enable", "bool", "true"),
    _spec("Navigator", "async nav mesh updater threads", "int", "1", minimum=0, maximum=8),
    _spec(
        "Navigator",
        "max nav mesh tiles cache size",
        "int",
        "268435456",
        minimum=0,
        maximum=2**31 - 1,
    ),
    _spec("Navigator", "enable nav mesh disk cache", "bool", "true"),
    _spec("Navigator", "write to navmeshdb", "bool", "true"),
    _spec(
        "Navigator",
        "max navmeshdb file size",
        "int",
        "2147483648",
        minimum=1,
        maximum=2**31 - 1,
        note="the PC profile sets 8 GiB; the preset caps it for phone storage",
    ),
    _spec("Navigator", "min update interval ms", "int", "250", minimum=0, maximum=10000),
    _spec("Navigator", "wait until min distance to player", "int", "5", minimum=0, maximum=100),
    _spec("Navigator", "max tiles number", "int", "1024", minimum=0, maximum=100000),
    _spec("Physics", "async num threads", "int", "1", minimum=0, maximum=8),
    _spec(
        "GUI",
        "font size",
        "int",
        "16",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=4,
        maximum=64,
    ),
    _spec(
        "GUI",
        "scaling factor",
        "float",
        "1.0",
        owner=OWNER_LAUNCHER_DEFAULTS,
        minimum=0.1,
        maximum=10,
    ),
    _spec(
        "GUI",
        "controller menus",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_SETTINGS,
    ),
    _spec(
        "GUI",
        "controller trigger press",
        "int",
        "30720",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=1,
        maximum=32767,
    ),
    _spec(
        "GUI",
        "controller trigger release",
        "int",
        "26624",
        owner=OWNER_LAUNCHER_SETTINGS,
        minimum=0,
        maximum=32766,
    ),
    _spec(
        "GUI",
        "controller tooltips",
        "bool",
        "false",
        owner=OWNER_LAUNCHER_SETTINGS,
    ),
    _spec("GUI", "menu transparency", "float", "0.84", minimum=0, maximum=1),
    _spec("GUI", "subtitles", "bool", "false"),
    _spec("GUI", "color topic enable", "bool", "false"),
    _spec("Saves", "autosave", "bool", "true"),
    _spec("Saves", "max quicksaves", "int", "1", minimum=1, maximum=100),
)

SPEC_BY_KEY: dict[SettingKey, SettingSpec] = {spec.path: spec for spec in BASELINE}


def baseline_values() -> dict[SettingKey, str]:
    return {spec.path: spec.default for spec in BASELINE}


def validate_settings(values: dict[SettingKey, object]) -> dict[SettingKey, str]:
    """Validate every value and reject keys outside the whitelist."""
    result: dict[SettingKey, str] = {}
    for path, value in values.items():
        spec = SPEC_BY_KEY.get(path)
        if spec is None:
            raise SettingsError(f"{path}: key is not in the target 0.51 whitelist")
        result[path] = spec.validate(value)
    return result


def parse_settings_text(text: str) -> tuple[dict[SettingKey, str], list[SettingKey]]:
    """Parse settings text and report duplicate keys (last value wins)."""
    values: dict[SettingKey, str] = {}
    duplicates: list[SettingKey] = []
    try:
        for key, value in iter_config_entries(text, allow_sections=True):
            section, _, setting = key.partition(".")
            if not setting:
                raise SettingsError(f"setting outside a section: {key!r}")
            path_key = (section, setting)
            if path_key in values:
                duplicates.append(path_key)
            values[path_key] = value
    except ConfigError as exc:
        raise SettingsError(str(exc)) from exc
    return values, duplicates


def read_settings_file(path: Path) -> tuple[dict[SettingKey, str], list[SettingKey]]:
    """Read a settings file and report duplicate keys (last value wins)."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        return parse_settings_text(text)
    except SettingsError as exc:
        raise SettingsError(f"{path}: {exc}") from exc


def render_settings(
    values: dict[SettingKey, object],
    *,
    header: list[str] | None = None,
) -> str:
    """Render whitelisted values in registry order with one section each."""
    validated = validate_settings(values)
    unknown = set(validated) - set(SPEC_BY_KEY)
    if unknown:
        raise SettingsError(f"unexpected keys: {sorted(unknown)}")

    lines: list[str] = []
    if header:
        for line in header:
            lines.append(f"# {line}" if line else "#")
        lines.append("")
    current_section: str | None = None
    for spec in BASELINE:
        if spec.path not in validated:
            continue
        if spec.section != current_section:
            if current_section is not None:
                lines.append("")
            lines.append(f"[{spec.section}]")
            current_section = spec.section
        lines.append(f"{spec.key} = {validated[spec.path]}")
    return "\n".join(lines).rstrip() + "\n"


_PC_CHAIN_NAMES = (
    "ssao_hq",
    "underwater_interior_effects",
    "underwater_effects",
    "clouds",
    "godrays",
    "bloomlinear",
    "hdr",
    "followeraa",
    "war_adjustments",
)


def check_no_pc_leak(values: dict[SettingKey, str]) -> list[str]:
    """Reject settings that would blindly copy the PC profile or launcher state."""
    errors: list[str] = []
    for path in values:
        spec = SPEC_BY_KEY.get(path)
        if spec is None:
            errors.append(f"{path}: not in whitelist")
        elif spec.owner != OWNER_CONFIG and spec.owner != OWNER_LAUNCHER_DEFAULTS:
            errors.append(
                f"{path}: owned by {spec.owner}; a generated value is not authoritative"
            )

    chain = values.get(("Post Processing", "chain"))
    if chain:
        lowered = chain.lower()
        hits = [name for name in _PC_CHAIN_NAMES if name in lowered]
        if hits:
            errors.append(f"PC post-processing chain names present: {hits}")

    navmesh = values.get(("Navigator", "max navmeshdb file size"))
    if navmesh is not None:
        try:
            navmesh_bytes = int(str(navmesh).strip(), 10)
        except ValueError:
            errors.append(f"max navmeshdb file size is not an integer: {navmesh!r}")
        else:
            if navmesh_bytes > 1024**3:
                errors.append(
                    "max navmeshdb file size above 1 GiB; the PC profile sets 8 GiB and "
                    "that must not be copied to the phone"
                )

    for key in (("Video", "resolution x"), ("Video", "resolution y")):
        if key in values:
            errors.append(f"{key}: resolution is synced by the Android launcher")
    return errors


@dataclass
class SettingsDiff:
    source_total: int = 0
    dropped: list[dict] = field(default_factory=list)
    replaced: list[dict] = field(default_factory=list)
    kept_same: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "source_total": self.source_total,
            "dropped_count": len(self.dropped),
            "replaced_count": len(self.replaced),
            "kept_same_count": len(self.kept_same),
            "dropped": list(self.dropped),
            "replaced": list(self.replaced),
            "kept_same": list(self.kept_same),
        }


def diff_source_settings(
    source: dict[SettingKey, str], generated: dict[SettingKey, str]
) -> SettingsDiff:
    """Explain every source key relative to the generated target settings."""
    result = SettingsDiff(source_total=len(source))
    for path, value in source.items():
        spec = SPEC_BY_KEY.get(path)
        generated_value = generated.get(path)
        if spec is None:
            result.dropped.append(
                {
                    "section": path[0],
                    "key": path[1],
                    "pc_value": value,
                    "reason": _drop_reason(path, value),
                }
            )
        elif generated_value is None:
            result.dropped.append(
                {
                    "section": path[0],
                    "key": path[1],
                    "pc_value": value,
                    "reason": f"owned by {spec.owner}; not written",
                }
            )
        elif generated_value != value:
            result.replaced.append(
                {
                    "section": path[0],
                    "key": path[1],
                    "pc_value": value,
                    "target_value": generated_value,
                    "reason": spec.note or "preset value",
                }
            )
        else:
            result.kept_same.append(
                {"section": path[0], "key": path[1], "value": value}
            )
    return result


def _drop_reason(path: SettingKey, value: str) -> str:
    section, key = path
    if (section, key) == ("Navigator", "max navmeshdb file size"):
        return "PC value reserves 8 GiB; phone storage cap applies"
    if (section, key) == ("Post Processing", "chain"):
        return "PC OMWFX chain is not bundled by the Android port"
    if (section, key) == ("Video", "resolution x") or (section, key) == (
        "Video",
        "resolution y",
    ):
        return "resolution is launcher-owned and unverified on device"
    if section == "Shadows":
        return "the Android launcher rewrites [Shadows] on every start"
    if section == "Groundcover" and key in (
        "enabled",
        "density",
        "rendering distance",
        "point lighting",
    ):
        return "the Android launcher rewrites these groundcover keys"
    if section in ("Windows", "Input"):
        return "desktop window/input layout; not portable and not performance-relevant"
    return "not in the conservative target whitelist; not copied"
