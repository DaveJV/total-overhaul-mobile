"""Shared packaging data types.

The staging plan is deliberately a report, not an action.  Building one never
creates, copies or modifies a file.  ``deployment_enabled`` is always false and
``deployable`` only describes whether every *planning* blocker is absent; it is
not permission to deploy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PLAN_SCHEMA = "packaging-plan-1"
COPY_MODES = ("source-copy", "transform-copy", "container-copy")
ROLES = ("loose", "container")


@dataclass(frozen=True)
class Blocker:
    """A condition that forbids staging or deployment until resolved."""

    code: str
    detail: str
    samples: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "detail": self.detail, "samples": list(self.samples)}


@dataclass(frozen=True)
class PlanEntry:
    """One file that the plan would place in the target data tree.

    ``asset_ids`` has more than one element only when several manifest rows
    index the exact same physical source at the same target path; they collapse
    to one copy.  Nothing else is merged.

    ``relative_path`` is the manifest path that the engine looks up.  It is
    never changed for a transform; ``output_path`` is the transformed file on
    the build machine, not the target name.
    """

    asset_ids: tuple[str, ...]
    role: str
    relative_path: str
    output_path: str
    source_path: str
    origin_source_path: str
    kind: str
    bytes: int
    sha256: str | None
    decision: str
    effective: bool | None
    layer_index: int
    copy_mode: str
    note: str = ""

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"invalid role {self.role!r}")
        if self.copy_mode not in COPY_MODES:
            raise ValueError(f"invalid copy mode {self.copy_mode!r}")

    @property
    def asset_id(self) -> str:
        return self.asset_ids[0]

    @property
    def target_path(self) -> str:
        return self.relative_path

    def to_json(self) -> dict[str, Any]:
        return {
            "asset_ids": list(self.asset_ids),
            "role": self.role,
            "relative_path": self.relative_path,
            "output_path": self.output_path,
            "source_path": self.source_path,
            "origin_source_path": self.origin_source_path,
            "kind": self.kind,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "decision": self.decision,
            "effective": self.effective,
            "layer_index": self.layer_index,
            "copy_mode": self.copy_mode,
            "note": self.note,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "PlanEntry":
        return cls(
            asset_ids=tuple(data["asset_ids"]),
            role=data["role"],
            relative_path=data["relative_path"],
            output_path=data["output_path"],
            source_path=data["source_path"],
            origin_source_path=data["origin_source_path"],
            kind=data["kind"],
            bytes=int(data["bytes"]),
            sha256=data.get("sha256"),
            decision=data["decision"],
            effective=data.get("effective"),
            layer_index=int(data["layer_index"]),
            copy_mode=data["copy_mode"],
            note=data.get("note", ""),
        )


@dataclass
class StagingPlan:
    """Dry-run result.  ``status`` is ``blocked`` while any blocker remains."""

    generated_at: str
    device_serial: str
    entries: list[PlanEntry] = field(default_factory=list)
    content_order: list[dict[str, Any]] = field(default_factory=list)
    groundcover_order: list[dict[str, Any]] = field(default_factory=list)
    archive_order: list[dict[str, Any]] = field(default_factory=list)
    layer_order: list[dict[str, Any]] = field(default_factory=list)
    omissions: list[dict[str, Any]] = field(default_factory=list)
    required_bytes: int = 0
    budget: dict[str, Any] = field(default_factory=dict)
    hash_coverage: dict[str, Any] = field(default_factory=dict)
    collisions: dict[str, Any] = field(default_factory=dict)
    target_filesystem: dict[str, Any] = field(default_factory=dict)
    compatibility: dict[str, Any] = field(default_factory=dict)
    blockers: list[Blocker] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    deployment_enabled: bool = False
    gate_status: str = "not_certified"

    def add_blocker(self, code: str, detail: str, samples: object = ()) -> None:
        rendered = tuple(str(item) for item in samples) if samples else ()
        self.blockers.append(Blocker(code, detail, rendered))

    @property
    def deployable(self) -> bool:
        return not self.blockers

    @property
    def status(self) -> str:
        return "blocked" if self.blockers else "planning_clear"

    @property
    def counts(self) -> dict[str, int]:
        return {
            "entries": len(self.entries),
            "loose_entries": sum(1 for e in self.entries if e.role == "loose"),
            "container_entries": sum(1 for e in self.entries if e.role == "container"),
            "omitted": len(self.omissions),
            "blockers": len(self.blockers),
            "warnings": len(self.warnings),
        }

    def to_json(self, *, include_entries: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "plan_schema": PLAN_SCHEMA,
            "generated_at": self.generated_at,
            "device_serial": self.device_serial,
            "status": self.status,
            "gate_status": self.gate_status,
            "deployment_enabled": False,
            "deployable": self.deployable,
            "required_bytes": self.required_bytes,
            "counts": self.counts,
            "budget": self.budget,
            "hash_coverage": self.hash_coverage,
            "collisions": self.collisions,
            "target_filesystem": self.target_filesystem,
            "compatibility": self.compatibility,
            "content_order": self.content_order,
            "groundcover_order": self.groundcover_order,
            "archive_order": self.archive_order,
            "layer_order": self.layer_order,
            "omissions": self.omissions,
            "blockers": [blocker.to_json() for blocker in self.blockers],
            "warnings": self.warnings,
            "limitations": self.limitations,
        }
        if include_entries:
            data["entries"] = [entry.to_json() for entry in self.entries]
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "StagingPlan":
        if data.get("plan_schema") != PLAN_SCHEMA:
            raise ValueError("not a packaging plan")
        return cls(
            generated_at=data["generated_at"],
            device_serial=data["device_serial"],
            entries=[PlanEntry.from_json(item) for item in data.get("entries", [])],
            content_order=list(data.get("content_order", [])),
            groundcover_order=list(data.get("groundcover_order", [])),
            archive_order=list(data.get("archive_order", [])),
            layer_order=list(data.get("layer_order", [])),
            omissions=list(data.get("omissions", [])),
            required_bytes=int(data.get("required_bytes", 0)),
            budget=dict(data.get("budget", {})),
            hash_coverage=dict(data.get("hash_coverage", {})),
            collisions=dict(data.get("collisions", {})),
            target_filesystem=dict(data.get("target_filesystem", {})),
            compatibility=dict(data.get("compatibility", {})),
            blockers=[
                Blocker(item["code"], item["detail"], tuple(item.get("samples", ())))
                for item in data.get("blockers", [])
            ],
            warnings=list(data.get("warnings", [])),
            limitations=list(data.get("limitations", [])),
        )
