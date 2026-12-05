"""Target layer layout, loaded from the mobile-config ``config-plan.json``.

The shared layout contract is owned by mobile-config: one ordered layer
directory per source data directory, the base game directory as ``Data Files``
and every additional directory as a ``mod-NNNN`` immediate sibling.  Packaging
does not invent a layout and does not flatten directories into one tree.  It
consumes ``target.layout.mappings`` and refuses unknown or ambiguous mappings.

Desktop engine resources are excluded by the same classification mobile-config
uses (``mobile_config.paths.classify_source_dir``), plus an explicit
``resources/vfs`` / ``resources/vfs-mw`` check.  The PC engine's 0.52 builtin
scripts must never be transferred; the Android app provides its own.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from total_overhaul_mobile.mobile_config.paths import (
    TargetPathError,
    classify_source_dir,
    install_root_from_vfs,
    is_within,
    validate_relative_path,
    validate_target_root,
)

LAYOUT_SCHEMA = "mobile-config-plan-v1"
KINDS = ("game", "mod")
GAME_TARGET = "Data Files"
BUILTIN_SCRIPT_NAME = "builtin.omwscripts"


class LayoutError(ValueError):
    """Raised when a source file cannot be placed unambiguously."""


@dataclass(frozen=True)
class LayerMapping:
    """One source data directory and its ordered target layer directory."""

    source_path: str
    target_relative: str
    target_path: str
    kind: str
    label: str = ""
    reason: str = ""
    order: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "target_relative": self.target_relative,
            "target_path": self.target_path,
            "kind": self.kind,
            "label": self.label,
            "reason": self.reason,
            "order": self.order,
        }


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _ascii_fold(value: str) -> str:
    return "".join(
        chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value
    )


def _join(root: str, relative: str) -> str:
    return f"{root.rstrip('/')}/{relative}"


def _looks_absolute(path: str) -> bool:
    return bool(path) and (os.path.isabs(path) or path.startswith("/"))


def is_under_engine_resources(path: str) -> bool:
    """True for any path inside ``resources/vfs`` or ``resources/vfs-mw``."""
    parts = path.replace("\\", "/").lower().split("/")
    for index in range(len(parts) - 1):
        if parts[index] == "resources" and parts[index + 1] in {"vfs", "vfs-mw"}:
            return True
    return False


def is_engine_resource_source(source: str, install_root: str | None) -> bool:
    """Classify one file or directory as PC-engine owned.

    Uses the common mobile-config classifier so packaging and config generation
    cannot disagree, and additionally matches the explicit engine resource
    directories even when the installation root cannot be derived.
    """
    if install_root:
        kind, _reason = classify_source_dir(source, install_root=install_root)
        if kind == "engine":
            return True
    return is_under_engine_resources(source)


def is_pc_builtin_script(relative_path: str) -> bool:
    """True for the PC engine's builtin script content file.

    The 0.52 desktop engine injects its own ``builtin.omwscripts``.  Copying it
    into the 0.51 Android profile would substitute desktop scripts for the
    target build, so it is never transferred.
    """
    name = relative_path.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    return name == BUILTIN_SCRIPT_NAME


@dataclass
class TargetLayout:
    root: str = ""
    prefix: str = "mod-"
    mappings: list[LayerMapping] = field(default_factory=list)
    excluded: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    base_game_source: str | None = None
    base_game_target: str | None = None
    engine_vfs_dir: str = ""
    engine_install_root: str | None = None

    # -- construction -----------------------------------------------------
    @classmethod
    def empty(cls) -> "TargetLayout":
        return cls()

    @classmethod
    def load(cls, path: str | Path) -> "TargetLayout":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_json(cls, data: Any) -> "TargetLayout":
        layout = cls()
        if not isinstance(data, dict):
            layout.errors.append("config plan must be a JSON object")
            return layout
        schema = data.get("schema")
        if schema != LAYOUT_SCHEMA:
            layout.errors.append(
                f"config plan schema is {schema!r}; expected {LAYOUT_SCHEMA!r}"
            )

        target = data.get("target")
        if not isinstance(target, dict):
            layout.errors.append("config plan has no target object")
            return layout
        root = target.get("root")
        if not isinstance(root, str) or not root:
            layout.errors.append("target.root is missing")
            return layout
        layout.root = root
        try:
            root_check = validate_target_root(root)
        except TargetPathError as exc:
            layout.errors.append(f"target.root is unsafe: {exc}")
            return layout
        layout.warnings.extend(root_check.warnings)

        declared_prefix = target.get("layout_prefix")
        if isinstance(declared_prefix, str) and declared_prefix:
            layout.prefix = declared_prefix

        layout_doc = target.get("layout")
        if not isinstance(layout_doc, dict):
            layout.errors.append("target.layout is missing")
            return layout
        if isinstance(layout_doc.get("root"), str) and layout_doc["root"] != root:
            layout.errors.append("target.layout.root disagrees with target.root")
        if (
            isinstance(layout_doc.get("prefix"), str)
            and layout_doc["prefix"]
            and layout_doc["prefix"] != layout.prefix
        ):
            layout.errors.append("target.layout.prefix disagrees with target.layout_prefix")
        declared_base_target = layout_doc.get("base_game_target")
        if isinstance(declared_base_target, str):
            layout.base_game_target = declared_base_target
        declared_base_source = layout_doc.get("base_game_source")
        if isinstance(declared_base_source, str):
            layout.base_game_source = declared_base_source

        source = data.get("source")
        if isinstance(source, dict):
            engine_vfs = source.get("engine_vfs_dir")
            if isinstance(engine_vfs, str):
                layout.engine_vfs_dir = engine_vfs
                layout.engine_install_root = install_root_from_vfs(engine_vfs)

        layout._parse_excluded(layout_doc.get("excluded"))
        layout._parse_mappings(layout_doc.get("mappings"))
        layout._validate()
        return layout

    def _parse_excluded(self, raw: Any) -> None:
        if raw is None:
            return
        if not isinstance(raw, list):
            self.errors.append("target.layout.excluded must be a list")
            return
        for position, item in enumerate(raw):
            if not isinstance(item, dict):
                self.errors.append(f"excluded entry {position} is not an object")
                continue
            source = item.get("source_path")
            if not isinstance(source, str) or not source.strip():
                self.errors.append(f"excluded entry {position} has no source_path")
                continue
            reason = item.get("reason", "")
            self.excluded.append(
                {"source_path": source, "reason": str(reason)}
            )
            if is_under_engine_resources(source) or (
                os.path.basename(os.path.normpath(source)).lower() in {"vfs", "vfs-mw"}
                and os.path.basename(os.path.dirname(os.path.normpath(source))).lower()
                == "resources"
            ):
                if (
                    os.path.basename(os.path.normpath(source)).lower() == "vfs"
                    and self.engine_install_root is None
                ):
                    self.engine_install_root = install_root_from_vfs(source)

    def _parse_mappings(self, raw: Any) -> None:
        if not isinstance(raw, list) or not raw:
            self.errors.append("target.layout.mappings is missing or empty")
            return
        seen_sources: dict[str, str] = {}
        seen_targets: dict[str, str] = {}
        seen_folded: dict[str, str] = {}
        for position, item in enumerate(raw):
            if not isinstance(item, dict):
                self.errors.append(f"mapping {position} is not an object")
                continue
            required = ("source_path", "target_relative", "target_path", "kind")
            missing = [name for name in required if not item.get(name)]
            if missing:
                self.errors.append(
                    f"mapping {position} is missing {', '.join(missing)}"
                )
                continue
            source = str(item["source_path"])
            target_relative = str(item["target_relative"])
            target_path = str(item["target_path"])
            kind = str(item["kind"])
            label = str(item.get("label", "") or "")
            reason = str(item.get("reason", "") or "")

            if not _looks_absolute(source):
                self.errors.append(f"mapping {position} source_path is not absolute")
                continue
            if kind not in KINDS:
                self.errors.append(
                    f"mapping {position} kind {kind!r} is not one of {KINDS}"
                )
                continue
            if "/" in target_relative or "\\" in target_relative:
                self.errors.append(
                    f"mapping {position} target_relative must be one directory"
                )
                continue
            try:
                check = validate_relative_path(target_relative)
            except TargetPathError as exc:
                self.errors.append(f"mapping {position} target_relative unsafe: {exc}")
                continue
            self.warnings.extend(check.warnings)

            if kind == "game" and target_relative != GAME_TARGET:
                self.errors.append(
                    f"mapping {position} kind 'game' must target {GAME_TARGET!r}"
                )
            if kind == "mod":
                pattern = re.compile(rf"^{re.escape(self.prefix)}\d{{4}}$")
                if not pattern.match(target_relative):
                    self.errors.append(
                        f"mapping {position} mod target {target_relative!r} does not "
                        f"match {self.prefix}NNNN"
                    )
            expected_target = _join(self.root, target_relative)
            if target_path != expected_target:
                self.errors.append(
                    f"mapping {position} target_path {target_path!r} does not equal "
                    f"{expected_target!r}"
                )

            key = _norm(source)
            if key in seen_sources:
                self.errors.append(
                    f"source directory is mapped twice: {source!r} and "
                    f"{seen_sources[key]!r}"
                )
                continue
            seen_sources[key] = source
            if target_relative in seen_targets:
                self.errors.append(
                    f"target layer is mapped twice: {target_relative!r}"
                )
                continue
            seen_targets[target_relative] = source
            folded = _ascii_fold(target_relative)
            if folded in seen_folded and seen_folded[folded] != target_relative:
                self.errors.append(
                    "target layer names differ only by ASCII case: "
                    f"{seen_folded[folded]!r} and {target_relative!r}"
                )
            seen_folded.setdefault(folded, target_relative)

            self.mappings.append(
                LayerMapping(
                    source_path=source,
                    target_relative=target_relative,
                    target_path=target_path,
                    kind=kind,
                    label=label,
                    reason=reason,
                    order=position,
                )
            )

    def _validate(self) -> None:
        if not self.mappings:
            return
        games = [mapping for mapping in self.mappings if mapping.kind == "game"]
        if len(games) != 1:
            self.errors.append(
                f"layout must map exactly one base game directory to {GAME_TARGET!r}; "
                f"found {len(games)}"
            )
        elif games[0].target_relative != GAME_TARGET:
            self.errors.append(f"base game layer is not {GAME_TARGET!r}")
        else:
            if self.base_game_source and _norm(self.base_game_source) != _norm(
                games[0].source_path
            ):
                self.errors.append(
                    "target.layout.base_game_source disagrees with the game mapping"
                )
            if self.base_game_target and self.base_game_target != games[0].target_path:
                self.errors.append(
                    "target.layout.base_game_target disagrees with the game mapping"
                )
            self.base_game_source = games[0].source_path
            self.base_game_target = games[0].target_path

        # Nested source data directories are legitimate: the engine registers
        # each directory as a separate VFS layer, so an options/addon directory
        # may live inside a parent mod directory.  Layer ownership comes from
        # the manifest layer index and its derived source root, never from a
        # longest-prefix guess across nested directories.  Only an exact
        # duplicate source directory is ambiguous and rejected.
        nested = 0
        for index, first in enumerate(self.mappings):
            for second in self.mappings[index + 1 :]:
                if is_within(first.source_path, second.source_path) or is_within(
                    second.source_path, first.source_path
                ):
                    nested += 1
        if nested:
            self.warnings.append(
                f"{nested} mapped source data director"
                f"{'y is' if nested == 1 else 'ies are'} nested inside another; "
                "layer ownership is resolved from the manifest layer index, not "
                "from path length"
            )

        # No mapping may point into the PC engine install or its resources.
        for mapping in self.mappings:
            if is_engine_resource_source(
                mapping.source_path, self.engine_install_root
            ):
                self.errors.append(
                    f"mapped source directory is PC engine resources and must be "
                    f"excluded, not copied: {mapping.source_path!r}"
                )

        if self.engine_vfs_dir:
            declared = {_norm(item["source_path"]) for item in self.excluded}
            if _norm(self.engine_vfs_dir) not in declared:
                self.warnings.append(
                    "engine resources/vfs is not a configured source data directory; "
                    "it is excluded by engine classification rather than an explicit "
                    "layout entry"
                )
        for item in self.excluded:
            source = item["source_path"]
            if not is_engine_resource_source(source, self.engine_install_root):
                self.warnings.append(
                    "excluded source is not classified as engine resources: "
                    f"{source!r}"
                )

    # -- queries ----------------------------------------------------------
    def mapping_for_source(self, source_path: str) -> LayerMapping:
        """Return the single layer whose source directory contains ``source_path``.

        This is a fallback for callers without a manifest layer index (for
        example an archive container).  When nested directories exist it picks
        the longest matching source prefix.
        """
        matches = [
            mapping
            for mapping in self.mappings
            if is_within(source_path, mapping.source_path)
        ]
        if not matches:
            raise LayoutError(
                f"source path is not under any mapped data directory: {source_path!r}"
            )
        matches.sort(key=lambda mapping: len(_norm(mapping.source_path)), reverse=True)
        if len(matches) > 1 and len(_norm(matches[0].source_path)) == len(
            _norm(matches[1].source_path)
        ):
            raise LayoutError(
                f"source path belongs to more than one mapped data directory: "
                f"{source_path!r}"
            )
        return matches[0]

    def mapping_for_source_root(self, source_root: str) -> LayerMapping:
        """Return the layer whose configured source directory is ``source_root``.

        The manifest layer root is derived from a row's source path minus its
        relative path, so it identifies the exact registered data directory even
        when that directory is nested inside another one.
        """
        key = _norm(source_root)
        for mapping in self.mappings:
            if _norm(mapping.source_path) == key:
                return mapping
        raise LayoutError(
            f"source data directory is not mapped: {source_root!r}"
        )

    def target_relative_for(self, source_path: str, engine_relative: str) -> str:
        mapping = self.mapping_for_source(source_path)
        return f"{mapping.target_relative}/{engine_relative.replace(chr(92), '/')}"

    def as_layer_order(self) -> list[dict[str, Any]]:
        return [
            {
                "layer_index": mapping.order,
                "kind": mapping.kind,
                "source_path": mapping.source_path,
                "target_relative": mapping.target_relative,
                "target_path": mapping.target_path,
            }
            for mapping in self.mappings
        ]

    def to_json(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "prefix": self.prefix,
            "base_game_source": self.base_game_source,
            "base_game_target": self.base_game_target,
            "engine_vfs_dir": self.engine_vfs_dir,
            "engine_install_root": self.engine_install_root,
            "mappings": [mapping.to_json() for mapping in self.mappings],
            "excluded": list(self.excluded),
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }
