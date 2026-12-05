"""Omission authorization records (evidence input, never permission to omit).

A manifest row with ``effective=false`` is *not* an omission licence.  In the
current conditional policy packaging never applies an omission.  An external
record can document that a plugin-reference scan found no reference, that the
engine lookup/shadowing result is proven and that the target filesystem
behavior needed by that proof is proven, but the planner still retains the row
and reports the request as deferred until device proof exists.

An omission request for an effective winner is refused outright, as is any
request for a content or groundcover plugin.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class OmissionAuthorization:
    asset_id: str
    approved_by: str
    reason: str
    evidence_source: str
    plugin_references_absent: bool = False
    target_filesystem_proven: bool = False
    lookup_shadow_proven: bool = False

    @property
    def complete(self) -> bool:
        return (
            bool(self.approved_by.strip())
            and bool(self.reason.strip())
            and bool(self.evidence_source.strip())
            and self.plugin_references_absent
            and self.target_filesystem_proven
            and self.lookup_shadow_proven
        )

    def missing(self) -> list[str]:
        missing = []
        if not self.approved_by.strip():
            missing.append("approved_by")
        if not self.reason.strip():
            missing.append("reason")
        if not self.evidence_source.strip():
            missing.append("evidence_source")
        if not self.plugin_references_absent:
            missing.append("plugin_references_absent")
        if not self.target_filesystem_proven:
            missing.append("target_filesystem_proven")
        if not self.lookup_shadow_proven:
            missing.append("lookup_shadow_proven")
        return missing


@dataclass
class AuthorizationBook:
    authorizations: dict[str, OmissionAuthorization] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @classmethod
    def empty(cls) -> "AuthorizationBook":
        return cls()

    @classmethod
    def load(cls, path: str | Path) -> "AuthorizationBook":
        book = cls()
        data: Any = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            book.errors.append("authorization document must be an object")
            return book
        items = data.get("authorizations", [])
        if not isinstance(items, list):
            book.errors.append("authorizations must be a list")
            return book
        for position, item in enumerate(items):
            if not isinstance(item, dict):
                book.errors.append(f"authorization {position} is not an object")
                continue
            asset_id = str(item.get("asset_id", ""))
            if not asset_id:
                book.errors.append(f"authorization {position} has no asset_id")
                continue
            if asset_id in book.authorizations:
                book.errors.append(f"duplicate authorization for {asset_id}")
                continue
            evidence = item.get("evidence", {})
            if not isinstance(evidence, dict):
                evidence = {}
            book.authorizations[asset_id] = OmissionAuthorization(
                asset_id=asset_id,
                approved_by=str(item.get("approved_by", "")),
                reason=str(item.get("reason", "")),
                evidence_source=str(
                    item.get("evidence_source", evidence.get("source", ""))
                ),
                plugin_references_absent=bool(
                    evidence.get("plugin_references_absent", False)
                ),
                target_filesystem_proven=bool(
                    evidence.get("target_filesystem_proven", False)
                ),
                lookup_shadow_proven=bool(evidence.get("lookup_shadow_proven", False)),
            )
        return book

    def get(self, asset_id: str) -> OmissionAuthorization | None:
        return self.authorizations.get(asset_id)

    def to_json(self) -> dict:
        return {
            "authorizations": [
                {
                    "asset_id": item.asset_id,
                    "approved_by": item.approved_by,
                    "reason": item.reason,
                    "evidence_source": item.evidence_source,
                    "evidence": {
                        "plugin_references_absent": item.plugin_references_absent,
                        "target_filesystem_proven": item.target_filesystem_proven,
                        "lookup_shadow_proven": item.lookup_shadow_proven,
                    },
                }
                for item in self.authorizations.values()
            ]
        }
