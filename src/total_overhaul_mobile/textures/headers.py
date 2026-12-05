"""Read-only DDS metadata for texture planning.

``inventory.dds.parse_dds`` already parses the header fields the inventory
histogram needs.  Texture planning additionally needs the pixel-format flags,
row pitch and raw volume cap so it can keep alpha semantics and validate the
size model against real files.  This module reuses the inventory parser for
dimensions/formats and reads those extra header words without decoding pixels.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from total_overhaul_mobile.inventory.dds import DdsError, DdsInfo, is_compressed, parse_dds

DDS_MAGIC = b"DDS "
HEADER_SIZE = 124
DDS_HEADER_BYTES = 4 + HEADER_SIZE
DDS_DX10_HEADER_BYTES = DDS_HEADER_BYTES + 20

DDPF_ALPHAPIXELS = 0x1
DDPF_FOURCC = 0x4
DDPF_RGB = 0x40
DDPF_LUMINANCE = 0x20000

DDSCAPS2_CUBEMAP = 0x200
DDSCAPS2_VOLUME = 0x200000

_ALPHA_FORMATS = frozenset(
    {
        "BC2",
        "BC3",
        "BC7_UNORM",
        "BC7_UNORM_SRGB",
        "R8G8B8A8_UNORM",
        "R8G8B8A8_UNORM_SRGB",
        "B8G8R8A8_UNORM",
        "B8G8R8A8_UNORM_SRGB",
        "R16G16B16A16_FLOAT",
        "R32G32B32A32_FLOAT",
    }
)


@dataclass(frozen=True)
class TextureMeta:
    """Header facts that matter to a conservative texture plan."""

    width: int
    height: int
    depth: int
    mipmaps: int
    format_label: str
    fourcc: str
    bit_count: int
    pitch_or_linear_size: int
    alpha_pixels: bool
    alpha_capable: bool
    cubemap: bool
    volume: bool
    volume_cap: bool
    array_size: int
    dxgi_format: int | None
    header_bytes: int

    @property
    def compressed(self) -> bool:
        return is_compressed(self.format_label)

    @property
    def max_dimension(self) -> int:
        return max(self.width, self.height)

    @property
    def faces(self) -> int:
        return 6 if self.cubemap else 1


def read_texture_meta(path: Path) -> TextureMeta:
    """Parse a DDS header and attach the extra fields the planner needs."""

    info: DdsInfo = parse_dds(path)
    with path.open("rb") as stream:
        raw = stream.read(DDS_DX10_HEADER_BYTES)
    if len(raw) < DDS_HEADER_BYTES or raw[:4] != DDS_MAGIC:
        raise DdsError(f"{path}: cannot re-read DDS header")

    header = raw[4 : 4 + HEADER_SIZE]
    pitch_or_linear_size = struct.unpack_from("<I", header, 16)[0]
    pf_flags = struct.unpack_from("<I", header, 76)[0]
    alpha_mask = struct.unpack_from("<I", header, 100)[0]
    caps2 = struct.unpack_from("<I", header, 108)[0]

    alpha_pixels = bool(pf_flags & DDPF_ALPHAPIXELS) or bool(alpha_mask)
    alpha_capable = alpha_pixels or info.format_label in _ALPHA_FORMATS
    header_bytes = DDS_DX10_HEADER_BYTES if info.dxgi_format is not None else DDS_HEADER_BYTES

    return TextureMeta(
        width=info.width,
        height=info.height,
        depth=info.depth,
        mipmaps=info.mipmaps,
        format_label=info.format_label,
        fourcc=info.fourcc,
        bit_count=info.bit_count,
        pitch_or_linear_size=pitch_or_linear_size,
        alpha_pixels=alpha_pixels,
        alpha_capable=alpha_capable,
        cubemap=info.cubemap,
        volume=info.depth > 1,
        volume_cap=bool(caps2 & DDSCAPS2_VOLUME),
        array_size=info.array_size,
        dxgi_format=info.dxgi_format,
        header_bytes=header_bytes,
    )
