"""Synthetic DDS fixtures with correct mip payload sizes.

Fixtures are generated in temporary directories by tests; no binary assets are
committed.
"""

from __future__ import annotations

import struct

DDSD_CAPS = 0x1
DDSD_HEIGHT = 0x2
DDSD_WIDTH = 0x4
DDSD_PIXELFORMAT = 0x1000
DDPF_ALPHAPIXELS = 0x1
DDPF_FOURCC = 0x4
DDPF_RGB = 0x40
DDSCAPS_TEXTURE = 0x1000
DDSCAPS2_CUBEMAP = 0x200
DDSCAPS2_VOLUME = 0x200000


def _mip_dimensions(width: int, height: int) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    while True:
        result.append((width, height))
        if width == 1 and height == 1:
            return result
        width = max(1, width // 2)
        height = max(1, height // 2)


def _blocks(value: int) -> int:
    return max(1, (value + 3) // 4)


def payload_size(
    width: int,
    height: int,
    mipmaps: int,
    fourcc: bytes,
    *,
    bit_count: int = 0,
    depth: int = 1,
) -> int:
    total = 0
    for index, (level_w, level_h) in enumerate(_mip_dimensions(width, height)):
        if index >= mipmaps:
            break
        level_depth = max(1, depth >> index)
        if fourcc == b"DXT1":
            level = _blocks(level_w) * _blocks(level_h) * 8
        elif fourcc in (b"DXT3", b"DXT5"):
            level = _blocks(level_w) * _blocks(level_h) * 16
        elif fourcc:
            level = 16
        else:
            level = level_w * level_h * ((bit_count + 7) // 8)
        total += level * level_depth
    return total


def build_dds(
    *,
    width: int = 256,
    height: int = 128,
    mipmaps: int = 1,
    fourcc: bytes = b"DXT1",
    bit_count: int = 0,
    rgb_masks: tuple[int, int, int, int] = (0, 0, 0, 0),
    caps2: int = 0,
    depth: int = 1,
    dxgi_format: int | None = None,
    array_size: int = 1,
    payload: bool = True,
) -> bytes:
    flags = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT
    if dxgi_format is None:
        pf_flags = DDPF_FOURCC if fourcc else DDPF_RGB
        if rgb_masks[3]:
            pf_flags |= DDPF_ALPHAPIXELS
        pf = struct.pack("<II4sIIIII", 32, pf_flags, fourcc, bit_count, *rgb_masks)
    else:
        pf = struct.pack("<II4sIIIII", 32, DDPF_FOURCC, b"DX10", 0, 0, 0, 0, 0)
    header = struct.pack("<IIIIII", 124, flags, height, width, 0, depth)
    header += struct.pack("<I", mipmaps) + b"\0" * 44
    header += pf
    header += struct.pack("<IIIII", DDSCAPS_TEXTURE, caps2, 0, 0, 0)
    assert len(header) == 124, len(header)
    blob = b"DDS " + header
    if dxgi_format is not None:
        blob += struct.pack("<IIIII", dxgi_format, 3, 0, array_size, 0)
    if payload:
        blob += b"\0" * payload_size(width, height, max(mipmaps, 1), fourcc, bit_count=bit_count, depth=depth)
    return blob


def write_dds(path, **kwargs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_dds(**kwargs))
