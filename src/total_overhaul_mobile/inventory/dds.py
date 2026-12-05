"""Read-only DDS header inspection for the texture histogram.

Only the headers are read.  The parser reports what the file declares; it does
not decode pixels and does not assume a pixel format is usable by the target
GPU.

Layout (Microsoft DDS):
* 4 bytes magic ``DDS ``
* 124-byte ``DDS_HEADER``: size, flags, height, width, pitch/linear size,
  depth, mip count, 11 reserved dwords, then a 32-byte pixel format
  (size, flags, fourCC, bit count, R/G/B/A masks), caps, caps2, caps3, caps4,
  reserved2
* optional 20-byte ``DDS_HEADER_DXT10`` when the pixel format fourCC is
  ``DX10``: dxgiFormat, resourceDimension, miscFlag, arraySize, miscFlags2
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

DDS_MAGIC = b"DDS "
HEADER_SIZE = 124
DDPF_FOURCC = 0x4
DDSCAPS2_CUBEMAP = 0x200
DDSCAPS2_VOLUME = 0x200000

DXT_FOURCC = {
    "DXT1": "BC1",
    "DXT2": "BC2",
    "DXT3": "BC2",
    "DXT4": "BC3",
    "DXT5": "BC3",
    "ATI1": "BC4",
    "BC4U": "BC4",
    "BC4S": "BC4",
    "ATI2": "BC5",
    "BC5U": "BC5",
    "BC5S": "BC5",
    "DX10": "DX10",
}

DXGI_FORMATS = {
    0: "UNKNOWN",
    2: "R32G32B32A32_FLOAT",
    10: "R16G16B16A16_FLOAT",
    28: "R8G8B8A8_UNORM",
    29: "R8G8B8A8_UNORM_SRGB",
    71: "BC1_UNORM",
    72: "BC1_UNORM_SRGB",
    74: "BC2_UNORM",
    75: "BC2_UNORM_SRGB",
    77: "BC3_UNORM",
    78: "BC3_UNORM_SRGB",
    80: "BC4_UNORM",
    83: "BC5_UNORM",
    87: "B8G8R8A8_UNORM",
    91: "B8G8R8A8_UNORM_SRGB",
    95: "BC6H_UF16",
    96: "BC6H_SF16",
    98: "BC7_UNORM",
    99: "BC7_UNORM_SRGB",
}


class DdsError(ValueError):
    """Raised for a file that is not a readable DDS header."""


@dataclass(frozen=True)
class DdsInfo:
    width: int
    height: int
    depth: int
    mipmaps: int
    fourcc: str
    format_label: str
    bit_count: int
    cubemap: bool
    volume: bool
    array_size: int
    dxgi_format: int | None


def _read(path: Path, length: int) -> bytes:
    with path.open("rb") as stream:
        return stream.read(length)


def parse_dds(path: Path) -> DdsInfo:
    data = _read(path, 4 + HEADER_SIZE + 20)
    if len(data) < 4 + HEADER_SIZE:
        raise DdsError(f"{path}: too small for a DDS header")
    if data[:4] != DDS_MAGIC:
        raise DdsError(f"{path}: missing DDS magic")

    header = data[4 : 4 + HEADER_SIZE]
    (
        size,
        _flags,
        height,
        width,
        _pitch,
        depth,
        mipmaps,
        _reserved0,
    ) = struct.unpack_from("<IIIIIIII", header, 0)
    if size != HEADER_SIZE:
        raise DdsError(f"{path}: unexpected header size {size}")
    if width == 0 or height == 0:
        raise DdsError(f"{path}: zero dimension {width}x{height}")

    pf_size, pf_flags, fourcc_raw, bit_count = struct.unpack_from("<IIII", header, 72)
    if pf_size != 32:
        raise DdsError(f"{path}: unexpected pixel format size {pf_size}")
    caps2 = struct.unpack_from("<I", header, 108)[0]

    fourcc = ""
    if pf_flags & DDPF_FOURCC:
        fourcc = fourcc_raw.to_bytes(4, "little").decode("latin-1").rstrip("\0")

    array_size = 1
    dxgi_format = None
    if fourcc == "DX10":
        if len(data) < 4 + HEADER_SIZE + 20:
            raise DdsError(f"{path}: truncated DX10 header")
        dxgi_format, _dimension, _misc, array_size, _misc2 = struct.unpack_from(
            "<IIIII", data, 4 + HEADER_SIZE
        )
        format_label = DXGI_FORMATS.get(dxgi_format, f"DXGI_{dxgi_format}")
    elif fourcc:
        format_label = DXT_FOURCC.get(fourcc, fourcc)
    elif bit_count:
        format_label = f"UNCOMPRESSED_{bit_count}BIT"
    else:
        format_label = "UNKNOWN"

    return DdsInfo(
        width=width,
        height=height,
        depth=max(depth, 1),
        mipmaps=max(mipmaps, 1),
        fourcc=fourcc,
        format_label=format_label,
        bit_count=bit_count,
        cubemap=bool(caps2 & DDSCAPS2_CUBEMAP),
        volume=bool(caps2 & DDSCAPS2_VOLUME),
        array_size=max(array_size, 1),
        dxgi_format=dxgi_format,
    )


def is_compressed(format_label: str) -> bool:
    return format_label.startswith(("BC", "DXT", "ATI")) or format_label in {
        "BC1",
        "BC2",
        "BC3",
        "BC4",
        "BC5",
        "BC6H_UF16",
        "BC6H_SF16",
        "BC7_UNORM",
        "BC7_UNORM_SRGB",
    }
