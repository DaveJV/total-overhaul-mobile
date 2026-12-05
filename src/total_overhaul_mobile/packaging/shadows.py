"""Dry-run projection for shadowed VFS assets.

Omitting a shadowed file is only conditionally approvable.  This module does
not omit anything and does not authorise omission.  It computes which
``effective=False`` loose, non-plugin, non-archive rows would meet the structural
conditions for a later omission proof, records every unmet condition, and lets
the planner raise blockers.  The exact winning row is always retained.

The policy is deliberately narrower than "the engine says it is shadowed":

* only non-plugin, non-BSA, VFS-only loose assets are candidates;
* the winner must be an effective, retained loose row with an equal lookup key;
* no within-layer duplicate may make the winner unstable;
* required content and groundcover are never candidates;
* scripts, including launcher scripts, need explicit approval and are withheld;
* a physical alias (same file indexed twice) is not treated as a shadow;
* target filesystem folding and cross-engine lookup equivalence need explicit
  external proof, so no candidate is eligible until that proof exists;
* plugin-reference absence is *not* assumed for normal VFS overrides.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from .manifest import ManifestDataset, ManifestRecord

FS_SENSITIVE = "case_sensitive"
FS_INSENSITIVE = "case_insensitive"
FS_UNKNOWN = "unknown"


def _ascii_fold(value: str) -> str:
    return "".join(
        chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in value
    )


def _norm_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value))


def _row_string(record: ManifestRecord, name: str) -> str:
    value = record.row.get(name)
    return str(value) if value else ""


@dataclass
class ShadowCandidate:
    asset_id: str
    relative_path: str
    layer_index: int
    source_path: str
    bytes: int
    winner_asset_id: str = ""
    winner_relative_path: str = ""
    winner_layer_index: int = -1
    disqualifiers: list[str] = field(default_factory=list)
    required_proofs: list[str] = field(default_factory=list)

    @property
    def conditional(self) -> bool:
        """Structurally eligible, but still not authorised for omission."""
        return not self.disqualifiers

    @property
    def eligible(self) -> bool:
        return self.conditional and not self.required_proofs

    def to_json(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "relative_path": self.relative_path,
            "layer_index": self.layer_index,
            "source_path": self.source_path,
            "bytes": self.bytes,
            "winner_asset_id": self.winner_asset_id,
            "winner_relative_path": self.winner_relative_path,
            "winner_layer_index": self.winner_layer_index,
            "disqualifiers": list(self.disqualifiers),
            "required_proofs": list(self.required_proofs),
            "conditional": self.conditional,
            "eligible": self.eligible,
            "omission_applied": False,
        }


@dataclass
class ShadowProjection:
    candidates: list[ShadowCandidate] = field(default_factory=list)
    withheld: list[ShadowCandidate] = field(default_factory=list)
    target_filesystem_mode: str = FS_UNKNOWN
    notes: list[str] = field(default_factory=list)

    @property
    def conditional_count(self) -> int:
        return sum(1 for item in self.candidates if item.conditional)

    @property
    def eligible_count(self) -> int:
        return sum(1 for item in self.candidates if item.eligible)

    def to_json(self) -> dict[str, Any]:
        return {
            "policy": "conditional_only_no_omission_applied",
            "target_filesystem_mode": self.target_filesystem_mode,
            "conditional_count": self.conditional_count,
            "eligible_count": self.eligible_count,
            "candidates": [item.to_json() for item in self.candidates],
            "withheld": [item.to_json() for item in self.withheld],
            "notes": list(self.notes),
        }


def project_shadow_omissions(
    dataset: ManifestDataset,
    *,
    required_asset_ids: set[str],
    retained_asset_ids: set[str],
    target_filesystem_mode: str = FS_UNKNOWN,
) -> ShadowProjection:
    """Classify shadowed rows without changing any decision."""
    projection = ShadowProjection(target_filesystem_mode=target_filesystem_mode)

    loose = list(dataset.loose_records())
    by_layer_key: dict[tuple[int, str], int] = {}
    physical: dict[str, list[ManifestRecord]] = {}
    for record in loose:
        key = (record.layer_index, _ascii_fold(_row_string(record, "target_fold_key") or record.relative_path.replace("\\", "/")))
        by_layer_key[key] = by_layer_key.get(key, 0) + 1
        physical.setdefault(_norm_path(record.source_path), []).append(record)

    for record in loose:
        if record.effective is not False:
            continue
        winner_id = _row_string(record, "shadowed_by")
        winner = dataset.by_asset_id.get(winner_id) if winner_id else None

        candidate = ShadowCandidate(
            asset_id=record.asset_id,
            relative_path=record.relative_path,
            layer_index=record.layer_index,
            source_path=record.source_path,
            bytes=record.bytes,
            winner_asset_id=winner_id,
            winner_relative_path=winner.relative_path if winner else "",
            winner_layer_index=winner.layer_index if winner else -1,
        )

        kind = record.kind
        if record.is_member:
            candidate.disqualifiers.append("archive_member")
        if record.is_container or kind == "archive":
            candidate.disqualifiers.append("archive_asset")
        if kind == "plugin":
            candidate.disqualifiers.append("plugin_asset")
        if kind == "script" or record.relative_path.replace("\\", "/").rsplit("/", 1)[-1].lower() == "launcher-settings.omwscripts":
            candidate.disqualifiers.append("script_asset_requires_approval")
        if record.asset_id in required_asset_ids:
            candidate.disqualifiers.append("required_content_or_groundcover")

        if winner is None:
            candidate.disqualifiers.append("winner_missing")
        else:
            if winner.effective is not True:
                candidate.disqualifiers.append("winner_not_effective")
            if winner.is_member or winner.is_container:
                candidate.disqualifiers.append("winner_is_archive")
            if winner.decision != "keep":
                candidate.disqualifiers.append(f"winner_decision_{winner.decision}")
            if winner.asset_id not in retained_asset_ids:
                candidate.disqualifiers.append("winner_not_retained")
            loser_lookup = _row_string(record, "lookup_key")
            winner_lookup = _row_string(winner, "lookup_key")
            if not loser_lookup or loser_lookup != winner_lookup:
                candidate.disqualifiers.append("lookup_key_mismatch")
            if _norm_path(winner.source_path) == _norm_path(record.source_path):
                candidate.disqualifiers.append("physical_alias_same_file")
            if target_filesystem_mode == FS_INSENSITIVE:
                loser_fold = _row_string(record, "target_fold_key")
                winner_fold = _row_string(winner, "target_fold_key")
                if _ascii_fold(loser_fold) != _ascii_fold(winner_fold):
                    candidate.disqualifiers.append("target_fold_mismatch")
            elif target_filesystem_mode == FS_SENSITIVE:
                if _row_string(record, "target_fold_key") != _row_string(
                    winner, "target_fold_key"
                ):
                    candidate.disqualifiers.append("target_fold_mismatch")

        key = (record.layer_index, _ascii_fold(_row_string(record, "target_fold_key") or record.relative_path.replace("\\", "/")))
        if by_layer_key.get(key, 0) > 1:
            candidate.disqualifiers.append("within_layer_duplicate")
        if len(physical.get(_norm_path(record.source_path), [])) > 1:
            candidate.disqualifiers.append("physical_alias_shared")

        if target_filesystem_mode == FS_UNKNOWN:
            candidate.required_proofs.append("target_filesystem_folding_proven")
        candidate.required_proofs.append("engine_lookup_equivalence_proven")
        candidate.required_proofs.append("explicit_path_access_ruled_out")

        if candidate.conditional:
            projection.candidates.append(candidate)
        else:
            projection.withheld.append(candidate)

    projection.notes.extend(
        [
            "No omission is applied; every shadowed row is retained and staged.",
            "Plugin-reference absence is not assumed for normal VFS overrides.",
            "Device proof of target folding and both-engine lookup equivalence is "
            "still required before any omission.",
        ]
    )
    return projection
