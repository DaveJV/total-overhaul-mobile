"""Coarse asset kind classification by file extension.

Inventory owns the coarse ``kind``; finer subtypes (diffuse/normal/UI, codec
classes, ...) belong to the textures and media workstreams.  Classification is
case-insensitive on the ASCII extension only, matching how the engine builds
per-extension collections (``Misc::StringUtils::ciEndsWith``).
"""

from __future__ import annotations

KIND_BY_EXTENSION = {
    # Images loaded through OSG image plugins / GUI textures.
    ".dds": "texture",
    ".tga": "texture",
    ".png": "texture",
    ".jpg": "texture",
    ".jpeg": "texture",
    ".bmp": "texture",
    ".ktx": "texture",
    ".ktx2": "texture",
    # Geometry and animation.
    ".nif": "mesh",
    ".osg": "mesh",
    ".osgt": "mesh",
    ".osgb": "mesh",
    ".osgx": "mesh",
    ".ive": "mesh",
    ".kf": "animation",
    ".kfa": "animation",
    # Audio and video.
    ".wav": "sound",
    ".mp3": "sound",
    ".ogg": "sound",
    ".flac": "sound",
    ".opus": "sound",
    ".bik": "video",
    ".bk2": "video",
    ".mp4": "video",
    ".webm": "video",
    ".avi": "video",
    ".mkv": "video",
    ".m4v": "video",
    # Content files and archives.
    ".esm": "plugin",
    ".esp": "plugin",
    ".omwgame": "plugin",
    ".omwaddon": "plugin",
    ".omwscripts": "plugin",
    ".bsa": "archive",
    ".ba2": "archive",
    # Scripts and shaders.
    ".lua": "script",
    ".omwscript": "script",
    ".omwfx": "shader",
    ".glsl": "shader",
    ".vert": "shader",
    ".frag": "shader",
    ".geom": "shader",
    ".tesc": "shader",
    ".tese": "shader",
    ".comp": "shader",
    ".cg": "shader",
    ".hlsl": "shader",
    # Fonts and UI descriptions.
    ".fnt": "font",
    ".ttf": "font",
    ".otf": "font",
    ".xml": "ui",
    ".layout": "ui",
    ".skin": "ui",
    # Plain configuration data shipped by mods.
    ".cfg": "config",
    ".ini": "config",
    ".json": "config",
    ".toml": "config",
    ".yaml": "config",
    ".yml": "config",
    ".txt": "text",
    ".md": "text",
}

KINDS = (
    "texture",
    "mesh",
    "animation",
    "sound",
    "video",
    "plugin",
    "archive",
    "script",
    "shader",
    "font",
    "ui",
    "config",
    "text",
    "other",
)


def split_extension(name: str) -> str:
    """Return the lowercased ASCII extension including the leading dot.

    Uses the last dot in the final path component, matching
    ``std::filesystem::path::extension``; a leading dot (``.hidden``) is not an
    extension.
    """
    filename = name.replace("\\", "/").rsplit("/", 1)[-1]
    dot = filename.rfind(".")
    if dot <= 0:
        return ""
    return ascii_only_lower(filename[dot:])


def ascii_only_lower(value: str) -> str:
    return "".join(
        chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value
    )


def classify_extension(name: str) -> str:
    return KIND_BY_EXTENSION.get(split_extension(name), "other")
