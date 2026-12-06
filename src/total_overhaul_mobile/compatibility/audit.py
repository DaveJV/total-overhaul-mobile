"""Read-only compatibility scans and assessments.

The module intentionally does not modify the source profile, the device or any
generated asset. It reads configuration, Lua sources and DDS headers only.
"""

from __future__ import annotations

import os
import re
import struct
import threading
from dataclasses import dataclass, field
from typing import Iterable

from .model import Capability, Evidence, Finding, Status
from .profiles import EngineProfile

DDS_MAGIC = b"DDS "
DDS_HEADER_BYTES = 128

# Extension -> codec name for the media the engine can decode.
AUDIO_EXTENSIONS = {
    "mp3": "mp3",
    "wav": "pcm",
    "opus": "opus",
    "ogg": "vorbis",
}
VIDEO_EXTENSIONS = {
    "bik": "bink",
    "webm": "vp8/vp9",
    "mkv": "vp8/vp9",
}

_DDS_FOURCC = {
    b"DXT1": "DXT1",
    b"DXT2": "DXT3",
    b"DXT3": "DXT3",
    b"DXT4": "DXT5",
    b"DXT5": "DXT5",
    b"ATI2": "ATI2",
    b"BC5U": "BC5",
    b"DX10": "DX10",
}

_CMP_RE = re.compile(r"API_REVISION\s*(>=|<=|>|<|==)\s*(\d+)")
_MIN_RE = re.compile(r"minApiVersion\s*=\s*(\d+)")


@dataclass
class ConfigScan:
    """Minimal read-only view of the effective OpenMW configuration."""

    data_dirs: list[str] = field(default_factory=list)
    content: list[str] = field(default_factory=list)
    groundcover: list[str] = field(default_factory=list)
    fallback_archives: list[str] = field(default_factory=list)
    missing_content: list[str] = field(default_factory=list)
    missing_groundcover: list[str] = field(default_factory=list)


@dataclass
class LuaScan:
    """Lua API revision requirements found in installed scripts."""

    files: int = 0
    declared_minimum: int = 0
    hard_error_threshold: int = 0
    feature_gates: dict[int, list[str]] = field(default_factory=dict)
    read_errors: int = 0

    @property
    def required_revision(self) -> int:
        """Lowest API revision the profile cannot start below."""
        return max(self.declared_minimum, self.hard_error_threshold)

    def gates_above(self, revision: int) -> dict[int, list[str]]:
        return {
            value: files
            for value, files in sorted(self.feature_gates.items())
            if value > revision
        }


@dataclass
class DdsScan:
    """DDS header inventory for one source tree."""

    files: int = 0
    formats: dict[str, int] = field(default_factory=dict)
    decoded_bytes: int = 0
    max_dimension: int = 0
    unsupported_formats: dict[str, int] = field(default_factory=dict)
    read_errors: int = 0

    def add_format(self, name: str) -> None:
        self.formats[name] = self.formats.get(name, 0) + 1


@dataclass
class MediaScan:
    """Media extension counts for one source tree."""

    counts: dict[str, int] = field(default_factory=dict)

    @property
    def audio(self) -> dict[str, int]:
        return {k: v for k, v in self.counts.items() if k in AUDIO_EXTENSIONS}

    @property
    def video(self) -> dict[str, int]:
        return {k: v for k, v in self.counts.items() if k in VIDEO_EXTENSIONS}


@dataclass
class AuditResult:
    profile: EngineProfile
    source_profile: EngineProfile | None
    capabilities: list[Capability] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    lua: LuaScan | None = None
    dds: DdsScan | None = None
    media: MediaScan | None = None
    config: ConfigScan | None = None

    @property
    def blockers(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "blocker"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "warning"]


def _unquote(value: str) -> str:
    return value.strip().strip('"')


def read_openmw_cfg(path: str) -> ConfigScan:
    """Read only the fields the compatibility audit needs.

    The normative parser and its archive/VFS semantics belong to the inventory
    workstream. This reader is deliberately shallow.
    """
    scan = ConfigScan()
    with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if line.startswith("data="):
                scan.data_dirs.append(_unquote(line[5:]))
            elif line.startswith("content="):
                scan.content.append(_unquote(line[8:]))
            elif line.startswith("groundcover="):
                scan.groundcover.append(_unquote(line[12:]))
            elif line.startswith("fallback="):
                scan.fallback_archives.append(_unquote(line[9:]))
    return scan


def check_content_paths(
    config: ConfigScan,
    search_roots: Iterable[str] | None = None,
    *,
    cancel: "threading.Event | None" = None,
) -> ConfigScan:
    """Mark content and groundcover entries with no loose file.

    A missing loose file is not proof of a broken profile because archives are
    not inspected here, but for this list all content is loose. The caller
    decides how to report it. ``cancel``, when set, stops the walk early and
    returns the partial index gathered so far.
    """
    roots = list(search_roots if search_roots is not None else config.data_dirs)
    index: set[str] = set()
    for root in roots:
        if cancel is not None and cancel.is_set():
            break
        for dirpath, _dirnames, filenames in os.walk(root):
            if cancel is not None and cancel.is_set():
                break
            for name in filenames:
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                index.add(rel.replace("\\", "/").lower())

    config.missing_content = [
        name for name in config.content if name.replace("\\", "/").lower() not in index
    ]
    config.missing_groundcover = [
        name
        for name in config.groundcover
        if name.replace("\\", "/").lower() not in index
    ]
    return config


def scan_lua(root: str, *, cancel: "threading.Event | None" = None) -> LuaScan:
    """Collect API_REVISION requirements from Lua sources under ``root``.

    ``cancel``, when set, stops the walk between files or between directories
    and returns the scan gathered so far.
    """
    scan = LuaScan()
    for dirpath, _dirnames, filenames in os.walk(root):
        if cancel is not None and cancel.is_set():
            break
        for name in filenames:
            if cancel is not None and cancel.is_set():
                break
            if not name.lower().endswith(".lua"):
                continue
            path = os.path.join(dirpath, name)
            relative = os.path.relpath(path, root)
            try:
                with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                scan.read_errors += 1
                continue
            scan.files += 1

            for match in _MIN_RE.finditer(text):
                scan.declared_minimum = max(
                    scan.declared_minimum, int(match.group(1))
                )

            for match in _CMP_RE.finditer(text):
                operator, raw_value = match.group(1), int(match.group(2))
                window = text[match.end() : match.end() + 300]
                hard_error = "error(" in window
                if hard_error and operator in ("<", "<="):
                    scan.hard_error_threshold = max(
                        scan.hard_error_threshold, raw_value
                    )
                else:
                    scan.feature_gates.setdefault(raw_value, []).append(relative)
    return scan


def _dds_format(header: bytes) -> tuple[str, int, int]:
    height, width = struct.unpack_from("<II", header, 12)
    flags = struct.unpack_from("<I", header, 80)[0]
    fourcc = header[84:88]
    if flags & 0x4:
        name = _DDS_FOURCC.get(fourcc, fourcc.decode("latin-1", errors="replace"))
    else:
        name = "RAW%d" % struct.unpack_from("<H", header, 88)[0]
    return name, width, height


def scan_dds(
    root: str,
    supported: Iterable[str],
    *,
    cancel: "threading.Event | None" = None,
) -> DdsScan:
    """Inventory DDS formats and decoded RGBA8 footprint under ``root``.

    ``cancel``, when set, stops the walk between files or between directories
    and returns the scan gathered so far.
    """
    supported_set = set(supported)
    scan = DdsScan()
    for dirpath, _dirnames, filenames in os.walk(root):
        if cancel is not None and cancel.is_set():
            break
        for name in filenames:
            if cancel is not None and cancel.is_set():
                break
            if not name.lower().endswith(".dds"):
                continue
            path = os.path.join(dirpath, name)
            try:
                with open(path, "rb") as handle:
                    header = handle.read(DDS_HEADER_BYTES)
            except OSError:
                scan.read_errors += 1
                continue
            if len(header) < DDS_HEADER_BYTES or header[:4] != DDS_MAGIC:
                scan.read_errors += 1
                continue
            fmt, width, height = _dds_format(header)
            scan.files += 1
            scan.add_format(fmt)
            scan.max_dimension = max(scan.max_dimension, width, height)
            scan.decoded_bytes += width * height * 4
            if fmt not in supported_set:
                scan.unsupported_formats[fmt] = (
                    scan.unsupported_formats.get(fmt, 0) + 1
                )
    return scan


def scan_media(root: str, *, cancel: "threading.Event | None" = None) -> MediaScan:
    """Count audio and video extensions under ``root``.

    ``cancel``, when set, stops the walk between files or between directories
    and returns the scan gathered so far.
    """
    watched = set(AUDIO_EXTENSIONS) | set(VIDEO_EXTENSIONS)
    scan = MediaScan()
    for dirpath, _dirnames, filenames in os.walk(root):
        if cancel is not None and cancel.is_set():
            break
        for name in filenames:
            if cancel is not None and cancel.is_set():
                break
            extension = os.path.splitext(name)[1].lower().lstrip(".")
            if extension in watched:
                scan.counts[extension] = scan.counts.get(extension, 0) + 1
    return scan


def _capability(
    key: str,
    status: Status,
    summary: str,
    evidence: Iterable[Evidence] = (),
) -> Capability:
    return Capability(key=key, status=status, summary=summary, evidence=list(evidence))


def assess(
    profile: EngineProfile,
    lua: LuaScan,
    dds: DdsScan,
    media: MediaScan,
    config: ConfigScan,
    source_profile: EngineProfile | None = None,
) -> AuditResult:
    """Compare scans against ``profile`` and produce findings and a matrix."""
    result = AuditResult(
        profile=profile,
        source_profile=source_profile,
        lua=lua,
        dds=dds,
        media=media,
        config=config,
    )

    result.capabilities.append(
        _capability(
            "engine_identity",
            Status.VERIFIED,
            f"{profile.display_name}: engine {profile.engine_version}, "
            f"{profile.abi}, minSdk {profile.min_android_sdk}",
            profile.provenance,
        )
    )

    required = lua.required_revision
    if required > profile.lua_api_revision:
        result.findings.append(
            Finding(
                "blocker",
                "lua_api",
                f"Lua sources require API revision {required}, target provides "
                f"{profile.lua_api_revision}.",
                "Use a newer target engine or remove/replace the requiring mod.",
            )
        )
        lua_status = Status.BLOCKED
    else:
        lua_status = Status.VERIFIED
    gates = lua.gates_above(profile.lua_api_revision)
    if gates:
        detail = ", ".join(
            f"revision {value}: {len(files)} file(s)"
            for value, files in gates.items()
        )
        result.findings.append(
            Finding(
                "warning",
                "lua_feature_gates",
                "Some optional Lua features are gated above the target revision "
                f"and will silently fall back: {detail}.",
                "Record the degraded features and confirm they are acceptable.",
            )
        )
    result.capabilities.append(
        _capability(
            "lua_api",
            lua_status,
            f"Lua sources require revision {required or 'none'}; target provides "
            f"{profile.lua_api_revision}."
            + (f" Optional gates above target: {sorted(gates)}." if gates else ""),
            lua_evidence(lua),
        )
    )

    if dds.unsupported_formats:
        names = ", ".join(
            f"{name} x{count}" for name, count in dds.unsupported_formats.items()
        )
        result.findings.append(
            Finding(
                "blocker",
                "texture_format",
                f"DDS formats without a verified decode path on the target: {names}.",
                "Convert these textures to a verified format or replace the mod.",
            )
        )
    if dds.max_dimension > profile.max_texture_size:
        result.findings.append(
            Finding(
                "blocker",
                "texture_dimension",
                f"Largest DDS dimension {dds.max_dimension} exceeds the target "
                f"limit {profile.max_texture_size}.",
                "Resize the offending textures before packaging.",
            )
        )
    if dds.decoded_bytes > profile.texture_decoded_budget_bytes:
        result.findings.append(
            Finding(
                "warning",
                "texture_memory",
                f"Decoded RGBA8 footprint of all DDS is "
                f"{dds.decoded_bytes / 1024**3:.1f} GiB, above the "
                f"{profile.texture_decoded_budget_bytes / 1024**3:.1f} GiB "
                "screening budget. The target expands S3TC in software.",
                "Plan a texture budget tier and verify runtime memory on device.",
            )
        )
    texture_status = (
        Status.BLOCKED
        if dds.unsupported_formats or dds.max_dimension > profile.max_texture_size
        else Status.NEEDS_DEVICE_TEST
    )
    result.capabilities.append(
        _capability(
            "textures",
            texture_status,
            f"{dds.files} DDS, {len(dds.formats)} formats, max dimension "
            f"{dds.max_dimension}, decoded {dds.decoded_bytes / 1024**3:.1f} GiB. "
            f"{profile.texture_decode}.",
            (
                Evidence(
                    "Texture formats present",
                    "scan_dds",
                    ", ".join(
                        f"{name}={count}" for name, count in dds.formats.items()
                    ),
                ),
            ),
        )
    )

    unsupported_media = sorted(
        extension
        for extension in media.counts
        if extension in profile.unsupported_media_extensions
    )
    if unsupported_media:
        result.findings.append(
            Finding(
                "blocker",
                "media_codec",
                "Media extensions the target FFmpeg build does not decode: "
                + ", ".join(unsupported_media)
                + ".",
                "Transcode to a compiled codec or keep the original if unused.",
            )
        )
    unknown_media = sorted(
        extension
        for extension in media.counts
        if extension not in AUDIO_EXTENSIONS
        and extension not in VIDEO_EXTENSIONS
        and extension not in profile.unsupported_media_extensions
    )
    if unknown_media:
        result.findings.append(
            Finding(
                "warning",
                "media_unknown",
                "Media extensions not classified for the target: "
                + ", ".join(unknown_media)
                + ".",
                "Verify decode and timing on device before converting.",
            )
        )
    media_status = Status.BLOCKED if unsupported_media else Status.NEEDS_DEVICE_TEST
    result.capabilities.append(
        _capability(
            "media",
            media_status,
            "Audio extensions: "
            + (", ".join(f"{k}={v}" for k, v in sorted(media.audio.items())) or "none")
            + "; video extensions: "
            + (", ".join(f"{k}={v}" for k, v in sorted(media.video.items())) or "none")
            + f". Target decoders: {', '.join(sorted(profile.audio_codecs | profile.video_codecs))}.",
        )
    )

    if config.missing_content or config.missing_groundcover:
        result.findings.append(
            Finding(
                "blocker",
                "content_missing",
                f"{len(config.missing_content)} content and "
                f"{len(config.missing_groundcover)} groundcover entries have no "
                "loose file.",
                "Resolve through the inventory workstream before packaging.",
            )
        )
    result.capabilities.append(
        _capability(
            "content",
            Status.BLOCKED
            if (config.missing_content or config.missing_groundcover)
            else Status.VERIFIED,
            f"{len(config.content)} content entries, {len(config.groundcover)} "
            f"groundcover entries, {len(config.data_dirs)} data directories; "
            f"{len(config.missing_content)} content and "
            f"{len(config.missing_groundcover)} groundcover missing loose.",
        )
    )

    result.capabilities.append(
        _capability(
            "postprocessing",
            Status.NEEDS_DEVICE_TEST,
            "Post-processing API revision "
            f"{profile.postprocessing_api_revision}. Arbitrary OMWFX packs must "
            "compile under the GLES2/GL4ES shader path; the PC chain is not "
            "bundled with the target.",
        )
    )

    result.capabilities.append(
        _capability(
            "storage_launcher",
            Status.NEEDS_DEVICE_TEST,
            f"minSdk {profile.min_android_sdk}, targetSdk "
            f"{profile.target_android_sdk}, legacy storage "
            f"{'enabled' if profile.legacy_storage else 'disabled'}; SAF folder "
            "picker behaviour and install/launch are not verified without the app.",
        )
    )

    if source_profile is not None:
        if source_profile.save_format > profile.save_format:
            result.findings.append(
                Finding(
                    "blocker",
                    "save_format",
                    f"Source saves are {source_profile.save_format}; target reads "
                    f"{profile.save_format}. Save downgrade is not supported.",
                    "Start a new target save or migrate only 0.51-compatible saves.",
                )
            )
            save_status = Status.BLOCKED
        else:
            save_status = Status.NEEDS_DEVICE_TEST
        result.capabilities.append(
            _capability(
                "saves",
                save_status,
                f"Source save format {source_profile.save_format}; target "
                f"{profile.save_format}.",
            )
        )

    result.capabilities.append(
        _capability(
            "device_runtime",
            Status.NEEDS_DEVICE_TEST,
            "GL extension string, shader compilation, thermals, frame time and "
            "app storage behaviour require a read-only runtime probe and explicit "
            "approval before any install or launch.",
        )
    )
    return result


def lua_evidence(scan: LuaScan) -> list[Evidence]:
    if scan.files == 0:
        return []
    return [
        Evidence(
            "Lua API revision scan",
            "scan_lua",
            f"{scan.files} Lua file(s); declared minimum "
            f"{scan.declared_minimum}; hard-error threshold "
            f"{scan.hard_error_threshold}; "
            f"{len(scan.feature_gates)} comparison threshold(s).",
        )
    ]
