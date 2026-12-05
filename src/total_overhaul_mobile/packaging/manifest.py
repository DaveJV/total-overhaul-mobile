"""Load and structurally validate a manifest v1.1 JSON Lines file.

Schema ownership stays with the inventory workstream.  Packaging calls
``inventory.model.validate_row`` for the field contract and adds only the
cross-row checks it needs: stable IDs, container references and container /
member provenance.

Unknown rows are never guessed at.  A malformed line or a member that points at
a container absent from the manifest makes the dataset invalid, and the planner
refuses it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from total_overhaul_mobile.inventory.model import validate_row


@dataclass(frozen=True)
class ManifestRecord:
    row: dict[str, Any]
    line: int

    @property
    def asset_id(self) -> str:
        return self.row["asset_id"]

    @property
    def relative_path(self) -> str:
        return self.row["relative_path"]

    @property
    def source_path(self) -> str:
        return self.row["source_path"]

    @property
    def container_id(self) -> str | None:
        return self.row["container_id"]

    @property
    def member_path(self) -> str | None:
        return self.row["member_path"]

    @property
    def kind(self) -> str:
        return self.row["kind"]

    @property
    def bytes(self) -> int:
        return int(self.row["bytes"])

    @property
    def sha256(self) -> str | None:
        return self.row["sha256"]

    @property
    def effective(self) -> bool | None:
        return self.row["effective"]

    @property
    def decision(self) -> str:
        return self.row["decision"]

    @property
    def layer_index(self) -> int:
        return int(self.row["layer_index"])

    @property
    def output_path(self) -> str | None:
        return self.row["output_path"]

    @property
    def output_bytes(self) -> int | None:
        return self.row["output_bytes"]

    @property
    def output_sha256(self) -> str | None:
        return self.row["output_sha256"]

    @property
    def is_member(self) -> bool:
        return self.member_path is not None

    @property
    def is_container(self) -> bool:
        return self.kind == "archive" and self.member_path is None

    @property
    def note(self) -> str:
        return self.row.get("reason", "")


def _ascii_fold(value: str) -> str:
    return "".join(
        chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value
    )


@dataclass
class ManifestDataset:
    path: Path
    records: list[ManifestRecord] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    containers: dict[str, ManifestRecord] = field(default_factory=dict)
    by_asset_id: dict[str, ManifestRecord] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return not self.errors

    def loose_records(self) -> Iterator[ManifestRecord]:
        for record in self.records:
            if not record.is_member and not record.is_container:
                yield record

    def member_records(self) -> Iterator[ManifestRecord]:
        for record in self.records:
            if record.is_member:
                yield record

    def canonical_containers(self) -> list[ManifestRecord]:
        """One row per physical archive file.

        A data directory that contains a BSA also emits that file as an
        ``archive``-kind row.  Those rows are the same physical file as the
        registered fallback container and must not be treated as a second
        archive or as a loose asset.  The earliest registered row wins.
        """
        ordered = sorted(
            self.containers.values(), key=lambda item: (item.layer_index, item.line)
        )
        seen: dict[tuple[str, str, int], ManifestRecord] = {}
        canonical: list[ManifestRecord] = []
        for record in ordered:
            key = (
                _ascii_fold(record.relative_path.replace("\\", "/")),
                os.path.normcase(os.path.normpath(record.source_path)),
                record.bytes,
            )
            if key in seen:
                continue
            seen[key] = record
            canonical.append(record)
        return canonical

    def container_aliases(self) -> dict[str, tuple[str, ...]]:
        """Map canonical container asset_id to any duplicate row asset_ids."""
        canonical = {record.asset_id for record in self.canonical_containers()}
        groups: dict[tuple[str, str, int], list[str]] = {}
        for record in sorted(
            self.containers.values(), key=lambda item: (item.layer_index, item.line)
        ):
            key = (
                _ascii_fold(record.relative_path.replace("\\", "/")),
                os.path.normcase(os.path.normpath(record.source_path)),
                record.bytes,
            )
            groups.setdefault(key, []).append(record.asset_id)
        result: dict[str, tuple[str, ...]] = {}
        for ids in groups.values():
            primary = next((asset_id for asset_id in ids if asset_id in canonical), ids[0])
            aliases = tuple(asset_id for asset_id in ids if asset_id != primary)
            if aliases:
                result[primary] = aliases
        return result

    def layer_roots(self) -> tuple[dict[int, str], list[str]]:
        """Derive one source data directory per manifest layer index.

        A loose row's ``source_path`` is ``<data_dir>/<relative_path>``.  Nested
        configured data directories are legitimate, so the layer root cannot be
        inferred from a longest path prefix; stripping the authored relative path
        recovers the exact registered directory that produced the row.

        If a synthetic or legacy manifest assigns one layer index to several
        source directories, that layer is removed from the result and reported;
        callers then fall back to their per-row mapping.  Real inventory output
        uses one registered directory per layer.
        """
        roots: dict[int, str] = {}
        conflicts: dict[int, set[str]] = {}
        for record in self.records:
            if record.is_member:
                continue
            relative = record.relative_path.replace("\\", "/")
            source = record.source_path.replace("\\", "/")
            suffix = "/" + relative
            if source.lower().endswith(suffix.lower()):
                root = source[: -len(suffix)]
            else:
                # Synthetic or older manifests may not preserve the suffix
                # relation.  Do not guess a nested parent: use the immediate
                # source directory and let the mapping lookup reject it if it is
                # not a configured data directory.
                root = source.rsplit("/", 1)[0] if "/" in source else source
            existing = roots.get(record.layer_index)
            if existing is None:
                roots[record.layer_index] = root
            elif os.path.normcase(os.path.normpath(existing)) != os.path.normcase(
                os.path.normpath(root)
            ):
                conflicts.setdefault(record.layer_index, set()).update(
                    {existing, root}
                )
        issues: list[str] = []
        for layer_index, values in sorted(conflicts.items()):
            roots.pop(layer_index, None)
            rendered = ", ".join(repr(value) for value in sorted(values)[:4])
            issues.append(
                f"layer {layer_index} spans more than one source directory "
                f"({rendered}); using per-row mapping for that layer"
            )
        return roots, issues


def load_manifest(path: str | Path) -> ManifestDataset:
    source = Path(path)
    dataset = ManifestDataset(path=source)
    if not source.is_file():
        dataset.errors.append(f"manifest does not exist: {source}")
        return dataset

    with source.open("r", encoding="utf-8") as stream:
        for line_number, raw in enumerate(stream, start=1):
            if not raw.strip():
                dataset.errors.append(f"line {line_number}: blank line")
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                dataset.errors.append(f"line {line_number}: invalid JSON: {exc}")
                continue
            if not isinstance(row, dict):
                dataset.errors.append(f"line {line_number}: row is not an object")
                continue
            problems = validate_row(row)
            if problems:
                dataset.errors.append(f"line {line_number}: {'; '.join(problems)}")
                continue
            record = ManifestRecord(row=row, line=line_number)
            if record.asset_id in dataset.by_asset_id:
                dataset.errors.append(
                    f"line {line_number}: duplicate asset_id {record.asset_id}"
                )
                continue
            dataset.records.append(record)
            dataset.by_asset_id[record.asset_id] = record
            if record.is_container:
                if record.asset_id in dataset.containers:
                    dataset.errors.append(
                        f"line {line_number}: duplicate container {record.relative_path!r}"
                    )
                dataset.containers[record.asset_id] = record

    if not dataset.records:
        dataset.errors.append("manifest has no valid rows")

    _check_container_links(dataset)
    return dataset


def _check_container_links(dataset: ManifestDataset) -> None:
    """Every archive member must point at a container row in this manifest."""
    for record in dataset.member_records():
        container = dataset.containers.get(record.container_id or "")
        if container is None:
            dataset.errors.append(
                f"line {record.line}: member {record.relative_path!r} references "
                f"unknown container {record.container_id!r}"
            )
            continue
        if record.source_path != container.source_path:
            dataset.errors.append(
                f"line {record.line}: member source path does not match its container"
            )
        if record.kind == "archive":
            dataset.errors.append(
                f"line {record.line}: archive member cannot itself be an archive"
            )


def archive_container_by_name(
    dataset: ManifestDataset, declared: str
) -> list[ManifestRecord]:
    """Find containers whose file name matches ``declared`` (ASCII-insensitive).

    Fallback archives are resolved case-insensitively by the engine, so the
    declared config spelling need not match the on-disk spelling.
    """

    def fold(value: str) -> str:
        return "".join(
            chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value
        )

    target = fold(declared.replace("\\", "/"))
    matches = []
    for container in dataset.canonical_containers():
        name = container.relative_path.replace("\\", "/")
        if fold(name) == target:
            matches.append(container)
    return matches
