"""Explicit-route, file-granular ADB transport.

Real ``adb push`` cannot resume at a byte offset, so resumption here is at file
granularity: a batch is pushed, then its sizes are listed, and only a journal
entry in the ``verified`` state is trusted on resume.  Partial files are always
deleted from the owned target and pushed again.

Device output is parsed under hard caps: NUL-safe ``find -print0`` listings,
bounded ``xargs`` batches fed through stdin, a maximum record size and a maximum
record count derived from the expected inventory.  Nothing is parsed with an
unbounded buffer.
"""

from __future__ import annotations

import hashlib
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .adb import (
    AdbRunner,
    Completed,
    host_argv_length,
    timeout_for,
)
from .devices import DeviceRow
from ..paths import UnsafePath, validate_target_path

MAX_REMOTE_PATH_BYTES = 4096
MAX_LISTING_RECORD_BYTES = 8 * 1024
MAX_LISTING_RECORDS = 1_000_000
STAT_CHUNK_PATHS = 2_048
STAT_CHUNK_BYTES = 256 * 1024
STAT_XARGS_N = 128
SHA_CHUNK_PATHS = 1_024
SHA_CHUNK_BYTES = 256 * 1024
SHA_XARGS_N = 64
DELETE_CHUNK_PATHS = 512
DELETE_CHUNK_BYTES = 256 * 1024
LS_MAX_RECORDS = 100_000


class TransferRefused(RuntimeError):
    """A safety or integrity gate refused the operation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class TransportError(RuntimeError):
    """The device transport failed or returned an unexpected state."""


@dataclass(frozen=True)
class Capabilities:
    stat_size: bool
    stat_filesystem: bool
    find_print0: bool
    xargs: bool
    sha256sum: bool

    @classmethod
    def none(cls) -> "Capabilities":
        return cls(False, False, False, False, False)

    def missing(self, *, require_hash: bool = False) -> list[str]:
        names = []
        if not self.stat_size:
            names.append("stat")
        if not self.find_print0:
            names.append("find -print0")
        if not self.xargs:
            names.append("xargs -0")
        if require_hash and not self.sha256sum:
            names.append("sha256sum")
        return names

    def to_json(self) -> dict[str, bool]:
        return {
            "stat_size": self.stat_size,
            "stat_filesystem": self.stat_filesystem,
            "find_print0": self.find_print0,
            "xargs": self.xargs,
            "sha256sum": self.sha256sum,
        }


def validate_absolute_root(path: str, *, label: str) -> str:
    if not isinstance(path, str) or not path:
        raise TransferRefused("remote_path_unsafe", f"{label} is empty")
    if not path.startswith("/"):
        raise TransferRefused("remote_path_unsafe", f"{label} is not absolute")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in path):
        raise TransferRefused("remote_path_unsafe", f"{label} contains a control character")
    if ".." in path.split("/"):
        raise TransferRefused("remote_path_unsafe", f"{label} contains '..'")
    cleaned = path.rstrip("/")
    if not cleaned:
        raise TransferRefused("remote_path_unsafe", f"{label} is the filesystem root")
    if len(cleaned.encode("utf-8")) > MAX_REMOTE_PATH_BYTES:
        raise TransferRefused("remote_path_too_long", f"{label} exceeds 4096 bytes")
    return cleaned


def validate_target_under_game_root(target_root: str, game_root: str) -> str:
    """A new scoped directory strictly below the user-chosen game root."""
    target = validate_absolute_root(target_root, label="target root")
    root = validate_absolute_root(game_root, label="game root")
    if target == root:
        raise TransferRefused(
            "target_not_scoped",
            "the install target must be a new directory below the game root",
        )
    if not target.startswith(root + "/"):
        raise TransferRefused(
            "target_outside_game_root",
            f"install target {target!r} is not under the game root {root!r}",
        )
    return target


def _nul_join(paths: Iterable[str]) -> bytes:
    return b"".join(path.encode("utf-8", "surrogatepass") + b"\0" for path in paths)


def _quote(*values: str) -> str:
    return " ".join(shlex.quote(value) for value in values)


class Transport:
    """Route-bound remote operations.  Never selects a device by itself."""

    def __init__(
        self,
        runner: AdbRunner,
        row: DeviceRow,
        target_root: str,
        *,
        capabilities: Capabilities | None = None,
    ) -> None:
        if (row.transport_id and runner.route_args != ("-t", row.transport_id)) or (
            not row.transport_id and runner.route_args != ("-s", row.adb_serial)
        ):
            raise TransferRefused(
                "route_mismatch", "the runner route does not match the selected row"
            )
        self.runner = runner
        self.row = row
        self.target_root = validate_absolute_root(target_root, label="target root")
        self._capabilities = capabilities

    # -- paths ------------------------------------------------------------
    def remote_path(self, relative: str) -> str:
        try:
            safe = validate_target_path(relative)
        except UnsafePath as exc:
            raise TransferRefused("unsafe_target_path", f"{relative!r}: {exc}") from exc
        remote = f"{self.target_root}/{safe}"
        if len(remote.encode("utf-8", "surrogatepass")) > MAX_REMOTE_PATH_BYTES:
            raise TransferRefused(
                "remote_path_too_long", f"{safe!r} exceeds 4096 bytes absolute"
            )
        return remote

    def require_owned(self, remote: str) -> str:
        """Refuse anything not strictly inside the selected target root."""
        cleaned = remote.rstrip("/")
        if not cleaned.startswith(self.target_root + "/"):
            raise TransferRefused(
                "outside_target", f"{remote!r} is outside {self.target_root!r}"
            )
        if cleaned == self.target_root:
            raise TransferRefused("outside_target", "refusing to operate on the target root")
        return cleaned

    # -- shell ------------------------------------------------------------
    def shell(
        self,
        script: str,
        *,
        stdin: bytes | None = None,
        timeout: float = 120.0,
        max_output_bytes: int | None = None,
    ) -> Completed:
        return self.runner.shell(
            script,
            stdin=stdin,
            timeout=timeout,
            max_output_bytes=max_output_bytes,
        )

    @staticmethod
    def _ok(completed: Completed, action: str) -> Completed:
        if not completed.ok:
            raise TransportError(
                f"{action} failed ({completed.returncode}): "
                f"{completed.error_text() or completed.text().strip()}"
            )
        return completed

    # -- queries ----------------------------------------------------------
    def exists(self, remote: str) -> bool:
        completed = self.shell(_quote("test", "-e", remote), timeout=30)
        if completed.returncode in (0, 1):
            return completed.returncode == 0
        raise TransportError(
            f"test -e failed ({completed.returncode}): {completed.error_text()}"
        )

    def is_dir(self, remote: str) -> bool:
        completed = self.shell(_quote("test", "-d", remote), timeout=30)
        if completed.returncode in (0, 1):
            return completed.returncode == 0
        raise TransportError(
            f"test -d failed ({completed.returncode}): {completed.error_text()}"
        )

    def is_file(self, remote: str) -> bool:
        completed = self.shell(_quote("test", "-f", remote), timeout=30)
        if completed.returncode in (0, 1):
            return completed.returncode == 0
        raise TransportError(
            f"test -f failed ({completed.returncode}): {completed.error_text()}"
        )

    def list_dir(self, remote: str) -> list[str]:
        completed = self.shell(
            _quote("ls", "-A", remote),
            timeout=60,
            max_output_bytes=8 * 1024 * 1024,
        )
        if completed.returncode != 0:
            if b"No such file" in completed.stderr or b"not found" in completed.stderr:
                raise TransferRefused("remote_dir_missing", f"no such directory: {remote}")
            raise TransportError(
                f"ls failed ({completed.returncode}): {completed.error_text()}"
            )
        names = completed.text().splitlines()
        if len(names) > LS_MAX_RECORDS:
            raise TransferRefused("remote_listing_too_large", "directory has too many entries")
        for name in names:
            if len(name.encode("utf-8", "surrogatepass")) > MAX_LISTING_RECORD_BYTES:
                raise TransferRefused("remote_listing_record", "directory entry is too long")
            if any(ord(char) < 0x20 or ord(char) == 0x7F for char in name):
                raise TransferRefused(
                    "remote_listing_record",
                    f"directory entry contains a control character: {name!r}",
                )
        return names

    def mkdir(self, remote: str) -> None:
        cleaned = remote.rstrip("/")
        if cleaned != self.target_root and not cleaned.startswith(
            self.target_root + "/"
        ):
            raise TransferRefused(
                "outside_target", f"{remote!r} is outside {self.target_root!r}"
            )
        self._ok(self.shell(_quote("mkdir", "-p", cleaned), timeout=60), "mkdir -p")

    def read_file(self, remote: str, *, max_bytes: int = 1024 * 1024) -> bytes:
        # exec-out keeps the device stdout raw.  A plain `adb shell cat` runs
        # through a PTY on Windows and rewrites LF to CRLF, which breaks exact
        # marker read-back comparisons.
        completed = self.runner.run(
            ["exec-out", _quote("cat", remote)],
            timeout=60,
            max_output_bytes=max_bytes,
        )
        if completed.returncode != 0:
            raise TransferRefused("remote_file_missing", f"cannot read {remote}")
        return completed.stdout

    def write_file(self, remote: str, data: bytes, *, timeout: float = 60.0) -> None:
        remote = self.require_owned(remote)
        self._ok(
            self.shell(f"cat > {shlex.quote(remote)}", stdin=data, timeout=timeout),
            "write file",
        )

    def write_file_atomic(self, remote: str, data: bytes) -> None:
        remote = self.require_owned(remote)
        temp = f"{remote}.tom-part"
        self._ok(
            self.shell(f"cat > {shlex.quote(temp)}", stdin=data, timeout=60),
            "write temp file",
        )
        self._ok(
            self.shell(_quote("mv", temp, remote), timeout=60),
            "finalize file",
        )

    def move(self, source: str, destination: str) -> None:
        self._ok(
            self.shell(_quote("mv", self.require_owned(source), self.require_owned(destination))),
            "mv",
        )

    def free_bytes(self, remote_dir: str) -> int:
        """Fresh free space from the target parent filesystem."""
        parent = remote_dir.rstrip("/") or "/"
        completed = self.shell(
            _quote("stat", "-f", "-c", "%a %S", parent), timeout=30
        )
        if completed.ok:
            parts = completed.text().split()
            if len(parts) == 2 and all(part.isdigit() for part in parts):
                return int(parts[0]) * int(parts[1])
        fallback = self.shell(_quote("df", "-P", "-k", parent), timeout=30)
        if fallback.ok:
            lines = [line for line in fallback.text().splitlines() if line.strip()]
            if len(lines) >= 2:
                fields = lines[-1].split()
                if len(fields) >= 4 and fields[3].isdigit():
                    return int(fields[3]) * 1024
        raise TransferRefused(
            "free_space_unreadable", f"cannot read free space for {parent}"
        )

    # -- capability probe -------------------------------------------------
    def probe(self, *, probe_dir: str | None = None) -> Capabilities:
        directory = probe_dir or self.target_root
        stat_size = False
        completed = self.shell(_quote("stat", "-c", "%s", directory), timeout=30)
        if completed.ok and completed.text().strip().isdigit():
            stat_size = True
        stat_filesystem = False
        completed = self.shell(
            _quote("stat", "-f", "-c", "%a %S", directory), timeout=30
        )
        if completed.ok:
            parts = completed.text().split()
            stat_filesystem = len(parts) == 2 and all(p.isdigit() for p in parts)
        find_print0 = False
        completed = self.shell(
            _quote("find", directory, "-maxdepth", "0", "-print0"),
            timeout=30,
            max_output_bytes=64 * 1024,
        )
        find_print0 = completed.ok and completed.stdout.endswith(b"\0")
        xargs = False
        completed = self.shell(
            _quote("xargs", "-0", "-n", "1", "echo"),
            stdin=b"a\0b\0",
            timeout=30,
        )
        xargs = completed.ok and completed.stdout.split() == [b"a", b"b"]
        sha256sum = False
        completed = self.shell(
            "sha256sum", stdin=b"abc", timeout=30
        )
        sha256sum = completed.ok and completed.stdout.startswith(
            b"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )
        self._capabilities = Capabilities(
            stat_size=stat_size,
            stat_filesystem=stat_filesystem,
            find_print0=find_print0,
            xargs=xargs,
            sha256sum=sha256sum,
        )
        return self._capabilities

    def capabilities(self, *, require_hash: bool = False) -> Capabilities:
        caps = self._capabilities or self.probe()
        missing = caps.missing(require_hash=require_hash)
        if missing:
            raise TransferRefused(
                "device_toolbox_incomplete",
                "the device is missing required tools: " + ", ".join(missing),
            )
        return caps

    # -- listing ----------------------------------------------------------
    def list_files(
        self,
        remote_dir: str,
        *,
        expected_files: int | None = None,
        max_records: int | None = None,
        timeout: float | None = None,
    ) -> list[str]:
        """Recursively list file paths as NUL-separated records."""
        self.capabilities()
        limit = max_records or (
            (expected_files + 1024) if expected_files is not None else 64 * 1024
        )
        limit = min(limit, MAX_LISTING_RECORDS)
        completed = self.shell(
            _quote("find", remote_dir, "-type", "f", "-print0"),
            timeout=timeout or timeout_for(expected_files=expected_files or 0),
            max_output_bytes=max(
                1024 * 1024,
                (expected_files or 64 * 1024) * (MAX_LISTING_RECORD_BYTES + 32),
            ),
        )
        self._ok(completed, "find")
        records = [record for record in completed.stdout.split(b"\0") if record]
        if len(records) > limit:
            raise TransferRefused(
                "remote_listing_too_large",
                f"{remote_dir} has more than {limit} files",
            )
        paths: list[str] = []
        for record in records:
            if len(record) > MAX_LISTING_RECORD_BYTES:
                raise TransferRefused(
                    "remote_listing_record", "a device path exceeds the record limit"
                )
            try:
                paths.append(record.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise TransferRefused(
                    "remote_listing_record", f"device returned invalid UTF-8: {exc}"
                ) from exc
        return paths

    def stat_sizes(
        self,
        paths: Sequence[str],
        *,
        timeout: float | None = None,
    ) -> dict[str, int]:
        self.capabilities()
        wanted = list(dict.fromkeys(paths))
        result: dict[str, int] = {}
        for chunk in _chunks(wanted, STAT_CHUNK_PATHS, STAT_CHUNK_BYTES):
            payload = _nul_join(chunk)
            completed = self.shell(
                _quote("xargs", "-0", "-n", str(STAT_XARGS_N), "stat", "-c", "%s %n"),
                stdin=payload,
                timeout=timeout or timeout_for(expected_files=len(chunk)),
                max_output_bytes=8 * 1024 * 1024,
            )
            self._ok(completed, "stat")
            text = completed.text()
            for line in text.splitlines():
                size_text, separator, name = line.partition(" ")
                if not separator or not size_text.isdigit() or not name:
                    raise TransportError(f"unparsable stat record: {line!r}")
                if len(name.encode("utf-8", "surrogatepass")) > MAX_LISTING_RECORD_BYTES:
                    raise TransferRefused("remote_listing_record", "stat name is too long")
                if name in result:
                    raise TransportError(f"duplicate stat record for {name!r}")
                result[name] = int(size_text)
        missing = [path for path in wanted if path not in result]
        if missing:
            raise TransferRefused(
                "remote_stat_missing", f"stat did not report {len(missing)} file(s)"
            )
        return result

    def sha256_many(
        self,
        paths: Sequence[str],
        *,
        timeout: float | None = None,
    ) -> dict[str, str]:
        caps = self.capabilities(require_hash=True)
        assert caps.sha256sum
        wanted = list(dict.fromkeys(paths))
        result: dict[str, str] = {}
        for chunk in _chunks(wanted, SHA_CHUNK_PATHS, SHA_CHUNK_BYTES):
            payload = _nul_join(chunk)
            completed = self.shell(
                _quote("xargs", "-0", "-n", str(SHA_XARGS_N), "sha256sum"),
                stdin=payload,
                timeout=timeout or timeout_for(expected_bytes=len(payload) * 64),
                max_output_bytes=16 * 1024 * 1024,
            )
            self._ok(completed, "sha256sum")
            for line in completed.text().splitlines():
                digest, separator, name = line.partition("  ")
                if not separator:
                    digest, separator, name = line.partition(" ")
                if not separator or len(digest) != 64 or not name:
                    raise TransportError(f"unparsable sha256sum record: {line!r}")
                if any(char not in "0123456789abcdefABCDEF" for char in digest):
                    raise TransportError(f"malformed sha256sum digest: {digest!r}")
                result[name] = digest.lower()
        missing = [path for path in wanted if path not in result]
        if missing:
            raise TransferRefused(
                "remote_hash_missing", f"sha256sum did not report {len(missing)} file(s)"
            )
        return result

    # -- mutations --------------------------------------------------------
    def ensure_dirs(self, remote_dirs: Iterable[str]) -> None:
        for directory in sorted(set(remote_dirs)):
            self.require_owned(directory)
            self.mkdir(directory)

    def delete_many(self, paths: Sequence[str]) -> int:
        owned = [self.require_owned(path) for path in paths]
        deleted = 0
        for chunk in _chunks(owned, DELETE_CHUNK_PATHS, DELETE_CHUNK_BYTES):
            completed = self.shell(
                _quote("xargs", "-0", "-n", "64", "rm", "-f"),
                stdin=_nul_join(chunk),
                timeout=timeout_for(expected_files=len(chunk)),
                max_output_bytes=1024 * 1024,
            )
            self._ok(completed, "rm")
            deleted += len(chunk)
        return deleted

    def remove_tree(self, remote: str) -> None:
        """Remove one entry strictly inside the owned target (never the root)."""
        owned = self.require_owned(remote)
        completed = self.shell(_quote("rm", "-rf", owned), timeout=120)
        self._ok(completed, "rm -rf")

    def push(
        self,
        local_paths: Sequence[Path],
        remote_dir: str,
    ) -> int:
        """Push files into one remote directory, chunked under the argv budget."""
        cleaned = remote_dir.rstrip("/")
        if cleaned != self.target_root and not cleaned.startswith(self.target_root + "/"):
            raise TransferRefused(
                "outside_target", f"{remote_dir!r} is outside {self.target_root!r}"
            )
        if not local_paths:
            return 0
        destination = cleaned + "/"
        pushed = 0
        batch: list[str] = []
        base = list(self.runner.route_argv) + ["push"]
        for path in local_paths:
            candidate = batch + [str(path), destination]
            if batch and host_argv_length(base + candidate) > self.runner.budget.host_chars:
                pushed += self._push_once(batch, destination)
                batch = [str(path)]
            else:
                batch.append(str(path))
        if batch:
            pushed += self._push_once(batch, destination)
        return pushed

    def _push_once(self, local_paths: Sequence[str], destination: str) -> int:
        completed = self.runner.run(
            ["push", *local_paths, destination],
            timeout=timeout_for(expected_files=len(local_paths)),
        )
        if not completed.ok:
            raise TransportError(
                f"adb push failed ({completed.returncode}): "
                f"{completed.error_text() or completed.text().strip()}"
            )
        total = 0
        for value in local_paths:
            try:
                total += Path(value).stat().st_size
            except OSError:
                pass
        return total

    def pull(self, remote: str, local: str | Path) -> None:
        self.require_owned(remote)
        completed = self.runner.run(
            ["pull", remote, str(local)], timeout=timeout_for(expected_files=1)
        )
        if not completed.ok:
            raise TransportError(
                f"adb pull failed ({completed.returncode}): {completed.error_text()}"
            )


def _chunks(
    values: Sequence[str], max_count: int, max_bytes: int
) -> Iterable[list[str]]:
    chunk: list[str] = []
    size = 0
    for value in values:
        encoded = len(value.encode("utf-8", "surrogatepass")) + 1
        if chunk and (len(chunk) >= max_count or size + encoded > max_bytes):
            yield chunk
            chunk = []
            size = 0
        chunk.append(value)
        size += encoded
    if chunk:
        yield chunk


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
