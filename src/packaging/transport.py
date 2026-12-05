"""Resumable transfer against an explicit mock ADB transport.

There is no real ADB implementation here and none may be substituted.  The
module exists to prove resume, scope, selector and integrity behavior before a
deployment path is authorized by the integrator.

Mock semantics:

* the transfer scope must equal the exact configured game root from
  ``config-plan.json``; there is no parent, sibling or arbitrary-folder mode;
* every remote path must stay under that scope;
* a failed transfer stops before the failing chunk, leaving the prior bytes on
  the mock device, which is what a resumed ``adb push`` sees;
* an existing remote file that this transfer did not create is never deleted;
* a verified completed file is skipped on resume.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .hashing import sha256_file, sha256_prefix
from .safepaths import UnsafePath, validate_target_path

JOURNAL_SCHEMA = "packaging-transfer-1"


class TransferRefused(RuntimeError):
    """A safety gate rejected the transfer."""


class TransportError(RuntimeError):
    """The mock device returned an unexpected state."""


class TransportInterrupted(RuntimeError):
    """Injected interruption for resume tests."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def validate_serial(serial: str) -> str:
    if not serial or not serial.strip():
        raise TransferRefused("an explicit device serial is required")
    if serial.strip().lower() in {"any", "default", "*", "0"}:
        raise TransferRefused(f"device serial {serial!r} is not explicit")
    if any(char.isspace() for char in serial):
        raise TransferRefused(f"device serial {serial!r} contains whitespace")
    return serial


def _validate_scope(scope: str) -> str:
    if not scope.startswith("/"):
        raise TransferRefused("remote scope must be an absolute POSIX path")
    if ".." in scope.split("/"):
        raise TransferRefused("remote scope may not contain '..'")
    if not scope.rstrip("/"):
        raise TransferRefused("remote scope may not be the filesystem root")
    return scope.rstrip("/")


def validate_game_root(game_root: str) -> str:
    """Validate the exact configured game root a transfer may write under."""
    if not game_root or not game_root.strip():
        raise TransferRefused(
            "an exact configured game root is required for transfer"
        )
    return _validate_scope(game_root)


def _remote_path(scope: str, relative: str) -> str:
    try:
        safe = validate_target_path(relative)
    except UnsafePath as exc:
        raise TransferRefused(f"unsafe remote relative path: {exc}") from exc
    return f"{scope}/{safe}"


class MockAdbTransport:
    """In-memory/file-backed ADB stand-in.  Never talks to a device."""

    def __init__(
        self,
        serial: str,
        root: str | Path,
        *,
        capacity_bytes: int | None = None,
    ) -> None:
        self.serial = validate_serial(serial)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.capacity_bytes = capacity_bytes
        self.total_written = 0
        self.fail_after_bytes: int | None = None

    # -- path mapping -----------------------------------------------------
    def _resolve(self, remote: str) -> Path:
        if not remote.startswith("/"):
            raise TransportError(f"remote path is not absolute: {remote!r}")
        relative = remote.lstrip("/")
        if not relative:
            raise TransportError("remote path is the filesystem root")
        candidate = (self.root / relative).resolve()
        base = self.root.resolve()
        if candidate != base and base not in candidate.parents:
            raise TransportError(f"remote path escapes mock root: {remote!r}")
        return candidate

    # -- device state -----------------------------------------------------
    def stat_size(self, remote: str) -> int | None:
        path = self._resolve(remote)
        if not path.is_file():
            return None
        return path.stat().st_size

    def read_range(self, remote: str, offset: int, length: int) -> bytes:
        path = self._resolve(remote)
        with path.open("rb") as stream:
            stream.seek(offset)
            return stream.read(length)

    def hash_prefix(self, remote: str, length: int) -> str:
        digest = hashlib.sha256()
        remaining = length
        offset = 0
        while remaining:
            chunk = self.read_range(remote, offset, min(65536, remaining))
            if not chunk:
                raise TransportError("remote file shorter than requested prefix")
            digest.update(chunk)
            offset += len(chunk)
            remaining -= len(chunk)
        return digest.hexdigest()

    def sha256(self, remote: str) -> str:
        digest = hashlib.sha256()
        path = self._resolve(remote)
        with path.open("rb") as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    def truncate(self, remote: str, size: int) -> None:
        path = self._resolve(remote)
        with path.open("r+b") as stream:
            stream.truncate(size)

    def write_range(self, remote: str, offset: int, data: bytes) -> None:
        if self.fail_after_bytes is not None:
            if self.total_written + len(data) > self.fail_after_bytes:
                raise TransportInterrupted(
                    f"mock transfer interrupted at {self.total_written} bytes"
                )
        path = self._resolve(remote)
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = "r+b" if path.exists() else "wb"
        with path.open(mode) as stream:
            stream.seek(offset)
            stream.write(data)
            stream.flush()
        self.total_written += len(data)

    def used_bytes(self) -> int:
        total = 0
        for item in self.root.rglob("*"):
            if item.is_file():
                total += item.stat().st_size
        return total

    def free_bytes(self, remote_dir: str) -> int:
        if self.capacity_bytes is None:
            raise TransferRefused(
                "mock device free space was not measured; a capacity is required"
            )
        return max(self.capacity_bytes - self.used_bytes(), 0)


def open_transport(
    serial: str, *, mock_root: str | Path | None = None, capacity_bytes: int | None = None
) -> MockAdbTransport:
    """Return the mock transport only; a real transport is deliberately absent."""
    validate_serial(serial)
    if mock_root is None:
        raise TransferRefused(
            "no real ADB transport is implemented; actual deployment is refused "
            "until the integrator approves device evidence"
        )
    return MockAdbTransport(serial, mock_root, capacity_bytes=capacity_bytes)


@dataclass(frozen=True)
class TransferFile:
    local_path: Path
    remote_relative: str
    size: int
    sha256: str


@dataclass
class TransferResult:
    completed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    bytes_pushed: int = 0
    journal_path: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "completed": self.completed,
            "skipped": self.skipped,
            "bytes_pushed": self.bytes_pushed,
            "journal_path": self.journal_path,
        }


class ResumableTransfer:
    def __init__(
        self,
        transport: MockAdbTransport,
        journal_path: str | Path,
        scope: str,
        *,
        game_root: str | None = None,
        chunk_size: int = 65536,
        reserve_bytes: int = 0,
    ) -> None:
        if not isinstance(transport, MockAdbTransport):
            raise TransferRefused("only the mock transport is supported")
        if not game_root:
            raise TransferRefused(
                "no configured game root was supplied; transfer is restricted to "
                "the exact target root from config-plan.json"
            )
        expected_root = validate_game_root(game_root)
        resolved_scope = _validate_scope(scope)
        if resolved_scope != expected_root:
            raise TransferRefused(
                f"transfer scope {resolved_scope!r} is not the configured game root "
                f"{expected_root!r}"
            )
        self.transport = transport
        self.journal_path = Path(journal_path)
        self.scope = resolved_scope
        self.game_root = expected_root
        self.chunk_size = max(chunk_size, 1)
        self.reserve_bytes = reserve_bytes

    # -- journal ----------------------------------------------------------
    def _empty_journal(self) -> dict[str, Any]:
        return {
            "schema": JOURNAL_SCHEMA,
            "serial": self.transport.serial,
            "scope": self.scope,
            "updated_at": _now(),
            "files": {},
        }

    def _load_journal(self) -> dict[str, Any]:
        if not self.journal_path.is_file():
            return self._empty_journal()
        try:
            data = json.loads(self.journal_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TransferRefused(f"cannot read transfer journal: {exc}") from exc
        if not isinstance(data, dict) or data.get("schema") != JOURNAL_SCHEMA:
            raise TransferRefused("transfer journal has an unexpected schema")
        if data.get("serial") != self.transport.serial:
            raise TransferRefused("transfer journal belongs to another device")
        if data.get("scope") != self.scope:
            raise TransferRefused("transfer journal belongs to another scope")
        data.setdefault("files", {})
        return data

    def _save_journal(self, journal: dict[str, Any]) -> None:
        journal["updated_at"] = _now()
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.journal_path.with_name(self.journal_path.name + ".tmp")
        with temp.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(journal, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, self.journal_path)

    # -- transfer ---------------------------------------------------------
    def preflight(self, files: list[TransferFile]) -> int:
        required = 0
        for item in files:
            if not item.local_path.is_file():
                raise TransferRefused(f"local file missing: {item.local_path}")
            actual = item.local_path.stat().st_size
            if actual != item.size:
                raise TransferRefused(
                    f"{item.local_path}: size {actual} != declared {item.size}"
                )
            remote = _remote_path(self.scope, item.remote_relative)
            existing = self.transport.stat_size(remote) or 0
            if existing > item.size:
                journal = self._load_journal()
                if remote not in journal["files"]:
                    raise TransferRefused(
                        f"{remote}: existing file is larger than the planned file"
                    )
                required += item.size
            else:
                required += item.size - existing
        free = self.transport.free_bytes(self.scope)
        if free - self.reserve_bytes < required:
            raise TransferRefused(
                f"device space insufficient: need {required} bytes plus "
                f"{self.reserve_bytes} reserve, {free} free"
            )
        return required

    def push(self, files: list[TransferFile]) -> TransferResult:
        self.preflight(files)
        journal = self._load_journal()
        result = TransferResult(journal_path=str(self.journal_path))

        for item in files:
            remote = _remote_path(self.scope, item.remote_relative)
            local_sha = sha256_file(item.local_path)
            if local_sha.lower() != item.sha256.lower():
                raise TransferRefused(
                    f"{item.local_path}: local sha256 no longer matches the plan"
                )
            record = journal["files"].get(remote)
            existing = self.transport.stat_size(remote) or 0

            if existing == item.size:
                if self.transport.sha256(remote).lower() == item.sha256.lower():
                    record = {
                        "size": item.size,
                        "sha256": item.sha256,
                        "completed": True,
                    }
                    journal["files"][remote] = record
                    self._save_journal(journal)
                    result.skipped.append(remote)
                    continue
                if record is None:
                    raise TransferRefused(
                        f"{remote}: existing same-size file has different content; "
                        "refusing to overwrite unowned device data"
                    )
                self.transport.truncate(remote, 0)
                existing = 0
            elif existing > item.size:
                if record is None:
                    raise TransferRefused(
                        f"{remote}: existing file is larger than the planned file"
                    )
                self.transport.truncate(remote, 0)
                existing = 0

            if existing:
                local_prefix = sha256_prefix(item.local_path, existing)
                if local_prefix != self.transport.hash_prefix(remote, existing):
                    if record is None:
                        raise TransferRefused(
                            f"{remote}: existing partial file does not match this "
                            "transfer; refusing to overwrite unowned device data"
                        )
                    self.transport.truncate(remote, 0)
                    existing = 0

            offset = existing
            journal["files"][remote] = {
                "size": item.size,
                "sha256": item.sha256,
                "completed": False,
                "sent_bytes": offset,
            }
            self._save_journal(journal)
            with item.local_path.open("rb") as stream:
                stream.seek(offset)
                while offset < item.size:
                    chunk = stream.read(min(self.chunk_size, item.size - offset))
                    if not chunk:
                        raise TransportError(
                            f"{item.local_path}: local file ended early"
                        )
                    try:
                        self.transport.write_range(remote, offset, chunk)
                    except TransportInterrupted:
                        journal["files"][remote]["sent_bytes"] = (
                            self.transport.stat_size(remote) or offset
                        )
                        self._save_journal(journal)
                        raise
                    offset += len(chunk)
                    result.bytes_pushed += len(chunk)
                    journal["files"][remote]["sent_bytes"] = offset
                    self._save_journal(journal)

            final_size = self.transport.stat_size(remote) or 0
            if final_size != item.size:
                raise TransportError(
                    f"{remote}: final size {final_size} != {item.size}"
                )
            final_sha = self.transport.sha256(remote)
            if final_sha.lower() != item.sha256.lower():
                self.transport.truncate(remote, 0)
                journal["files"][remote]["completed"] = False
                self._save_journal(journal)
                raise TransportError(f"{remote}: read-back sha256 mismatch")
            journal["files"][remote] = {
                "size": item.size,
                "sha256": item.sha256,
                "completed": True,
            }
            self._save_journal(journal)
            result.completed.append(remote)

        return result
