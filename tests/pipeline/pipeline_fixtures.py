"""Synthetic profile fixture for the build pipeline.

Everything is generated in a temporary directory.  No game, mod or device data
is read, and no binary asset is committed.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

DDSD_CAPS = 0x1
DDSD_HEIGHT = 0x2
DDSD_WIDTH = 0x4
DDSD_PIXELFORMAT = 0x1000
DDSD_LINEARSIZE = 0x80000
DDSD_MIPMAPCOUNT = 0x20000
DDPF_FOURCC = 0x4
DDSCAPS_COMPLEX = 0x8
DDSCAPS_TEXTURE = 0x1000
DDSCAPS_MIPMAP = 0x400000
TARGET_ROOT = "/storage/emulated/0/OpenMW"


def _blocks(value: int) -> int:
    return max(1, (value + 3) // 4)


def _mip_chain(width: int, height: int, mipmaps: int) -> int:
    total = 0
    for _ in range(max(1, mipmaps)):
        total += _blocks(width) * _blocks(height) * 8
        width = max(1, width // 2)
        height = max(1, height // 2)
    return total


def build_bc1(
    width: int = 128,
    height: int = 128,
    mipmaps: int = 1,
    *,
    solid: tuple[int, int, int] = (128, 128, 255),
) -> bytes:
    """Build a valid BC1 DDS with a uniform normal-like block."""

    flags = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT | DDSD_LINEARSIZE
    caps = DDSCAPS_TEXTURE
    if mipmaps > 1:
        flags |= DDSD_MIPMAPCOUNT
        caps |= DDSCAPS_COMPLEX | DDSCAPS_MIPMAP
    header = struct.pack(
        "<IIIIII", 124, flags, height, width, _mip_chain(width, height, 1), 1
    )
    header += struct.pack("<I", mipmaps) + b"\0" * 44
    header += struct.pack("<II4sIIIII", 32, DDPF_FOURCC, b"DXT1", 0, 0, 0, 0, 0)
    header += struct.pack("<IIIII", caps, 0, 0, 0, 0)
    assert len(header) == 124

    red = (solid[0] >> 3) << 11
    green = (solid[1] >> 2) << 5
    blue = solid[2] >> 3
    color = red | green | blue
    block = struct.pack("<HHI", color, color, 0)
    payload = block * (_mip_chain(width, height, mipmaps) // 8)
    return b"DDS " + header + payload


def write_file(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


def make_fixture(root: Path) -> dict[str, Path]:
    source = root / "source"
    config_dir = source / "config"
    data_files = source / "Data Files"
    mod = source / "mod"

    write_file(data_files / "Morrowind.esm", "base" * 4)
    write_file(data_files / "Textures" / "ground.dds", build_bc1(128, 128))
    write_file(mod / "mod.esp", "mod" * 3)
    write_file(mod / "grass.esp", "grass" * 2)
    write_file(mod / "Textures" / "rock.dds", build_bc1(256, 256))

    config = "\n".join(
        [
            f'data="{data_files.as_posix()}"',
            f'data="{mod.as_posix()}"',
            "content=Morrowind.esm",
            "content=mod.esp",
            "groundcover=grass.esp",
            "encoding=win1252",
            "",
        ]
    )
    write_file(config_dir / "openmw.cfg", config)

    clearance = {
        "gate": "G0.5",
        "source": "synthetic offline profile",
        "items": {
            "Morrowind.esm": "verified",
            "mod.esp": "verified",
            "grass.esp": "verified",
        },
        "unknowns": [],
    }
    clearance_path = write_file(
        root / "compatibility.json", json.dumps(clearance, indent=2)
    )
    return {
        "root": root,
        "source": source,
        "config_dir": config_dir,
        "config": config_dir / "openmw.cfg",
        "data_files": data_files,
        "mod": mod,
        "compatibility": clearance_path,
        "staging": root / "out",
    }


def write_config(
    path: Path,
    fixture: dict[str, Path],
    *,
    staging: Path | None = None,
    target_root: str = TARGET_ROOT,
    atlas_policy: str = "pinned-required",
    texture_tier: int = 1024,
    transport: str | None = None,
) -> Path:
    staging = staging or fixture["staging"]
    deploy = ""
    if transport is not None:
        deploy = f'\n[deploy]\ntransport = "{transport}"\n'
    text = f"""
[source]
config = "{fixture['config'].as_posix()}"

[layout]
target_root = "{target_root}"

[build]
preset = "balanced"
texture_tier = {texture_tier}
package = "com.ast.openmw"
budget_gib = 1
reserve_gib = 0.1
local_reserve_gib = 0.01
atlas_policy = "{atlas_policy}"
compatibility = "{fixture['compatibility'].as_posix()}"

[output]
staging = "{staging.as_posix()}"
{deploy}""".lstrip()
    return write_file(path, text)


def write_oversized_fixture(root: Path) -> dict[str, Path]:
    """Add a single DDS above the 16384 limit that cannot be mip-stripped."""

    fixture = make_fixture(root)
    oversized = fixture["mod"] / "Textures" / "tx_imperial_atlas1_n.dds"
    write_file(oversized, build_bc1(8, 16692))
    return {**fixture, "oversized": oversized}
