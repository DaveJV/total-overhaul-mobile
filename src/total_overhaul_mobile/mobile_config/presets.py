"""Conservative Android graphics presets for GL4ES, RAM and thermals.

A preset has two channels:

* values in the target settings whitelist, and
* recommendations for keys the Android launcher owns.

The launcher rewrites ``[Shadows]``, ``[Video] resolution``, most
``[Groundcover]`` keys and the post-processing chain on every start (see
``MainActivity.applyShadowSettings``/``applyOpenMw051LauncherSettings`` and the
resolution sync).  Those values can only take effect through the launcher's
preferences or mod database, so the preset never pretends a settings file is
authoritative for them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .settings import (
    OWNER_CONFIG,
    OWNER_LAUNCHER_CONDITIONAL,
    OWNER_LAUNCHER_DEFAULTS,
    OWNER_LAUNCHER_SETTINGS,
    SPEC_BY_KEY,
    SettingKey,
    SettingsError,
    validate_settings,
)

GIB = 1024**3

# The Android launcher maps ``pref_textureShrinking_v2`` to LIBGL_SHRINK in
# GameActivity.kt.  "off" leaves the variable unset (GL4ES mode 0).
LIBGL_SHRINK_ENV = {
    "off": "0",
    "low": "2",
    "medium": "7",
    "high": "6",
}
LIBGL_SHRINK_PREF = "pref_textureShrinking_v2"


def _k(section: str, key: str) -> SettingKey:
    return (section, key)


@dataclass(frozen=True)
class Preset:
    key: str
    title: str
    intent: str
    frame_target: int
    settings: dict[SettingKey, str]
    launcher_prefs: dict[str, str]
    ram_notes: tuple[str, ...]
    thermal_notes: tuple[str, ...]
    device_tests: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "title": self.title,
            "intent": self.intent,
            "frame_target": self.frame_target,
            "settings": {f"{s}/{k}": v for (s, k), v in self.settings.items()},
            "launcher_preferences": dict(self.launcher_prefs),
            "ram_notes": list(self.ram_notes),
            "thermal_notes": list(self.thermal_notes),
            "device_tests": list(self.device_tests),
        }


_COMMON = {
    _k("Camera", "small feature culling"): "true",
    _k("Camera", "small feature culling pixel size"): "2.0",
    _k("Camera", "field of view"): "60.0",
    _k("Cells", "preload enabled"): "true",
    _k("Cells", "preload num threads"): "1",
    _k("Cells", "preload exterior grid"): "true",
    _k("Cells", "preload fast travel"): "false",
    _k("Cells", "preload doors"): "true",
    _k("Cells", "prediction time"): "1",
    _k("Terrain", "distant terrain"): "false",
    _k("Terrain", "object paging"): "true",
    _k("Terrain", "object paging active grid"): "true",
    _k("Terrain", "max composite geometry size"): "4.0",
    _k("Terrain", "water culling"): "true",
    _k("Map", "global map cell size"): "18",
    _k("Map", "local map widget size"): "512",
    _k("General", "texture mag filter"): "linear",
    _k("General", "texture min filter"): "linear",
    _k("General", "texture mipmap"): "linear",
    _k("Shaders", "force per pixel lighting"): "false",
    _k("Shaders", "clamp lighting"): "true",
    _k("Shaders", "auto use object normal maps"): "false",
    _k("Shaders", "auto use object specular maps"): "false",
    _k("Shaders", "auto use terrain normal maps"): "false",
    _k("Shaders", "auto use terrain specular maps"): "false",
    _k("Shaders", "lighting method"): "shaders compatibility",
    _k("Shaders", "classic falloff"): "false",
    _k("Shaders", "light bounds multiplier"): "1.65",
    _k("Shaders", "minimum interior brightness"): "0.08",
    _k("Shaders", "antialias alpha test"): "false",
    _k("Shaders", "adjust coverage for alpha test"): "true",
    _k("Shaders", "soft particles"): "false",
    _k("Shaders", "weather particle occlusion"): "false",
    _k("Shaders", "weather particle occlusion small feature culling pixel size"): "4.0",
    _k("Water", "rtt size"): "512",
    _k("Water", "refraction"): "false",
    _k("Water", "small feature culling pixel size"): "20.0",
    _k("Water", "refraction scale"): "1.0",
    _k("Water", "sunlight scattering"): "true",
    _k("Water", "wobbly shores"): "true",
    _k("Video", "antialiasing"): "0",
    _k("Video", "vsync mode"): "0",
    _k("Post Processing", "enabled"): "false",
    _k("Post Processing", "chain"): "",
    _k("Post Processing", "transparent postpass"): "false",
    _k("Lua", "lua num threads"): "1",
    _k("Lua", "lua profiler"): "false",
    _k("Lua", "gc steps per frame"): "100",
    _k("Navigator", "enable"): "true",
    _k("Navigator", "async nav mesh updater threads"): "1",
    _k("Physics", "async num threads"): "1",
    _k("GUI", "font size"): "16",
    _k("GUI", "controller menus"): "false",
    _k("GUI", "controller trigger press"): "30720",
    _k("GUI", "controller trigger release"): "26624",
    _k("GUI", "controller tooltips"): "false",
    _k("GUI", "menu transparency"): "0.84",
    _k("GUI", "subtitles"): "false",
    _k("GUI", "color topic enable"): "false",
    _k("Saves", "autosave"): "true",
    _k("Saves", "max quicksaves"): "1",
}

_LAUNCHER_COMMON = {
    "pref_customResolution": "",
    "gs_distant_land": "false",
    "gs_active_grid_object_paging": "true",
    "pref_shadersDir_v2": "none",
    "gs_soft_particles": "false",
    "gs_transparent_postpass": "false",
    "pref_physicsFPS2": "",
    "pref_nohighp": "false",
    "pref_uiScaling": "",
    "pref_font_size": "16",
    "pref_truetype_fonts": "false",
    "pref_handheld_mode": "false",
    "gs_toggle_sneak": "false",
}


def _settings(**overrides: str) -> dict[SettingKey, str]:
    """Build a preset dict from ``Section|key`` keyword names."""
    result = dict(_COMMON)
    for name, value in overrides.items():
        section, _, key = name.partition("|")
        result[_k(section, key.replace("_", " "))] = value
    return result


BATTERY = Preset(
    key="battery",
    title="Battery / thermal-first",
    intent=(
        "Lowest sustained GPU and CPU cost. Intended for long sessions, hot "
        "ambient temperatures, or a phone already warm before launch."
    ),
    frame_target=30,
    settings=_settings(
        **{
            "Camera|viewing_distance": "2048.0",
            "Cells|preload_distance": "500",
            "Cells|preload_instances": "false",
            "Cells|preload_cell_cache_min": "4",
            "Cells|preload_cell_cache_max": "6",
            "Cells|preload_cell_expiry_delay": "3",
            "Cells|cache_expiry_delay": "3",
            "Cells|target_framerate": "30",
            "Terrain|lod_factor": "0.75",
            "Terrain|vertex_lod_mod": "-1",
            "Terrain|composite_map_level": "-1",
            "Terrain|composite_map_resolution": "256",
            "Terrain|max_composite_geometry_size": "2.0",
            "Terrain|object_paging_merge_factor": "100",
            "Terrain|object_paging_min_size": "0.05",
            "Terrain|object_paging_min_size_merge_factor": "0.5",
            "Map|local_map_resolution": "128",
            "Map|max_local_viewing_distance": "6",
            "General|anisotropy": "1",
            "Shaders|maximum_light_distance": "4096",
            "Shaders|light_fade_start": "0.8",
            "Shaders|max_lights": "4",
            "Water|shader": "false",
            "Water|reflection_detail": "0",
            "Water|rain_ripple_detail": "0",
            "Video|framerate_limit": "30",
            "Groundcover|enabled": "true",
            "Groundcover|density": "0.5",
            "Groundcover|rendering_distance": "2048",
            "Groundcover|stomp_mode": "1",
            "Groundcover|stomp_intensity": "0",
            "Groundcover|point_lighting": "false",
            "Sound|buffer_cache_min": "32",
            "Sound|buffer_cache_max": "48",
            "Navigator|max_nav_mesh_tiles_cache_size": str(64 * 1024**2),
            "Navigator|enable_nav_mesh_disk_cache": "false",
            "Navigator|write_to_navmeshdb": "false",
            "Navigator|max_navmeshdb_file_size": str(256 * 1024**2),
            "Navigator|min_update_interval_ms": "500",
            "Navigator|wait_until_min_distance_to_player": "2",
            "Navigator|max_tiles_number": "512",
        }
    ),
    launcher_prefs={
        **_LAUNCHER_COMMON,
        "gs_framerate_limit": "30",
        "gs_object_paging_min_size": "0.05",
        "pref_textureShrinking_v2": "high",
        "gs_enable_shadows": "false",
        "gs_shadow_quality": "low",
        "gs_shadow_distance": "low",
        "gs_groundcover_enabled": "true",
        "gs_groundcover_density": "0.50",
        "gs_groundcover_rendering_distance": "2048",
        "gs_groundcover_point_lighting": "false",
    },
    ram_notes=(
        "Preload cache capped at 6 cells and no instance cloning.",
        "Local map at 128 px and navmesh tile cache at 64 MiB.",
        "No shadow maps, no water shader, no post-processing.",
        "Sound buffer cache 32-48 MiB.",
    ),
    thermal_notes=(
        "30 fps cap, max 4 lights, 2048 viewing distance.",
        "Groundcover at half density and 2048 distance.",
        "Navmesh disk-cache writing disabled to avoid background I/O.",
    ),
    device_tests=(
        "30-minute exterior soak with thermalservice sampled every 30 s.",
        "Groundcover traversal at half density: no popping or missing cover.",
        "Fast travel and door transitions under the 6-cell preload cap.",
    ),
)

BALANCED = Preset(
    key="balanced",
    title="Balanced (default)",
    intent=(
        "Recommended starting point for the S24 Ultra. Conservative enough for "
        "GL4ES software texture expansion while keeping the intended look."
    ),
    frame_target=45,
    settings=_settings(
        **{
            "Camera|viewing_distance": "4096.0",
            "Cells|preload_distance": "1000",
            "Cells|preload_instances": "true",
            "Cells|preload_cell_cache_min": "8",
            "Cells|preload_cell_cache_max": "12",
            "Cells|preload_cell_expiry_delay": "5",
            "Cells|cache_expiry_delay": "5",
            "Cells|target_framerate": "45",
            "Terrain|lod_factor": "1.0",
            "Terrain|vertex_lod_mod": "0",
            "Terrain|composite_map_level": "0",
            "Terrain|composite_map_resolution": "512",
            "Terrain|max_composite_geometry_size": "4.0",
            "Terrain|object_paging_merge_factor": "250",
            "Terrain|object_paging_min_size": "0.03",
            "Terrain|object_paging_min_size_merge_factor": "0.3",
            "Terrain|object_paging_min_size_cost_multiplier": "25",
            "Map|local_map_resolution": "256",
            "Map|max_local_viewing_distance": "8",
            "General|anisotropy": "4",
            "Shaders|maximum_light_distance": "6144",
            "Shaders|light_fade_start": "0.85",
            "Shaders|max_lights": "6",
            "Water|shader": "true",
            "Water|reflection_detail": "1",
            "Water|rain_ripple_detail": "1",
            "Video|framerate_limit": "45",
            "Groundcover|enabled": "true",
            "Groundcover|density": "0.75",
            "Groundcover|rendering_distance": "4096",
            "Groundcover|stomp_mode": "2",
            "Groundcover|stomp_intensity": "1",
            "Groundcover|point_lighting": "false",
            "Sound|buffer_cache_min": "48",
            "Sound|buffer_cache_max": "64",
            "Navigator|max_nav_mesh_tiles_cache_size": str(128 * 1024**2),
            "Navigator|enable_nav_mesh_disk_cache": "true",
            "Navigator|write_to_navmeshdb": "true",
            "Navigator|max_navmeshdb_file_size": str(256 * 1024**2),
            "Navigator|min_update_interval_ms": "250",
            "Navigator|wait_until_min_distance_to_player": "3",
            "Navigator|max_tiles_number": "1024",
        }
    ),
    launcher_prefs={
        **_LAUNCHER_COMMON,
        "gs_framerate_limit": "45",
        "gs_object_paging_min_size": "0.03",
        "pref_textureShrinking_v2": "medium",
        "gs_enable_shadows": "false",
        "gs_shadow_quality": "low",
        "gs_shadow_distance": "medium",
        "gs_groundcover_enabled": "true",
        "gs_groundcover_density": "0.75",
        "gs_groundcover_rendering_distance": "4096",
        "gs_groundcover_point_lighting": "false",
    },
    ram_notes=(
        "Preload cache capped at 12 cells; instance cloning on.",
        "Navmesh tile cache 128 MiB, disk cache capped at 256 MiB.",
        "Water shader at 512 RTT with no refraction.",
        "Normal/specular map auto-use is off to protect GL4ES texture memory; "
        "enable it in the launcher only after measuring texture memory.",
        "No shadow maps and no post-processing by default.",
    ),
    thermal_notes=(
        "45 fps cap, max 6 lights, 4096 viewing distance.",
        "Groundcover at 75% density and 4096 distance.",
        "Navmesh disk cache enabled with a 250 ms minimum update interval.",
    ),
    device_tests=(
        "45-minute mixed interior/exterior run with thermal status and battery temperature.",
        "Water plane and shoreline inspection at 512 RTT.",
        "Groundcover and object paging inspection around Seyda Neen and Balmora.",
        "Save/reload and fast travel with the 12-cell preload cache.",
    ),
)

QUALITY = Preset(
    key="quality",
    title="Quality / cool-device only",
    intent=(
        "Highest fidelity that still avoids shadows and post-processing. Use only "
        "when the device is cool and sustained thermals have been measured."
    ),
    frame_target=60,
    settings=_settings(
        **{
            "Camera|viewing_distance": "6144.0",
            "Cells|preload_distance": "1500",
            "Cells|preload_instances": "true",
            "Cells|preload_cell_cache_min": "12",
            "Cells|preload_cell_cache_max": "16",
            "Cells|preload_cell_expiry_delay": "5",
            "Cells|cache_expiry_delay": "5",
            "Cells|target_framerate": "60",
            "Terrain|lod_factor": "1.0",
            "Terrain|vertex_lod_mod": "0",
            "Terrain|composite_map_level": "0",
            "Terrain|composite_map_resolution": "512",
            "Terrain|max_composite_geometry_size": "4.0",
            "Terrain|object_paging_merge_factor": "250",
            "Terrain|object_paging_min_size": "0.02",
            "Terrain|object_paging_min_size_merge_factor": "0.3",
            "Terrain|object_paging_min_size_cost_multiplier": "25",
            "Map|local_map_resolution": "256",
            "Map|max_local_viewing_distance": "10",
            "General|anisotropy": "8",
            "Shaders|maximum_light_distance": "7168",
            "Shaders|light_fade_start": "0.85",
            "Shaders|max_lights": "8",
            "Water|shader": "true",
            "Water|reflection_detail": "2",
            "Water|rain_ripple_detail": "1",
            "Video|framerate_limit": "60",
            "Groundcover|enabled": "true",
            "Groundcover|density": "1.0",
            "Groundcover|rendering_distance": "6144",
            "Groundcover|stomp_mode": "2",
            "Groundcover|stomp_intensity": "1",
            "Groundcover|point_lighting": "true",
            "Sound|buffer_cache_min": "56",
            "Sound|buffer_cache_max": "64",
            "Navigator|max_nav_mesh_tiles_cache_size": str(256 * 1024**2),
            "Navigator|enable_nav_mesh_disk_cache": "true",
            "Navigator|write_to_navmeshdb": "true",
            "Navigator|max_navmeshdb_file_size": str(512 * 1024**2),
            "Navigator|min_update_interval_ms": "250",
            "Navigator|wait_until_min_distance_to_player": "5",
            "Navigator|max_tiles_number": "1024",
        }
    ),
    launcher_prefs={
        **_LAUNCHER_COMMON,
        "gs_framerate_limit": "60",
        "gs_object_paging_min_size": "0.02",
        "pref_textureShrinking_v2": "low",
        "gs_enable_shadows": "false",
        "gs_shadow_quality": "medium",
        "gs_shadow_distance": "medium",
        "gs_groundcover_enabled": "true",
        "gs_groundcover_density": "1.00",
        "gs_groundcover_rendering_distance": "6144",
        "gs_groundcover_point_lighting": "true",
    },
    ram_notes=(
        "Preload cache capped at 16 cells.",
        "Navmesh tile cache 256 MiB; disk cache capped at 512 MiB.",
        "Water shader at 512 RTT; refraction stays off.",
        "Normal/specular map auto-use stays off by default; enabling it is a "
        "separate texture-memory decision.",
        "No shadow maps or post-processing until separately approved.",
    ),
    thermal_notes=(
        "60 fps cap, max 8 lights, 6144 viewing distance.",
        "Full groundcover density and point lighting.",
        "Expect a shorter sustained session than the balanced preset.",
    ),
    device_tests=(
        "60-minute exterior soak; stop if thermal status reaches severe or battery exceeds 42 C.",
        "Full-density groundcover traversal.",
        "8-light interiors and water reflection inspection.",
    ),
)

PRESETS: dict[str, Preset] = {
    BATTERY.key: BATTERY,
    BALANCED.key: BALANCED,
    QUALITY.key: QUALITY,
}


@dataclass
class PresetResolution:
    preset: Preset
    settings: dict[SettingKey, str] = field(default_factory=dict)
    launcher_recommendations: dict[str, str] = field(default_factory=dict)
    conflicts: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "preset": self.preset.key,
            "frame_target": self.preset.frame_target,
            "settings": {f"{s}/{k}": v for (s, k), v in self.settings.items()},
            "launcher_recommendations": dict(self.launcher_recommendations),
            "conflicts": list(self.conflicts),
            "errors": list(self.errors),
        }


def validate_preset(preset: Preset) -> list[str]:
    """Check registry membership, ranges and conservative policy ceilings."""
    errors: list[str] = []
    for path, value in preset.settings.items():
        spec = SPEC_BY_KEY.get(path)
        if spec is None:
            errors.append(f"{preset.key}: {path} is not in the target whitelist")
            continue
        try:
            spec.validate(value)
        except SettingsError as exc:
            errors.append(f"{preset.key}: {exc}")

    def number(path: SettingKey) -> float | None:
        value = preset.settings.get(path)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError:
            return None

    ceilings = {
        _k("Shaders", "max lights"): 8,
        _k("Video", "framerate limit"): 60,
        _k("Camera", "viewing distance"): 7168,
        _k("General", "anisotropy"): 16,
        _k("Terrain", "composite map resolution"): 1024,
        _k("Navigator", "max navmeshdb file size"): 1024**3,
        _k("Cells", "preload cell cache max"): 24,
    }
    for path, ceiling in ceilings.items():
        value = number(path)
        if value is not None and value > ceiling:
            errors.append(
                f"{preset.key}: {path[0]}/{path[1]}={value:g} exceeds the "
                f"conservative ceiling {ceiling:g}"
            )

    water_rtt = preset.settings.get(_k("Water", "rtt size"))
    if water_rtt is not None and int(water_rtt) > 1024:
        errors.append(f"{preset.key}: water rtt size {water_rtt} exceeds 1024")

    viewing = number(_k("Camera", "viewing distance"))
    groundcover = number(_k("Groundcover", "rendering distance"))
    if viewing is not None and groundcover is not None and groundcover > viewing:
        errors.append(
            f"{preset.key}: groundcover distance {groundcover:g} exceeds viewing "
            f"distance {viewing:g}"
        )

    cache_min = number(_k("Cells", "preload cell cache min"))
    cache_max = number(_k("Cells", "preload cell cache max"))
    if cache_min is not None and cache_max is not None and cache_min > cache_max:
        errors.append(f"{preset.key}: preload cache min exceeds max")

    sound_min = number(_k("Sound", "buffer cache min"))
    sound_max = number(_k("Sound", "buffer cache max"))
    if sound_min is not None and sound_max is not None and sound_min > sound_max:
        errors.append(f"{preset.key}: sound buffer cache min exceeds max")

    chain = preset.settings.get(_k("Post Processing", "chain"), "")
    if chain:
        errors.append(f"{preset.key}: presets must not select a post-processing chain")
    if preset.launcher_prefs.get("pref_shadersDir_v2") == "omwfx_plus":
        errors.append(f"{preset.key}: PC OMWFX chain selection is not allowed")

    shrink = preset.launcher_prefs.get(LIBGL_SHRINK_PREF)
    if shrink not in LIBGL_SHRINK_ENV:
        errors.append(
            f"{preset.key}: {LIBGL_SHRINK_PREF}={shrink!r} is not one of "
            f"{sorted(LIBGL_SHRINK_ENV)}"
        )

    return errors


def resolve_preset(
    preset: Preset, *, include_defaults_overrides: bool = True
) -> PresetResolution:
    """Split a preset into emitted settings and launcher recommendations."""
    resolution = PresetResolution(preset=preset)
    resolution.errors.extend(validate_preset(preset))
    resolution.launcher_recommendations = dict(preset.launcher_prefs)

    for path, value in preset.settings.items():
        spec = SPEC_BY_KEY.get(path)
        if spec is None:
            continue
        canonical = spec.validate(value)
        if spec.owner == OWNER_CONFIG:
            resolution.settings[path] = canonical
        elif spec.owner == OWNER_LAUNCHER_DEFAULTS:
            if include_defaults_overrides:
                resolution.settings[path] = canonical
                resolution.conflicts.append(
                    {
                        "section": path[0],
                        "key": path[1],
                        "desired": canonical,
                        "owner": spec.owner,
                        "applied_in_settings": True,
                        "effect": (
                            "settings.cfg overrides the launcher's defaults.bin "
                            "value; the launcher UI will not reflect it"
                        ),
                    }
                )
            else:
                resolution.conflicts.append(
                    {
                        "section": path[0],
                        "key": path[1],
                        "desired": canonical,
                        "owner": spec.owner,
                        "applied_in_settings": False,
                        "effect": (
                            "left at the launcher default; emit an override only "
                            "after accepting launcher UI divergence"
                        ),
                    }
                )
        elif spec.owner == OWNER_LAUNCHER_SETTINGS:
            resolution.conflicts.append(
                {
                    "section": path[0],
                    "key": path[1],
                    "desired": canonical,
                    "owner": spec.owner,
                    "applied_in_settings": False,
                    "effect": (
                        "the Android launcher rewrites this key at start; set it "
                        "through the launcher instead"
                    ),
                }
            )
        elif spec.owner == OWNER_LAUNCHER_CONDITIONAL:
            resolution.conflicts.append(
                {
                    "section": path[0],
                    "key": path[1],
                    "desired": canonical,
                    "owner": spec.owner,
                    "applied_in_settings": False,
                    "effect": (
                        "the Android launcher may rewrite this key when a shader "
                        "preset changes"
                    ),
                }
            )

    try:
        resolution.settings = validate_settings(resolution.settings)
    except SettingsError as exc:
        resolution.errors.append(str(exc))
    return resolution


def check_progression(presets: list[Preset]) -> list[str]:
    """Ensure the ordered presets form a monotonic quality/cost ladder."""
    errors: list[str] = []
    ordered = sorted(presets, key=lambda item: item.frame_target)
    tracked = (
        _k("Camera", "viewing distance"),
        _k("Groundcover", "density"),
        _k("Groundcover", "rendering distance"),
        _k("Shaders", "max lights"),
        _k("Cells", "preload cell cache max"),
        _k("Navigator", "max nav mesh tiles cache size"),
        _k("Video", "framerate limit"),
    )
    for path in tracked:
        values: list[float] = []
        for preset in ordered:
            raw = preset.settings.get(path)
            if raw is None:
                errors.append(f"{preset.key}: missing progression key {path}")
                continue
            try:
                values.append(float(raw))
            except ValueError:
                errors.append(f"{preset.key}: non-numeric progression key {path}")
        if len(values) == len(ordered) and values != sorted(values):
            errors.append(f"{path[0]}/{path[1]} is not monotonic: {values}")
    return errors
