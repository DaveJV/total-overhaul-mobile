"""Streaming SHA-256 helpers and integrity checks."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

CHUNK_SIZE = 1024 * 1024


def sha256_file(path: str | Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_prefix(path: str | Path, length: int, chunk_size: int = CHUNK_SIZE) -> str:
    """Hash the first ``length`` bytes of a local file."""
    if length < 0:
        raise ValueError("length must be non-negative")
    digest = hashlib.sha256()
    remaining = length
    with open(path, "rb") as stream:
        while remaining:
            chunk = stream.read(min(chunk_size, remaining))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
    if remaining:
        raise ValueError("file is shorter than the requested prefix")
    return digest.hexdigest()


@dataclass(frozen=True)
class FileCheck:
    ok: bool
    computed: str | None = None
    reason: str = ""


def check_file(
    path: str | Path,
    *,
    expected_sha256: str | None,
    expected_bytes: int | None = None,
    compute: bool = True,
) -> FileCheck:
    """Verify existence, size and (optionally) hash of one file."""
    target = Path(path)
    try:
        stat = target.stat()
    except OSError as exc:
        return FileCheck(False, None, f"missing or unreadable: {exc}")
    if not target.is_file():
        return FileCheck(False, None, "not a regular file")
    if expected_bytes is not None and stat.st_size != expected_bytes:
        return FileCheck(
            False,
            None,
            f"size mismatch: expected {expected_bytes}, found {stat.st_size}",
        )
    if expected_sha256 is None:
        return FileCheck(True, None, "no expected hash")
    if not compute:
        return FileCheck(True, None, "hash not computed")
    computed = sha256_file(target)
    if computed.lower() != expected_sha256.lower():
        return FileCheck(False, computed, "sha256 mismatch")
    return FileCheck(True, computed, "sha256 match")


@dataclass
class HashCoverage:
    mode: str = "none"
    entries: int = 0
    verified: int = 0
    matched: int = 0
    mismatched: list[str] = field(default_factory=list)
    missing_hash: int = 0
    missing_files: list[str] = field(default_factory=list)
    bytes_hashed: int = 0

    def to_json(self) -> dict:
        return {
            "mode": self.mode,
            "entries": self.entries,
            "verified": self.verified,
            "matched": self.matched,
            "mismatched": self.mismatched,
            "missing_hash": self.missing_hash,
            "missing_files": self.missing_files,
            "bytes_hashed": self.bytes_hashed,
        }
