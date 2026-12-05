"""Exact per-layer size accounting for a staging plan.

The account separates three quantities:

* baseline: bytes of every source row that would be copied, including duplicate
  physical aliases that the layer order requires to be copied again;
* staged: bytes actually planned after validated transforms;
* projected: bytes after optional, caller-supplied transform projections (never
  an executed transform).

Archive containers are counted once per physical file.  Duplicate container
rows that describe the same physical BSA are coalesced before the account and
are not charged twice.  A physical source copied to more than one target layer
is charged once per copy, and the extra copies are reported as aliases.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Iterable

from .model import PlanEntry


@dataclass
class LayerAccount:
    target_relative: str
    kind: str = ""
    source_path: str = ""
    files: int = 0
    container_files: int = 0
    baseline_bytes: int = 0
    staged_bytes: int = 0
    projected_bytes: int = 0
    alias_extra_bytes: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "target_relative": self.target_relative,
            "kind": self.kind,
            "source_path": self.source_path,
            "files": self.files,
            "container_files": self.container_files,
            "baseline_bytes": self.baseline_bytes,
            "staged_bytes": self.staged_bytes,
            "projected_bytes": self.projected_bytes,
            "alias_extra_bytes": self.alias_extra_bytes,
        }


@dataclass
class SizeAccount:
    layers: list[LayerAccount] = field(default_factory=list)
    baseline_bytes: int = 0
    staged_bytes: int = 0
    projected_bytes: int = 0
    physical_unique_bytes: int = 0
    alias_extra_bytes: int = 0
    container_bytes: int = 0
    container_files: int = 0
    files: int = 0
    transformed_files: int = 0
    projected_files: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "baseline_bytes": self.baseline_bytes,
            "staged_bytes": self.staged_bytes,
            "projected_bytes": self.projected_bytes,
            "physical_unique_bytes": self.physical_unique_bytes,
            "alias_extra_bytes": self.alias_extra_bytes,
            "container_bytes": self.container_bytes,
            "container_files": self.container_files,
            "files": self.files,
            "transformed_files": self.transformed_files,
            "projected_files": self.projected_files,
            "layers": [layer.to_json() for layer in self.layers],
        }


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def account_sizes(
    entries: Iterable[PlanEntry],
    *,
    projection: dict[str, int] | None = None,
    layer_order: list[dict[str, Any]] | None = None,
) -> SizeAccount:
    projection = projection or {}
    order = {
        item["target_relative"]: position
        for position, item in enumerate(layer_order or [])
    }
    metadata = {
        item["target_relative"]: item for item in (layer_order or [])
    }
    accounts: dict[str, LayerAccount] = {}
    account = SizeAccount()
    seen_physical: set[str] = set()
    for entry in entries:
        key = _norm(entry.origin_source_path)
        alias = key in seen_physical
        seen_physical.add(key)
        layer = accounts.get(entry.layer_dir)
        if layer is None:
            layer = LayerAccount(target_relative=entry.layer_dir)
            layer.kind = metadata.get(entry.layer_dir, {}).get("kind", "")
            layer.source_path = metadata.get(entry.layer_dir, {}).get("source_path", "")
            accounts[entry.layer_dir] = layer
        layer.files += 1
        layer.baseline_bytes += entry.origin_bytes
        layer.staged_bytes += entry.bytes
        account.files += 1
        account.baseline_bytes += entry.origin_bytes
        account.staged_bytes += entry.bytes
        if entry.role == "container":
            layer.container_files += 1
            account.container_files += 1
            account.container_bytes += entry.origin_bytes
        if entry.decision == "transform":
            account.transformed_files += 1
        projected = entry.bytes
        for asset_id in entry.asset_ids:
            value = projection.get(asset_id)
            if value is not None:
                projected = min(projected, value)
                account.projected_files += 1
                break
        layer.projected_bytes += projected
        account.projected_bytes += projected
        if alias:
            layer.alias_extra_bytes += entry.origin_bytes
            account.alias_extra_bytes += entry.origin_bytes
    account.physical_unique_bytes = account.baseline_bytes - account.alias_extra_bytes
    account.layers = sorted(
        accounts.values(),
        key=lambda item: (
            order.get(item.target_relative, len(order)),
            item.target_relative,
        ),
    )
    return account
