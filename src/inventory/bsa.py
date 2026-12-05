"""Minimal read-only reader for Bethesda BSA archives (version 0x100).

Layout (from ``components/bsa/bsafile.cpp`` at the pinned revisions):

* 12-byte header: ``version`` (0x100), ``dirsize``, ``filecount``
* ``filecount`` pairs of uint32 ``(size, offset)``
* ``filecount`` uint32 name offsets
* NUL-terminated name buffer, ``dirsize - 12 * filecount`` bytes
* ``filecount`` 8-byte hashes (ignored by OpenMW and by this reader)
* file data; member offsets are relative to the end of the hash table

Names are stored as single-byte text; the engine converts them from the
configured encoding (``win1252`` in this profile) to UTF-8 before normalizing.
This reader decodes with the same encoding so lookup keys match.

Only version 0x100 (``Uncompressed``) is read.  Other detected versions are
reported as unsupported instead of being silently skipped, matching the
fail-closed requirement.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from .lookup import normalize_lookup_key

BSA_VERSION_UNCOMPRESSED = 0x100
BA2_MAGIC = 0x58445442  # 'BTDX'


class BsaError(ValueError):
    """Raised for a corrupt or unsupported archive."""


@dataclass(frozen=True)
class BsaMember:
    name: str
    size: int
    offset: int


@dataclass
class BsaArchive:
    path: Path
    version: int
    file_count: int
    members: list[BsaMember]
    unsupported_reason: str | None = None

    @property
    def supported(self) -> bool:
        return self.unsupported_reason is None

    def member_logical_bytes(self) -> int:
        return sum(member.size for member in self.members)


def detect_archive_version(path: Path) -> int:
    with path.open("rb") as stream:
        head = stream.read(12)
    if len(head) < 12:
        raise BsaError(f"{path}: file too small to be an archive")
    return struct.unpack("<I", head[:4])[0]


def read_bsa(path: Path, *, encoding: str = "cp1252") -> BsaArchive:
    """Read the directory of a BSA/BA2 archive without extracting members."""
    path = Path(path)
    with path.open("rb") as stream:
        head = stream.read(12)
        if len(head) < 12:
            raise BsaError(f"{path}: file too small to be an archive")
        version, dirsize, filecount = struct.unpack("<III", head)

        if version == BA2_MAGIC:
            return BsaArchive(
                path=path,
                version=version,
                file_count=0,
                members=[],
                unsupported_reason="BA2 archives are not read by the inventory v1 reader",
            )
        if version != BSA_VERSION_UNCOMPRESSED:
            return BsaArchive(
                path=path,
                version=version,
                file_count=0,
                members=[],
                unsupported_reason=f"unsupported BSA version 0x{version:x}",
            )

        if dirsize < 12 * filecount:
            raise BsaError(f"{path}: directory size smaller than its tables")
        if filecount > 10_000_000:
            raise BsaError(f"{path}: implausible file count {filecount}")

        table = stream.read(12 * filecount)
        if len(table) != 12 * filecount:
            raise BsaError(f"{path}: truncated offset table")
        string_bytes = stream.read(dirsize - 12 * filecount)
        if len(string_bytes) != dirsize - 12 * filecount:
            raise BsaError(f"{path}: truncated name buffer")

        data_offset = 12 + dirsize + 8 * filecount
        file_size = path.stat().st_size

        members: list[BsaMember] = []
        for index in range(filecount):
            size = struct.unpack_from("<I", table, index * 8)[0]
            offset = struct.unpack_from("<I", table, index * 8 + 4)[0]
            name_offset = struct.unpack_from("<I", table, filecount * 8 + index * 4)[0]
            if name_offset >= len(string_bytes):
                raise BsaError(f"{path}: member name offset outside name buffer")
            end = string_bytes.find(b"\0", name_offset)
            if end < 0:
                raise BsaError(f"{path}: unterminated member name")
            raw_name = string_bytes[name_offset:end]
            try:
                name = raw_name.decode(encoding)
            except UnicodeDecodeError as exc:
                raise BsaError(
                    f"{path}: member name is not valid {encoding}: {raw_name!r}"
                ) from exc
            absolute = data_offset + offset
            if absolute + size > file_size:
                raise BsaError(f"{path}: member {name!r} extends past end of archive")
            members.append(BsaMember(name=name, size=size, offset=offset))

    return BsaArchive(path=path, version=version, file_count=filecount, members=members)


def index_members(archive: BsaArchive) -> dict[str, tuple[BsaMember, int]]:
    """Map lookup key to the winning member and its 0-based table position.

    OpenMW assigns ``mIndex[normalized_name] = resource`` while iterating the
    member table, so a later member with the same normalized name wins.
    """
    result: dict[str, tuple[BsaMember, int]] = {}
    for position, member in enumerate(archive.members):
        result[normalize_lookup_key(member.name)] = (member, position)
    return result
