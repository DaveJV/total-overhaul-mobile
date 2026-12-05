"""Manifest-backed transfer plan.

The transfer plan is derived only from the final manifest produced by local
assembly.  It never invents rows: exact path coverage and sizes are checked
against the payload before a device is touched.

``payload_digest`` is the sha256 of the final-manifest file bytes, as defined by
the alpha contract.  ``plan_digest`` is a stable digest of the transfer-relevant
fields, so a journal can be invalidated when the plan changes even if the file
formatting changes.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .safepaths import UnsafePath, resolve_under, validate_target_path

MANIFEST_SCHEMA_HINTS = ("target_relative", "bytes")
DEFAULT_CRITICAL_NAMES = frozenset({"openmw.cfg", "settings.cfg", "launcher.cfg"})
RESERVED_TARGET_NAMES = frozenset({".tom-install.json"})
RESERVED_TARGET_SUFFIXES = (".tom-part",)
MAX_MANIFEST_LINE_BYTES = 64 * 1024


class PlanRefused(RuntimeError):
    """The final manifest cannot be turned into a safe transfer plan."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class TransferEntry:
    target_relative: str
    local_path: Path
    bytes: int
    sha256: str | None = None
    critical: bool = False

    def to_plan_json(self) -> dict[str, Any]:
        return {
            "target_relative": self.target_relative,
            "bytes": self.bytes,
            "sha256": self.sha256,
        }

    def to_json(self) -> dict[str, Any]:
        return {
            "target_relative": self.target_relative,
            "local_path": str(self.local_path),
            "bytes": self.bytes,
            "sha256": self.sha256,
            "critical": self.critical,
        }


@dataclass(frozen=True)
class AuxiliaryFile:
    """A small file installed outside the payload tree, for example config."""

    local_path: Path
    remote_path: str
    sha256: str | None = None
    role: str = "config"

    def to_json(self) -> dict[str, Any]:
        return {
            "local_path": str(self.local_path),
            "remote_path": self.remote_path,
            "sha256": self.sha256,
            "role": self.role,
        }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_sha256(value: str) -> bool:
    if len(value) != 64:
        return False
    return all(char in "0123456789abcdefABCDEF" for char in value)


def canonical_rows(entries: Iterable[TransferEntry]) -> bytes:
    rows = sorted(
        (
            {
                "target_relative": entry.target_relative,
                "bytes": entry.bytes,
                "sha256": (entry.sha256 or "").lower() or None,
            }
            for entry in entries
        ),
        key=lambda row: row["target_relative"],
    )
    text = "\n".join(
        json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        for row in rows
    )
    return text.encode("utf-8")


def plan_digest(entries: Iterable[TransferEntry]) -> str:
    return _sha256_bytes(canonical_rows(entries))


@dataclass
class TransferPlan:
    entries: list[TransferEntry]
    payload_digest: str
    plan_digest: str
    manifest_path: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def total_files(self) -> int:
        return len(self.entries)

    @property
    def total_bytes(self) -> int:
        return sum(entry.bytes for entry in self.entries)

    def by_relative(self) -> dict[str, TransferEntry]:
        return {entry.target_relative: entry for entry in self.entries}

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "transfer-plan-1",
            "manifest_path": self.manifest_path,
            "payload_digest": self.payload_digest,
            "plan_digest": self.plan_digest,
            "files": self.total_files,
            "bytes": self.total_bytes,
            "warnings": list(self.warnings),
        }


def _critical_name(relative: str) -> bool:
    name = relative.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name in DEFAULT_CRITICAL_NAMES


def build_transfer_plan(
    entries: Sequence[TransferEntry],
    *,
    payload_digest: str | None = None,
    manifest_path: str = "",
) -> TransferPlan:
    normalized: list[TransferEntry] = []
    seen: set[str] = set()
    for entry in entries:
        try:
            relative = validate_target_path(entry.target_relative)
        except UnsafePath as exc:
            raise PlanRefused(
                "unsafe_target_path", f"{entry.target_relative!r}: {exc}"
            ) from exc
        key = relative
        if key in seen:
            raise PlanRefused(
                "duplicate_target_path", f"target path appears twice: {relative!r}"
            )
        seen.add(key)
        if key in RESERVED_TARGET_NAMES or key.endswith(RESERVED_TARGET_SUFFIXES):
            raise PlanRefused(
                "reserved_target_path",
                f"target path is reserved for transfer metadata: {relative!r}",
            )
        if entry.bytes < 0:
            raise PlanRefused("invalid_size", f"{relative}: negative size")
        if entry.sha256 is not None and not _is_sha256(entry.sha256):
            raise PlanRefused("invalid_hash", f"{relative}: malformed sha256")
        normalized.append(
            TransferEntry(
                target_relative=relative,
                local_path=entry.local_path,
                bytes=entry.bytes,
                sha256=(entry.sha256.lower() if entry.sha256 else None),
                critical=entry.critical or _critical_name(relative),
            )
        )
    normalized.sort(key=lambda entry: entry.target_relative)
    digest = plan_digest(normalized)
    return TransferPlan(
        entries=normalized,
        payload_digest=payload_digest or digest,
        plan_digest=digest,
        manifest_path=manifest_path,
    )


def _parse_manifest_row(row: dict[str, Any], line: int) -> tuple[str, int, str | None]:
    missing = [name for name in MANIFEST_SCHEMA_HINTS if name not in row]
    if missing:
        raise PlanRefused(
            "manifest_missing_field",
            f"line {line}: missing {', '.join(missing)}",
        )
    relative = row["target_relative"]
    size = row["bytes"]
    digest = row.get("sha256")
    if not isinstance(relative, str) or not relative:
        raise PlanRefused("manifest_bad_row", f"line {line}: target_relative is empty")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise PlanRefused("manifest_bad_row", f"line {line}: bytes is not a size")
    if digest is not None and (not isinstance(digest, str) or not _is_sha256(digest)):
        raise PlanRefused("manifest_bad_row", f"line {line}: malformed sha256")
    return relative, size, digest


def load_transfer_plan(
    manifest_path: str | Path,
    payload_root: str | Path,
    *,
    critical: Iterable[str] = (),
    verify_local_sizes: bool = True,
    verify_local_hashes: bool = False,
) -> TransferPlan:
    """Load a final manifest and bind every row to a payload file."""
    manifest = Path(manifest_path)
    root = Path(payload_root)
    if not manifest.is_file():
        raise PlanRefused("manifest_missing", f"final manifest not found: {manifest}")
    if not root.is_dir():
        raise PlanRefused("payload_missing", f"payload root not found: {root}")
    data = manifest.read_bytes()
    payload_digest = _sha256_bytes(data)
    critical_keys = {item.replace("\\", "/") for item in critical}

    entries: list[TransferEntry] = []
    seen: set[str] = set()
    for line_number, raw in enumerate(data.splitlines(), start=1):
        if not raw.strip():
            raise PlanRefused("manifest_blank_line", f"line {line_number}: blank line")
        if len(raw) > MAX_MANIFEST_LINE_BYTES:
            raise PlanRefused(
                "manifest_line_too_long", f"line {line_number}: over line limit"
            )
        try:
            row = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PlanRefused(
                "manifest_bad_json", f"line {line_number}: {exc}"
            ) from exc
        if not isinstance(row, dict):
            raise PlanRefused(
                "manifest_bad_row", f"line {line_number}: row is not an object"
            )
        relative, size, digest = _parse_manifest_row(row, line_number)
        try:
            safe = validate_target_path(relative)
        except UnsafePath as exc:
            raise PlanRefused("unsafe_target_path", f"line {line_number}: {exc}") from exc
        if safe in seen:
            raise PlanRefused(
                "duplicate_target_path", f"line {line_number}: {safe!r} repeats"
            )
        seen.add(safe)
        try:
            local = resolve_under(root, safe)
        except UnsafePath as exc:
            raise PlanRefused(
                "payload_escape", f"line {line_number}: {safe!r}: {exc}"
            ) from exc
        if not local.is_file():
            raise PlanRefused(
                "payload_file_missing", f"line {line_number}: {local} is not a file"
            )
        if verify_local_sizes:
            actual = local.stat().st_size
            if actual != size:
                raise PlanRefused(
                    "payload_size_mismatch",
                    f"line {line_number}: {safe!r} is {actual} bytes, manifest says {size}",
                )
        if verify_local_hashes:
            if digest is None:
                raise PlanRefused(
                    "payload_hash_missing",
                    f"line {line_number}: {safe!r} has no manifest sha256",
                )
            actual_hash = hashlib.sha256(local.read_bytes()).hexdigest()
            if actual_hash != digest.lower():
                raise PlanRefused(
                    "payload_hash_mismatch",
                    f"line {line_number}: {safe!r} sha256 differs from the manifest",
                )
        entries.append(
            TransferEntry(
                target_relative=safe,
                local_path=local,
                bytes=size,
                sha256=(digest.lower() if digest else None),
                critical=safe in critical_keys or _critical_name(safe),
            )
        )

    if not entries:
        raise PlanRefused("manifest_empty", "final manifest has no rows")
    return build_transfer_plan(
        entries, payload_digest=payload_digest, manifest_path=str(manifest)
    )


def load_auxiliary_files(
    specs: Iterable[dict[str, Any] | AuxiliaryFile],
    *,
    config_root: str,
) -> list[AuxiliaryFile]:
    """Bind config/launcher files to absolute remote paths under ``config_root``.

    ``config_root`` is an explicit user-chosen directory (the Android app's user
    config directory).  Nothing outside it is written by the auxiliary step.
    """
    root = config_root.rstrip("/")
    if not root.startswith("/") or root == "" or ".." in root.split("/"):
        raise PlanRefused("config_root_unsafe", f"config root is unsafe: {config_root!r}")
    root_bytes = root.encode("utf-8")
    if len(root_bytes) > 4096:
        raise PlanRefused("config_root_unsafe", "config root exceeds 4096 bytes")
    result: list[AuxiliaryFile] = []
    seen: set[str] = set()
    for position, spec in enumerate(specs):
        item = spec if isinstance(spec, AuxiliaryFile) else AuxiliaryFile(
            local_path=Path(str(spec.get("local_path", ""))),
            remote_path=str(spec.get("remote_path", "")),
            sha256=spec.get("sha256"),
            role=str(spec.get("role", "config")),
        )
        remote = item.remote_path.rstrip("/")
        if not remote.startswith(root + "/"):
            raise PlanRefused(
                "config_path_outside_root",
                f"config file {position} is not under {root!r}",
            )
        relative = remote[len(root) + 1 :]
        try:
            safe = validate_target_path(relative)
        except UnsafePath as exc:
            raise PlanRefused(
                "config_path_unsafe", f"config file {position}: {exc}"
            ) from exc
        if len(f"{root}/{safe}".encode("utf-8")) > 4096:
            raise PlanRefused(
                "config_path_unsafe", f"config file {position} exceeds 4096 bytes"
            )
        if safe in seen:
            raise PlanRefused(
                "duplicate_target_path", f"config file {position} repeats {safe!r}"
            )
        seen.add(safe)
        local = Path(item.local_path)
        if not local.is_file():
            raise PlanRefused(
                "config_file_missing", f"config file {position} not found: {local}"
            )
        digest = item.sha256
        if digest is not None and not _is_sha256(digest):
            raise PlanRefused(
                "invalid_hash", f"config file {position} has a malformed sha256"
            )
        result.append(
            AuxiliaryFile(
                local_path=local,
                remote_path=f"{root}/{safe}",
                sha256=(digest.lower() if digest else None),
                role=item.role,
            )
        )
    return result
