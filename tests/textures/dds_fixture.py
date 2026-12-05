"""Synthetic DDS fixtures with correct mip payload sizes and flags.

Fixtures are generated in temporary directories by tests; no binary assets are
committed.
"""

from __future__ import annotations

import struct

DDSD_CAPS = 0x1
DDSD_HEIGHT = 0x2
DDSD_WIDTH = 0x4
DDSD_PITCH = 0x8
DDSD_PIXELFORMAT = 0x1000
DDSD_MIPMAPCOUNT = 0x20000
DDSD_LINEARSIZE = 0x80000
DDPF_ALPHAPIXELS = 0x1
DDPF_FOURCC = 0x4
DDPF_RGB = 0x40
DDPF_LUMINANCE = 0x20000
DDSCAPS_COMPLEX = 0x8
DDSCAPS_TEXTURE = 0x1000
DDSCAPS_MIPMAP = 0x400000
DDSCAPS2_CUBEMAP = 0x200
DDSCAPS2_VOLUME = 0x200000

_DXGI_BLOCK_BYTES = {
    71: 8,  # BC1_UNORM
    72: 8,  # BC1_UNORM_SRGB
    74: 16,  # BC2_UNORM
    75: 16,  # BC2_UNORM_SRGB
    77: 16,  # BC3_UNORM
    78: 16,  # BC3_UNORM_SRGB
    80: 8,  # BC4_UNORM
    83: 16,  # BC5_UNORM
    95: 16,  # BC6H_UF16
    96: 16,  # BC6H_SF16
    98: 16,  # BC7_UNORM
    99: 16,  # BC7_UNORM_SRGB
}
_DXGI_PIXEL_BYTES = {2: 16, 10: 8, 28: 4, 29: 4, 87: 4, 91: 4}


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
    dxgi_format: int | None = None,
) -> int:
    total = 0
    for index, (level_w, level_h) in enumerate(_mip_dimensions(width, height)):
        if index >= mipmaps:
            break
        level_depth = max(1, depth >> index)
        if dxgi_format is not None:
            if dxgi_format in _DXGI_BLOCK_BYTES:
                level = _blocks(level_w) * _blocks(level_h) * _DXGI_BLOCK_BYTES[dxgi_format]
            else:
                level = level_w * level_h * _DXGI_PIXEL_BYTES.get(dxgi_format, 4)
        elif fourcc == b"DXT1":
            level = _blocks(level_w) * _blocks(level_h) * 8
        elif fourcc in (b"DXT2", b"DXT3", b"DXT4", b"DXT5"):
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
    payload_override: bytes | None = None,
    extra_payload: int = 0,
    truncate_payload: int = 0,
    flags_override: int | None = None,
    caps_override: int | None = None,
    pitch_override: int | None = None,
) -> bytes:
    flags = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT
    caps = DDSCAPS_TEXTURE
    if mipmaps > 1:
        flags |= DDSD_MIPMAPCOUNT
        caps |= DDSCAPS_COMPLEX | DDSCAPS_MIPMAP
    if dxgi_format is None:
        pf_flags = DDPF_FOURCC if fourcc else DDPF_RGB
        if rgb_masks[3]:
            pf_flags |= DDPF_ALPHAPIXELS
        pf = struct.pack("<II4sIIIII", 32, pf_flags, fourcc, bit_count, *rgb_masks)
        pitch = pitch_override
        if pitch is None:
            if fourcc:
                flags |= DDSD_LINEARSIZE
                pitch = payload_size(width, height, 1, fourcc, bit_count=bit_count)
            else:
                flags |= DDSD_PITCH
                pitch = width * ((bit_count + 7) // 8)
    else:
        pf = struct.pack("<II4sIIIII", 32, DDPF_FOURCC, b"DX10", 0, 0, 0, 0, 0)
        pitch = pitch_override
        if pitch is None:
            flags |= DDSD_LINEARSIZE
            pitch = payload_size(width, height, 1, b"", dxgi_format=dxgi_format)
    if flags_override is not None:
        flags = flags_override
    if caps_override is not None:
        caps = caps_override
    header = struct.pack("<IIIIII", 124, flags, height, width, pitch, depth)
    header += struct.pack("<I", mipmaps) + b"\0" * 44
    header += pf
    header += struct.pack("<IIIII", caps, caps2, 0, 0, 0)
    assert len(header) == 124, len(header)
    blob = b"DDS " + header
    if dxgi_format is not None:
        blob += struct.pack("<IIIII", dxgi_format, 3, 0, array_size, 0)
    if payload_override is not None:
        blob += payload_override
    elif payload:
        blob += b"\0" * payload_size(
            width,
            height,
            max(mipmaps, 1),
            fourcc,
            bit_count=bit_count,
            depth=depth,
            dxgi_format=dxgi_format,
        )
    if extra_payload:
        blob += b"\0" * extra_payload
    if truncate_payload:
        blob = blob[:-truncate_payload]
    return blob


def write_dds(path, **kwargs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_dds(**kwargs))
