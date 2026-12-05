"""Target filesystem proof and compatibility clearance gates.

Both are explicit external artifacts; packaging never assumes either.  A
missing or partial artifact is a blocker.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .collisions import FS_INSENSITIVE, FS_SENSITIVE, FS_UNKNOWN


@dataclass(frozen=True)
class TargetFilesystem:
    mode: str = FS_UNKNOWN
    evidence: str = ""
    probed_at: str = ""
    serial: str = ""
    unresolved: tuple[str, ...] = ()

    @classmethod
    def unknown(cls) -> "TargetFilesystem":
        return cls()

    @classmethod
    def load(cls, path: str | Path) -> "TargetFilesystem":
        data: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
        mode = str(data.get("mode", FS_UNKNOWN))
        if mode not in (FS_SENSITIVE, FS_INSENSITIVE, FS_UNKNOWN):
            raise ValueError(f"invalid target filesystem mode {mode!r}")
        return cls(
            mode=mode,
            evidence=str(data.get("evidence", "")),
            probed_at=str(data.get("probed_at", "")),
            serial=str(data.get("serial", "")),
            unresolved=tuple(str(item) for item in data.get("unresolved", [])),
        )

    def to_json(self) -> dict:
        return {
            "mode": self.mode,
            "evidence": self.evidence,
            "probed_at": self.probed_at,
            "serial": self.serial,
            "unresolved": list(self.unresolved),
        }


def target_filesystem_blockers(
    target: TargetFilesystem, *, expected_serial: str
) -> list[dict]:
    blockers: list[dict] = []
    if target.mode == FS_UNKNOWN:
        blockers.append(
            {
                "code": "target_filesystem_unproven",
                "detail": (
                    "target filesystem case/Unicode folding is unproven; a read-only "
                    "device probe is required before staging decisions are final"
                ),
                "samples": [],
            }
        )
        return blockers
    if not target.evidence or not target.probed_at:
        blockers.append(
            {
                "code": "target_filesystem_evidence_missing",
                "detail": (
                    "target filesystem mode is declared without probe evidence or a "
                    "probe timestamp"
                ),
                "samples": [],
            }
        )
    if target.serial and target.serial != expected_serial:
        blockers.append(
            {
                "code": "target_filesystem_wrong_device",
                "detail": (
                    f"filesystem proof is for {target.serial!r}, plan targets "
                    f"{expected_serial!r}"
                ),
                "samples": [target.serial, expected_serial],
            }
        )
    for item in target.unresolved:
        blockers.append(
            {
                "code": "target_filesystem_unresolved",
                "detail": f"filesystem proof has an unresolved item: {item}",
                "samples": [item],
            }
        )
    return blockers


@dataclass(frozen=True)
class CompatibilityClearance:
    gate: str
    source: str
    items: dict[str, str] = field(default_factory=dict)
    unknowns: tuple[str, ...] = ()

    @classmethod
    def load(cls, path: str | Path) -> "CompatibilityClearance":
        data: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
        items = data.get("items", {})
        if not isinstance(items, dict):
            raise ValueError("compatibility items must be an object")
        return cls(
            gate=str(data.get("gate", "")),
            source=str(data.get("source", "")),
            items={str(key): str(value) for key, value in items.items()},
            unknowns=tuple(str(item) for item in data.get("unknowns", [])),
        )

    def to_json(self) -> dict:
        return {
            "gate": self.gate,
            "source": self.source,
            "items": self.items,
            "unknowns": list(self.unknowns),
        }


def compatibility_blockers(
    clearance: CompatibilityClearance | None,
    *,
    required_plugin_names: list[str],
) -> list[dict]:
    if clearance is None:
        return [
            {
                "code": "compatibility_unverified",
                "detail": (
                    "no compatibility clearance artifact was supplied; unknown "
                    "compatibility blocks packaging"
                ),
                "samples": required_plugin_names[:5],
            }
        ]
    blockers: list[dict] = []
    for item in clearance.unknowns:
        blockers.append(
            {
                "code": "compatibility_unresolved",
                "detail": f"compatibility clearance lists an unresolved item: {item}",
                "samples": [item],
            }
        )
    for name in required_plugin_names:
        status = clearance.items.get(name)
        if status is None:
            blockers.append(
                {
                    "code": "compatibility_missing",
                    "detail": f"required plugin has no compatibility verdict: {name!r}",
                    "samples": [name],
                }
            )
        elif status != "verified":
            blockers.append(
                {
                    "code": "compatibility_not_verified",
                    "detail": (
                        f"required plugin {name!r} has compatibility status "
                        f"{status!r}, not 'verified'"
                    ),
                    "samples": [name],
                }
            )
    return blockers
