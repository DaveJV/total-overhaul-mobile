"""Synthetic fixtures for packaging tests.  No real game data is used."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from total_overhaul_mobile.inventory.model import AssetRow, SourceLayer, stable_id


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_file(root: Path, relative: str, data: bytes) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def layer(index: int, path: str | None = None) -> SourceLayer:
    return SourceLayer.create(index, "directory", path or f"C:/synthetic/layer{index}")


def loose_row(
    *,
    relative_path: str,
    source_path: Path | str,
    size: int,
    layer_index: int = 1,
    kind: str = "other",
    effective: bool | None = True,
    shadowed_by: str | None = None,
    decision: str = "keep",
    sha256: str | None = None,
    output_path: str | None = None,
    output_bytes: int | None = None,
    output_sha256: str | None = None,
) -> AssetRow:
    source_layer = layer(layer_index)
    return AssetRow(
        asset_id=stable_id("asset", source_layer.layer_id, relative_path),
        source_layer_id=source_layer.layer_id,
        layer_index=layer_index,
        source_path=str(source_path),
        relative_path=relative_path,
        container_id=None,
        member_path=None,
        lookup_key=relative_path.replace("\\", "/").lower(),
        target_fold_key=relative_path.replace("\\", "/"),
        kind=kind,
        bytes=size,
        sha256=sha256,
        effective=effective,
        shadowed_by=shadowed_by,
        decision=decision,
        reason="synthetic",
        output_path=output_path,
        output_bytes=output_bytes,
        output_sha256=output_sha256,
    )


def container_row(
    *,
    relative_path: str,
    source_path: Path | str,
    size: int,
    layer_index: int = 0,
    decision: str = "keep",
) -> AssetRow:
    source_layer = SourceLayer.create(layer_index, "archive", str(source_path))
    return AssetRow(
        asset_id=stable_id("container", source_layer.layer_id, relative_path),
        source_layer_id=source_layer.layer_id,
        layer_index=layer_index,
        source_path=str(source_path),
        relative_path=relative_path,
        container_id=None,
        member_path=None,
        lookup_key="",
        target_fold_key=relative_path,
        kind="archive",
        bytes=size,
        sha256=None,
        effective=None,
        shadowed_by=None,
        decision=decision,
        reason="synthetic archive container",
    )


def member_row(
    container: AssetRow,
    *,
    member_path: str,
    size: int,
    kind: str = "mesh",
    effective: bool | None = True,
    shadowed_by: str | None = None,
    decision: str = "keep",
) -> AssetRow:
    source_layer = SourceLayer.create(container.layer_index, "archive", container.source_path)
    return AssetRow(
        asset_id=stable_id(
            "asset", source_layer.layer_id, f"{container.asset_id}:{member_path}"
        ),
        source_layer_id=source_layer.layer_id,
        layer_index=container.layer_index,
        source_path=container.source_path,
        relative_path=member_path,
        container_id=container.asset_id,
        member_path=member_path,
        lookup_key=member_path.replace("\\", "/").lower(),
        target_fold_key=member_path.replace("\\", "/"),
        kind=kind,
        bytes=size,
        sha256=None,
        effective=effective,
        shadowed_by=shadowed_by,
        decision=decision,
        reason="synthetic archive member",
    )


def write_manifest(path: Path, rows: list[AssetRow] | list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            payload = row.to_json() if isinstance(row, AssetRow) else row
            stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return path


def write_order(
    path: Path,
    *,
    data_dirs: list[str] | None = None,
    fallback_archives: list[str] | None = None,
    content: list[str] | None = None,
    groundcover: list[str] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "data_dirs": data_dirs or [],
                "fallback_archives": fallback_archives or [],
                "content": content or [],
                "groundcover": groundcover or [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def write_target_fs(
    path: Path,
    *,
    mode: str = "case_sensitive",
    serial: str = "TEST-SERIAL",
    evidence: str = "synthetic read-only probe",
    probed_at: str = "2026-12-05T00:00:00Z",
    unresolved: list[str] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "mode": mode,
                "serial": serial,
                "evidence": evidence,
                "probed_at": probed_at,
                "unresolved": unresolved or [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def write_compat(
    path: Path,
    *,
    names: list[str],
    gate: str = "G0.5",
    unknowns: list[str] | None = None,
    status: str = "verified",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "gate": gate,
                "source": "synthetic compatibility audit",
                "items": {name: status for name in names},
                "unknowns": unknowns or [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def write_authorizations(path: Path, items: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"authorizations": items}, indent=2), encoding="utf-8")
    return path


def complete_authorization(asset_id: str) -> dict[str, Any]:
    return {
        "asset_id": asset_id,
        "approved_by": "synthetic integrator",
        "reason": "synthetic proof",
        "evidence_source": "synthetic scan",
        "evidence": {
            "plugin_references_absent": True,
            "target_filesystem_proven": True,
            "lookup_shadow_proven": True,
        },
    }


TARGET_ROOT = "/storage/emulated/0/OpenMW"


def layer_mapping(
    source_path: Path | str,
    target_relative: str,
    *,
    root: str = TARGET_ROOT,
    kind: str | None = None,
    label: str = "",
    reason: str = "",
) -> dict[str, str]:
    if kind is None:
        kind = "game" if target_relative == "Data Files" else "mod"
    return {
        "source_path": str(source_path),
        "target_relative": target_relative,
        "target_path": f"{root.rstrip('/')}/{target_relative}",
        "kind": kind,
        "label": label,
        "reason": reason,
    }


def default_mappings(
    data_dirs: list[Path | str], *, root: str = TARGET_ROOT, prefix: str = "mod-"
) -> list[dict[str, str]]:
    mappings: list[dict[str, str]] = []
    for index, source in enumerate(data_dirs):
        if index == 0:
            relative, kind = "Data Files", "game"
        else:
            relative, kind = f"{prefix}{index - 1:04d}", "mod"
        mappings.append(
            layer_mapping(source, relative, root=root, kind=kind)
        )
    return mappings


def write_config_plan(
    path: Path,
    *,
    root: str = TARGET_ROOT,
    mappings: list[dict[str, str]] | None = None,
    excluded: list[dict[str, str]] | None = None,
    engine_vfs_dir: str = "",
    prefix: str = "mod-",
    base_game_source: str | None = None,
    base_game_target: str | None = None,
) -> Path:
    """Write a synthetic mobile-config ``config-plan.json`` for packaging tests."""
    mappings = list(mappings or [])
    excluded = list(excluded or [])
    game = next((item for item in mappings if item.get("kind") == "game"), None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": "mobile-config-plan-v1",
                "target": {
                    "root": root,
                    "layout_prefix": prefix,
                    "layout": {
                        "root": root,
                        "prefix": prefix,
                        "base_game_source": base_game_source
                        or (game["source_path"] if game else None),
                        "base_game_target": base_game_target
                        or (game["target_path"] if game else None),
                        "mappings": mappings,
                        "excluded": excluded,
                        "warnings": [],
                        "errors": [],
                    },
                },
                "source": {"engine_vfs_dir": engine_vfs_dir},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path
