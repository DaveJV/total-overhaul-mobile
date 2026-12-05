"""Manifest v1.1 row model and stable identifiers.

Contract: ``docs/contract.md``.  Rows are JSON Lines, UTF-8, one row per loose
file or archive member.  Archive containers get their own row so physical bytes
are never double counted with member logical bytes.

Winning rows (``effective is True``) describe what the engine would return for
their ``lookup_key``.  Losing rows keep ``effective=False`` and point at the
winner through ``shadowed_by``.  Unknowns stay ``effective=None`` and
``decision="unresolved"``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

SCHEMA_VERSION = "1.1"
DECISIONS = ("keep", "transform", "omit", "unresolved")

_ID_DOMAIN = b"openmw-inventory-asset-v1\x1f"


def stable_id(*parts: str) -> str:
    """Hash length-prefixed fields so no delimiter in a name can collide."""
    digest = hashlib.sha256()
    digest.update(_ID_DOMAIN)
    for part in parts:
        encoded = part.encode("utf-8", "surrogatepass")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(b"\x1f")
        digest.update(encoded)
    return digest.hexdigest()


@dataclass(frozen=True)
class SourceLayer:
    index: int
    kind: str  # "archive" or "directory"
    path: str
    layer_id: str

    @classmethod
    def create(cls, index: int, kind: str, path: str) -> "SourceLayer":
        return cls(index=index, kind=kind, path=path, layer_id=stable_id("layer", kind, path))


@dataclass
class AssetRow:
    asset_id: str
    source_layer_id: str
    layer_index: int
    source_path: str
    relative_path: str
    container_id: str | None
    member_path: str | None
    lookup_key: str
    target_fold_key: str
    kind: str
    bytes: int
    sha256: str | None = None
    effective: bool | None = None
    shadowed_by: str | None = None
    decision: str = "keep"
    reason: str = ""
    output_path: str | None = None
    output_bytes: int | None = None
    output_sha256: str | None = None

    def to_json(self) -> dict[str, Any]:
        row = {
            "schema_version": SCHEMA_VERSION,
            "asset_id": self.asset_id,
            "source_layer_id": self.source_layer_id,
            "layer_index": self.layer_index,
            "source_path": self.source_path,
            "relative_path": self.relative_path,
            "container_id": self.container_id,
            "member_path": self.member_path,
            "lookup_key": self.lookup_key,
            "target_fold_key": self.target_fold_key,
            "kind": self.kind,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "effective": self.effective,
            "shadowed_by": self.shadowed_by,
            "decision": self.decision,
            "reason": self.reason,
            "output_path": self.output_path,
            "output_bytes": self.output_bytes,
            "output_sha256": self.output_sha256,
        }
        return row


REQUIRED_FIELDS = tuple(
    [
        "schema_version",
        "asset_id",
        "source_layer_id",
        "layer_index",
        "source_path",
        "relative_path",
        "container_id",
        "member_path",
        "lookup_key",
        "target_fold_key",
        "kind",
        "bytes",
        "sha256",
        "effective",
        "shadowed_by",
        "decision",
        "reason",
        "output_path",
        "output_bytes",
        "output_sha256",
    ]
)


def validate_row(row: dict[str, Any]) -> list[str]:
    """Return a list of contract violations (empty when valid)."""
    errors: list[str] = []
    if set(row) != set(REQUIRED_FIELDS):
        missing = set(REQUIRED_FIELDS) - set(row)
        extra = set(row) - set(REQUIRED_FIELDS)
        if missing:
            errors.append(f"missing fields: {sorted(missing)}")
        if extra:
            errors.append(f"extra fields: {sorted(extra)}")
        return errors
    if row["schema_version"] != SCHEMA_VERSION:
        errors.append("schema_version must be 1.1")
    if row["decision"] not in DECISIONS:
        errors.append(f"invalid decision {row['decision']!r}")
    if not isinstance(row["bytes"], int) or row["bytes"] < 0:
        errors.append("bytes must be a non-negative integer")
    if row["effective"] not in (True, False, None):
        errors.append("effective must be true, false or null")
    if row["effective"] is False and not row["shadowed_by"]:
        errors.append("ineffective row must reference shadowed_by")
    if row["effective"] is True and row["shadowed_by"]:
        errors.append("effective row must not reference shadowed_by")
    if row["container_id"] is not None and row["member_path"] is None:
        errors.append("archive member row must set member_path")
    if row["container_id"] is None and row["member_path"] is not None:
        errors.append("container_id required when member_path is set")
    if row["decision"] == "unresolved" and row["effective"] is True:
        errors.append("unresolved row must not claim effectiveness")
    return errors


def write_jsonl(path, rows: Iterable[AssetRow]) -> int:
    count = 0
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row.to_json(), ensure_ascii=False) + "\n")
            count += 1
    return count
