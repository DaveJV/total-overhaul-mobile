"""Synthetic archive fixtures for inventory tests.

Writes a version 0x100 BSA with the same layout the reader expects.  No game
data is used or needed.
"""

from __future__ import annotations

import struct
from pathlib import Path


def write_bsa(
    path: Path,
    members: list[tuple[bytes, bytes]],
    *,
    version: int = 0x100,
) -> Path:
    """Write ``members`` as ``(raw_name, content)`` pairs to ``path``."""
    names = b""
    name_offsets: list[int] = []
    for raw_name, _content in members:
        name_offsets.append(len(names))
        names += raw_name + b"\0"

    file_count = len(members)
    dir_size = 12 * file_count + len(names)

    data = b""
    size_offset: list[tuple[int, int]] = []
    for _raw_name, content in members:
        size_offset.append((len(content), len(data)))
        data += content

    payload = bytearray()
    payload += struct.pack("<III", version, dir_size, file_count)
    for size, offset in size_offset:
        payload += struct.pack("<II", size, offset)
    for name_offset in name_offsets:
        payload += struct.pack("<I", name_offset)
    payload += names
    payload += b"\0" * (8 * file_count)
    payload += data

    path.write_bytes(bytes(payload))
    return path
