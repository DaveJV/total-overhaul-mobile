"""Pinned engine profiles used by the G0.5 compatibility audit.

Values are copied from public build configuration and read-only local probes.
They are deliberately data, not guesses: each profile carries the source that
established the value so a reviewer can re-check it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import Evidence


@dataclass(frozen=True)
class EngineProfile:
    """Capabilities that can be established without running the target app."""

    key: str
    display_name: str
    engine_version: str
    lua_api_revision: int
    postprocessing_api_revision: int
    abi: str
    min_android_sdk: int
    target_android_sdk: int
    graphics_backend: str
    osg_revision: str
    ffmpeg_version: str
    audio_codecs: frozenset[str]
    video_codecs: frozenset[str]
    demuxers: frozenset[str]
    texture_formats: frozenset[str]
    texture_decode: str
    max_texture_size: int
    texture_decoded_budget_bytes: int
    save_format: str
    legacy_storage: bool
    unsupported_media_extensions: frozenset[str] = field(default_factory=frozenset)
    provenance: tuple[Evidence, ...] = ()

    def supports_audio(self, codec: str) -> bool:
        return codec in self.audio_codecs

    def supports_video(self, codec: str) -> bool:
        return codec in self.video_codecs

    def supports_texture_format(self, name: str) -> bool:
        return name in self.texture_formats


APK_051_020_SHA256 = (
    "d8714a4bd4a31a6301250ace20fe76fd5e06750dc34dd00eccf924fb81ba7c5f"
)

ANDIWELI_051_020 = EngineProfile(
    key="andiweli-0.51.0-20",
    display_name="OpenMW Android 0.51.0-20 (Andiweli)",
    engine_version="0.51.0",
    lua_api_revision=129,
    postprocessing_api_revision=5,
    abi="arm64-v8a",
    min_android_sdk=21,
    target_android_sdk=29,
    graphics_backend="OpenGL ES 2.0 via GL4ES, OSG GL1 profile",
    osg_revision=(
        "openmw/osg 69cfecebfb6dc703b42e8de39eed750a84a87489 "
        "(3.6 branch, committed 2022-11-15)"
    ),
    ffmpeg_version="6.1 (static, --disable-asm)",
    audio_codecs=frozenset({"mp3", "wav", "pcm", "opus", "vorbis"}),
    video_codecs=frozenset({"bink", "vp8", "vp9"}),
    demuxers=frozenset({"mp3", "bink", "wav", "matroska", "ogg"}),
    texture_formats=frozenset(
        {"DXT1", "DXT3", "DXT5", "RAW16", "RAW24", "RAW32"}
    ),
    texture_decode=(
        "S3TC is expanded in software by GL4ES to RGBA8; "
        "LIBGL_AVOID16BITS defaults to 1 on non-PowerVR hardware"
    ),
    max_texture_size=16384,
    # Screening threshold for a 12 GB shared-memory phone, not a measured limit.
    texture_decoded_budget_bytes=4 * 1024**3,
    save_format="0.51",
    legacy_storage=True,
    unsupported_media_extensions=frozenset(
        {"mp4", "m4a", "aac", "flac", "avi", "mov", "wmv"}
    ),
    provenance=(
        Evidence(
            "Release asset and digest",
            "https://github.com/Andiweli/OpenMW-Android/releases/tag/0.51.0-20",
            f"OpenMW.0.51-20.apk, 44,374,253 bytes, sha256 {APK_051_020_SHA256}",
        ),
        Evidence(
            "Engine and Lua API revision",
            "https://github.com/OpenMW/openmw/blob/openmw-0.51.0/CMakeLists.txt",
            "OPENMW_LUA_API_REVISION 129; OPENMW_POSTPROCESSING_API_REVISION 5",
        ),
        Evidence(
            "Android build identity and ABI",
            "https://github.com/Andiweli/OpenMW-Android/blob/main/source/app/build.gradle",
            "versionName 0.51.0-20, versionCode 5120, minSdk 21, targetSdk 29, "
            "abiFilters arm64-v8a, GLES2/GL4ES runtime gate",
        ),
        Evidence(
            "Graphics stack",
            "https://github.com/Andiweli/OpenMW-Android/blob/main/source/buildscripts/CMakeLists.txt",
            "GL4ES 5ac069d82ad8ca2cc3c574484e4c5bad880db83e, OSG GL1 profile, "
            "GL2/GL3/GLES2 OSG disabled, FFmpeg 6.1 static",
        ),
        Evidence(
            "Texture decode path",
            "https://github.com/Andiweli/OpenMW-Android/blob/main/source/buildscripts/patches/openmw/android_main.cpp",
            "nativeInit sets OPENMW_DECOMPRESS_TEXTURES=1; GL4ES software-expands "
            "DXT1/DXT3/DXT5 and advertises the S3TC extension string",
        ),
        Evidence(
            "Bundled media decoders",
            "https://github.com/Andiweli/OpenMW-Android/blob/main/source/buildscripts/CMakeLists.txt",
            "FFmpeg configured with mp3, bink, binkaudio_rdft, binkaudio_dct, "
            "pcm_*, vp8, vp9, opus, vorbis; demuxers mp3, bink, wav, matroska, ogg",
        ),
    ),
)


PC_052 = EngineProfile(
    key="openmw-0.52.0",
    display_name="OpenMW 0.52.0 RC2 (tag openmw-52-rc2, 6faeafe1b6)",
    engine_version="0.52.0",
    lua_api_revision=166,
    postprocessing_api_revision=5,
    abi="x86_64",
    min_android_sdk=0,
    target_android_sdk=0,
    graphics_backend="Desktop OpenGL 4.6 compatibility profile",
    osg_revision="3.6.5 (local openmw.log)",
    ffmpeg_version="8.x (avcodec-62 DLLs)",
    audio_codecs=frozenset({"mp3", "wav", "pcm", "opus", "vorbis", "flac"}),
    video_codecs=frozenset({"bink", "vp8", "vp9", "h264", "hevc"}),
    demuxers=frozenset({"mp3", "bink", "wav", "matroska", "ogg", "mov"}),
    texture_formats=frozenset(
        {"DXT1", "DXT3", "DXT5", "BC5", "BC7", "RAW16", "RAW24", "RAW32"}
    ),
    texture_decode="GPU-native compressed textures",
    max_texture_size=16384,
    texture_decoded_budget_bytes=16 * 1024**3,
    save_format="0.52",
    legacy_storage=False,
    unsupported_media_extensions=frozenset(),
    provenance=(
        Evidence(
            "Desktop engine identity",
            r"My Games/openmw/openmw.log (local read-only probe)",
            "OpenMW version 0.52.0, revision 6faeafe1b6 (RC2 tag commit), "
            "OSG 3.6.5, FFmpeg avcodec-62",
        ),
        Evidence(
            "Desktop Lua API revision",
            "https://github.com/OpenMW/openmw/blob/openmw-52-rc2/CMakeLists.txt",
            "OPENMW_LUA_API_REVISION 166",
        ),
    ),
)
