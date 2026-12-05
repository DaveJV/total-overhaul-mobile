"""Exact integer size projections for DDS surfaces and mip chains.

Formulas are analytical: BC1 uses 8 bytes per 4x4 block, BC2/BC3 use 16, and
uncompressed formats use the declared bit count.  A volume's depth halves with
each mip level, matching the DDS volume layout that this workstream verified
against real headers.  No pixels are decoded.
"""

from __future__ import annotations

from dataclasses import dataclass

from .headers import TextureMeta

DEFAULT_TIERS = (1024, 2048)


def _round_half_up(value: float) -> int:
    return int(value + 0.5)


def mip_dimensions(width: int, height: int) -> list[tuple[int, int]]:
    """Return successive mip dimensions down to 1x1."""

    dimensions: list[tuple[int, int]] = []
    current_w, current_h = max(width, 1), max(height, 1)
    while True:
        dimensions.append((current_w, current_h))
        if current_w == 1 and current_h == 1:
            return dimensions
        current_w = max(1, current_w // 2)
        current_h = max(1, current_h // 2)


def full_mip_count(width: int, height: int) -> int:
    return max(1, max(width, height).bit_length())


def blocks(value: int) -> int:
    return max(1, (value + 3) // 4)


def surface_bytes(width: int, height: int, format_label: str) -> int | None:
    """Bytes for one surface, or None for a format this planner cannot size."""

    if format_label.startswith("BC1"):
        return blocks(width) * blocks(height) * 8
    if format_label.startswith(("BC2", "BC3")):
        return blocks(width) * blocks(height) * 16
    if format_label.startswith("UNCOMPRESSED_"):
        try:
            bits = int(format_label.split("_")[1].replace("BIT", ""))
        except (IndexError, ValueError):
            return None
        return width * height * ((bits + 7) // 8)
    return None


def chain_bytes(
    width: int,
    height: int,
    mipmaps: int,
    format_label: str,
    *,
    depth: int = 1,
    faces: int = 1,
    array_size: int = 1,
) -> int | None:
    """Bytes for a full mip chain, excluding the DDS header.

    ``depth`` halves at each mip level, so a 256x256x32 volume with 9 mips is
    32, 16, 8, ... slices.  ``faces`` covers cubemaps and ``array_size``
    covers DX10 arrays.
    """

    total = 0
    for index, (level_w, level_h) in enumerate(mip_dimensions(width, height)):
        if index >= mipmaps:
            break
        level_depth = max(1, depth >> index)
        level = surface_bytes(level_w, level_h, format_label)
        if level is None:
            return None
        total += level * level_depth * faces * array_size
    return total


def rgba8_chain_bytes(
    width: int,
    height: int,
    mipmaps: int,
    *,
    depth: int = 1,
    faces: int = 1,
    array_size: int = 1,
) -> int:
    """RGBA8 footprint for a mip chain.

    GL4ES on the Android target expands BC1/2/3 to RGBA8 in software, and the
    port avoids 16-bit uploads, so this is the conservative runtime estimate
    for every supported format.  It is an estimate, not a measurement.
    """

    total = 0
    for index, (level_w, level_h) in enumerate(mip_dimensions(width, height)):
        if index >= mipmaps:
            break
        level_depth = max(1, depth >> index)
        total += level_w * level_h * 4 * level_depth * faces * array_size
    return total


def project_dimensions(width: int, height: int, tier: int) -> tuple[int, int]:
    """Clamp the longest side to ``tier`` while preserving aspect ratio."""

    longest = max(width, height)
    if longest <= tier:
        return width, height
    scale = tier / longest
    return max(1, _round_half_up(width * scale)), max(1, _round_half_up(height * scale))


@dataclass(frozen=True)
class SizeProjection:
    width: int
    height: int
    mipmaps: int
    depth: int
    faces: int
    array_size: int
    resized: bool
    storage_bytes: int | None
    runtime_rgba8_bytes: int
    base_rgba8_bytes: int

    def as_dict(self) -> dict:
        return {
            "width": self.width,
            "height": self.height,
            "mipmaps": self.mipmaps,
            "depth": self.depth,
            "faces": self.faces,
            "array_size": self.array_size,
            "resized": self.resized,
            "storage_bytes": self.storage_bytes,
            "runtime_rgba8_bytes": self.runtime_rgba8_bytes,
            "base_rgba8_bytes": self.base_rgba8_bytes,
        }


def projection_for_tier(meta: TextureMeta, tier: int) -> SizeProjection:
    """Analytical projection for one texture at one long-side tier."""

    projected_w, projected_h = project_dimensions(meta.width, meta.height, tier)
    projected_mips = min(meta.mipmaps, full_mip_count(projected_w, projected_h))
    projected_mips = max(1, projected_mips)
    resized = (projected_w, projected_h) != (meta.width, meta.height)

    storage = chain_bytes(
        projected_w,
        projected_h,
        projected_mips,
        meta.format_label,
        depth=meta.depth,
        faces=meta.faces,
        array_size=meta.array_size,
    )
    if storage is not None:
        storage += meta.header_bytes

    runtime = rgba8_chain_bytes(
        projected_w,
        projected_h,
        projected_mips,
        depth=meta.depth,
        faces=meta.faces,
        array_size=meta.array_size,
    )
    base = projected_w * projected_h * 4 * meta.depth * meta.faces * meta.array_size
    return SizeProjection(
        width=projected_w,
        height=projected_h,
        mipmaps=projected_mips,
        depth=meta.depth,
        faces=meta.faces,
        array_size=meta.array_size,
        resized=resized,
        storage_bytes=storage,
        runtime_rgba8_bytes=runtime,
        base_rgba8_bytes=base,
    )


def original_storage_bytes(meta: TextureMeta) -> int | None:
    storage = chain_bytes(
        meta.width,
        meta.height,
        meta.mipmaps,
        meta.format_label,
        depth=meta.depth,
        faces=meta.faces,
        array_size=meta.array_size,
    )
    return None if storage is None else storage + meta.header_bytes


def original_runtime_rgba8_bytes(meta: TextureMeta) -> int:
    return rgba8_chain_bytes(
        meta.width,
        meta.height,
        meta.mipmaps,
        depth=meta.depth,
        faces=meta.faces,
        array_size=meta.array_size,
    )
