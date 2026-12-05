"""Declared load order: fallback archives, content and groundcover.

Packaging does not parse ``openmw.cfg``; inventory owns that.  The integrator
passes an explicit synthetic-testable order document produced from the parsed
profile.  Packaging only verifies that the plan preserves it exactly:

```json
{
  "data_dirs": ["C:/synthetic/a", "C:/synthetic/b"],
  "fallback_archives": ["Morrowind.bsa"],
  "content": ["Morrowind.esm", "Example.esp"],
  "groundcover": ["Grass.esp"]
}
```

Names keep their authored spelling.  Content lookup is exact bytes in the
engine, so packaging resolves content by exact relative path and refuses
duplicates instead of picking one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .manifest import ManifestDataset, ManifestRecord, archive_container_by_name


@dataclass(frozen=True)
class OrderSpec:
    data_dirs: tuple[str, ...] = ()
    fallback_archives: tuple[str, ...] = ()
    content: tuple[str, ...] = ()
    groundcover: tuple[str, ...] = ()

    @classmethod
    def load(cls, path: str | Path) -> "OrderSpec":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("order document must be an object")
        return cls(
            data_dirs=tuple(str(item) for item in data.get("data_dirs", [])),
            fallback_archives=tuple(
                str(item) for item in data.get("fallback_archives", [])
            ),
            content=tuple(str(item) for item in data.get("content", [])),
            groundcover=tuple(str(item) for item in data.get("groundcover", [])),
        )

    def duplicate_names(self) -> list[str]:
        problems: list[str] = []
        for label, values in (
            ("fallback_archives", self.fallback_archives),
            ("content", self.content),
            ("groundcover", self.groundcover),
        ):
            seen: set[str] = set()
            for value in values:
                if value in seen:
                    problems.append(f"duplicate {label} entry {value!r}")
                seen.add(value)
        return problems


@dataclass
class OrderResolution:
    archive_order: list[dict[str, Any]] = field(default_factory=list)
    content_order: list[dict[str, Any]] = field(default_factory=list)
    groundcover_order: list[dict[str, Any]] = field(default_factory=list)
    directory_layers: list[int] = field(default_factory=list)
    archive_layers: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    required_asset_ids: set[str] = field(default_factory=set)
    required_plugin_names: list[str] = field(default_factory=list)


def _ascii_fold(value: str) -> str:
    return "".join(
        chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value
    )


def _normalized_name(record: ManifestRecord) -> str:
    return record.relative_path.replace("\\", "/")


def _effective_loose_plugins(dataset: ManifestDataset, name: str) -> list[ManifestRecord]:
    matches: list[ManifestRecord] = []
    for record in dataset.records:
        if record.is_member or record.is_container:
            continue
        if record.kind != "plugin":
            continue
        if _normalized_name(record) != name:
            continue
        if record.effective is True:
            matches.append(record)
    return matches


def resolve_order(dataset: ManifestDataset, spec: OrderSpec) -> OrderResolution:
    result = OrderResolution()
    for problem in spec.duplicate_names():
        result.errors.append(problem)

    # Archives: every declared archive must resolve to exactly one container,
    # and every container in the manifest must be declared.  Order is declared.
    declared_container_ids: set[str] = set()
    for declared in spec.fallback_archives:
        matches = archive_container_by_name(dataset, declared)
        if not matches:
            result.errors.append(f"declared fallback archive not found: {declared!r}")
            continue
        if len(matches) > 1:
            result.errors.append(
                f"declared fallback archive is ambiguous: {declared!r}"
            )
            continue
        container = matches[0]
        if container.decision != "keep":
            result.errors.append(
                f"archive container {container.relative_path!r} has decision "
                f"{container.decision!r}; whole archives must be kept"
            )
        declared_container_ids.add(container.asset_id)
        result.required_asset_ids.add(container.asset_id)
        result.archive_order.append(
            {
                "declared_name": declared,
                "name": container.relative_path,
                "asset_id": container.asset_id,
                "source_path": container.source_path,
                "bytes": container.bytes,
                "layer_index": container.layer_index,
            }
        )

    for container in dataset.canonical_containers():
        if container.asset_id not in declared_container_ids:
            result.errors.append(
                f"archive container is not in the declared fallback order: "
                f"{container.relative_path!r}"
            )

    # Content and groundcover: exact authored spelling, effective loose plugin.
    for label, names, destination in (
        ("content", spec.content, result.content_order),
        ("groundcover", spec.groundcover, result.groundcover_order),
    ):
        for position, name in enumerate(names):
            matches = _effective_loose_plugins(dataset, name)
            if not matches:
                result.errors.append(
                    f"{label} entry does not resolve to an effective loose plugin: {name!r}"
                )
                continue
            if len(matches) > 1:
                result.errors.append(
                    f"{label} entry resolves to multiple effective rows: {name!r}"
                )
                continue
            record = matches[0]
            if record.decision != "keep":
                result.errors.append(
                    f"{label} plugin {name!r} has decision {record.decision!r}; "
                    "plugin transforms and omissions are not allowed in v1"
                )
            result.required_asset_ids.add(record.asset_id)
            if name not in result.required_plugin_names:
                result.required_plugin_names.append(name)
            destination.append(
                {
                    "position": position,
                    "name": name,
                    "asset_id": record.asset_id,
                    "relative_path": record.relative_path,
                    "source_path": record.source_path,
                    "effective": record.effective,
                }
            )

    # Layer registration order: archives first, then directories, both ascending.
    archive_layers = {record.layer_index for record in dataset.canonical_containers()}
    directory_layers = {record.layer_index for record in dataset.loose_records()}
    result.archive_layers = sorted(archive_layers)
    result.directory_layers = sorted(directory_layers)
    if result.archive_layers and result.directory_layers:
        if max(result.archive_layers) >= min(result.directory_layers):
            result.errors.append(
                "layer order is invalid: archive layers must be registered before "
                "directory layers"
            )
    return result
