"""Semantic texture classification with configurable suffixes.

Morrowind/OpenMW texture sets use filename suffixes for normal, specular,
height, glow and mask maps.  The defaults are deliberately conservative: a
recognised non-diffuse suffix is kept out of the primary projection, and UI,
lookup, support and special-format assets are protected outright.  Callers can
supply a JSON override with different suffix or protection lists.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields
from pathlib import Path

from .headers import TextureMeta

POLICY_PROJECT = "project"
POLICY_CONDITIONAL = "conditional"
POLICY_PROTECT = "protect"

CLASS_POLICY = {
    "diffuse": POLICY_PROJECT,
    "detail": POLICY_PROJECT,
    "glow": POLICY_PROJECT,
    "normal": POLICY_CONDITIONAL,
    "specular": POLICY_CONDITIONAL,
    "height": POLICY_CONDITIONAL,
    "alpha": POLICY_CONDITIONAL,
    "material": POLICY_CONDITIONAL,
    "ui": POLICY_PROTECT,
    "lookup": POLICY_PROTECT,
    "support": POLICY_PROTECT,
    "environment": POLICY_PROTECT,
    "special": POLICY_PROTECT,
}

SEMANTIC_CLASSES = tuple(CLASS_POLICY)


@dataclass(frozen=True)
class SemanticConfig:
    """Configurable suffix and protection rules.

    Suffixes match the final underscore-delimited token of the filename stem.
    Path roots and name prefixes/fragments are matched case-insensitively on
    ASCII, matching the inventory's ASCII-only normalization.
    """

    normal_suffixes: tuple[str, ...] = ("n", "nh", "normal", "norm", "nm")
    specular_suffixes: tuple[str, ...] = ("spec", "specular", "s")
    height_suffixes: tuple[str, ...] = ("h", "height", "bump", "parallax", "disp", "displacement")
    glow_suffixes: tuple[str, ...] = ("g", "glow", "emissive")
    alpha_suffixes: tuple[str, ...] = ("mask", "alpha", "opacity", "opac")
    environment_suffixes: tuple[str, ...] = ("env", "cube", "cm", "cubemap")
    lookup_suffixes: tuple[str, ...] = ("lut", "lup", "palette", "colorchart", "chart", "lookup")
    detail_suffixes: tuple[str, ...] = ("detail", "detailmap")
    material_suffixes: tuple[str, ...] = ("ao", "rough", "roughness", "metal", "metalness", "gloss", "glossiness", "orm", "mra")
    special_suffixes: tuple[str, ...] = ()

    ui_path_roots: tuple[str, ...] = (
        "icons",
        "bookart",
        "splash",
        "font",
        "fonts",
        "ui",
        "menu",
        "hudm_textures",
    )
    support_path_roots: tuple[str, ...] = (
        "screenshots",
        "screenies",
        "captures",
        "docs",
        "fomod",
        "examples",
        "optional",
        "scripts",
        "materials",
        "textures-optional",
    )
    ui_name_prefixes: tuple[str, ...] = (
        "menu_",
        "tx_menu",
        "icon_",
        "cursor_",
        "loadscreen",
        "splash_",
        "logo_",
    )
    ui_name_fragments: tuple[str, ...] = (
        "_icon",
        "_button",
        "_cursor",
        "_scroll",
        "_menu",
        "_loadscreen",
        "_splash",
        "_logo",
    )

    @classmethod
    def from_mapping(cls, data: dict) -> "SemanticConfig":
        known = {item.name for item in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"unknown semantic config keys: {unknown}")
        payload = {}
        for key, value in data.items():
            if isinstance(value, list):
                value = tuple(str(item).lower() for item in value)
            payload[key] = value
        return cls(**payload)

    @classmethod
    def load(cls, path: Path) -> "SemanticConfig":
        return cls.from_mapping(json.loads(path.read_text(encoding="utf-8")))

    def to_dict(self) -> dict:
        return {
            item.name: list(getattr(self, item.name))
            for item in fields(self)
        }


DEFAULT_CONFIG = SemanticConfig()


def _ascii_lower(value: str) -> str:
    return "".join(chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value)


def _parts(relative_path: str) -> tuple[list[str], str, str]:
    normalized = _ascii_lower(relative_path.replace("\\", "/"))
    parts = [part for part in normalized.split("/") if part]
    filename = parts[-1] if parts else ""
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    return parts, filename, stem


def _token_matches(stem: str, suffixes: tuple[str, ...]) -> str | None:
    if not suffixes:
        return None
    tokens = stem.split("_")
    last = tokens[-1] if tokens else ""
    if last in suffixes:
        return last
    for suffix in suffixes:
        if stem.endswith("_" + suffix):
            return suffix
    return None


def _format_is_supported(meta: TextureMeta | None) -> bool:
    if meta is None:
        return True
    label = meta.format_label
    return label.startswith(("BC1", "BC2", "BC3", "UNCOMPRESSED_"))


def classify_semantic(
    relative_path: str,
    meta: TextureMeta | None = None,
    config: SemanticConfig = DEFAULT_CONFIG,
) -> str:
    """Return one semantic class for a texture path and optional DDS metadata."""

    parts, _filename, stem = _parts(relative_path)
    roots = set(parts[:-1])

    if meta is not None and (
        meta.volume
        or meta.cubemap
        or meta.array_size > 1
        or not _format_is_supported(meta)
    ):
        return "special"

    if roots & set(config.ui_path_roots):
        return "ui"
    if any(stem.startswith(prefix) for prefix in config.ui_name_prefixes):
        return "ui"
    if any(fragment in stem for fragment in config.ui_name_fragments):
        return "ui"

    if roots & set(config.support_path_roots):
        return "support"

    if _token_matches(stem, config.special_suffixes):
        return "special"
    if _token_matches(stem, config.lookup_suffixes):
        return "lookup"
    if _token_matches(stem, config.normal_suffixes):
        return "normal"
    if _token_matches(stem, config.specular_suffixes):
        return "specular"
    if _token_matches(stem, config.height_suffixes):
        return "height"
    if _token_matches(stem, config.glow_suffixes):
        return "glow"
    if _token_matches(stem, config.alpha_suffixes):
        return "alpha"
    if _token_matches(stem, config.environment_suffixes):
        return "environment"
    if _token_matches(stem, config.detail_suffixes):
        return "detail"
    if _token_matches(stem, config.material_suffixes):
        return "material"
    return "diffuse"


def policy_for(semantic_class: str) -> str:
    return CLASS_POLICY.get(semantic_class, POLICY_PROTECT)


def protection_reasons(
    relative_path: str,
    meta: TextureMeta | None,
    semantic_class: str,
    *,
    is_dds: bool,
    config: SemanticConfig = DEFAULT_CONFIG,
) -> list[str]:
    """Return non-empty reasons that force a keep decision."""

    reasons: list[str] = []
    policy = policy_for(semantic_class)
    if policy == POLICY_PROTECT:
        if semantic_class == "special":
            if meta is not None:
                if meta.volume:
                    reasons.append("volume_texture")
                if meta.cubemap:
                    reasons.append("cubemap")
                if meta.array_size > 1:
                    reasons.append("texture_array")
                if not _format_is_supported(meta):
                    reasons.append(f"unsupported_format:{meta.format_label}")
            else:
                reasons.append("special_semantic")
        else:
            reasons.append(f"protected_class:{semantic_class}")
    if not is_dds:
        reasons.append("non_dds_texture")
    return reasons
