"""Optional transform projection loader.

A projection is a forecast, never an executed transform.  Packaging accepts
explicit ``projected_bytes`` records, or texture-planner rows whose selected
tier entry carries ``projected_bytes``.  Projection rows are keyed by
``asset_id`` so they can be matched to manifest rows without importing another
module's planner internals.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ProjectionLoad:
    path: Path
    tier: str = ""
    projected: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    rows_read: int = 0
    rows_with_value: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "tier": self.tier,
            "rows_read": self.rows_read,
            "rows_with_value": self.rows_with_value,
            "assets": len(self.projected),
            "errors": list(self.errors),
        }


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def load_projection(path: str | Path, tier: str = "1024") -> ProjectionLoad:
    source = Path(path)
    result = ProjectionLoad(path=source, tier=tier)
    if not source.is_file():
        result.errors.append(f"projection file does not exist: {source}")
        return result
    with source.open("r", encoding="utf-8") as stream:
        for line_number, raw in enumerate(stream, start=1):
            if not raw.strip():
                result.errors.append(f"line {line_number}: blank line")
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                result.errors.append(f"line {line_number}: invalid JSON: {exc}")
                continue
            if not isinstance(row, dict):
                result.errors.append(f"line {line_number}: row is not an object")
                continue
            result.rows_read += 1
            asset_id = row.get("asset_id")
            if not isinstance(asset_id, str) or not asset_id:
                result.errors.append(f"line {line_number}: missing asset_id")
                continue
            value = _non_negative_int(row.get("projected_bytes"))
            if value is None:
                tiers = row.get("tiers")
                if isinstance(tiers, dict):
                    tier_row = tiers.get(tier)
                    if isinstance(tier_row, dict):
                        value = _non_negative_int(tier_row.get("projected_bytes"))
            if value is None:
                continue
            actual = _non_negative_int(row.get("actual_bytes"))
            if actual is not None and value > actual:
                result.errors.append(
                    f"line {line_number}: projected_bytes {value} exceeds "
                    f"actual_bytes {actual} for {asset_id}"
                )
                continue
            previous = result.projected.get(asset_id)
            if previous is not None and previous != value:
                result.errors.append(
                    f"line {line_number}: conflicting projections for {asset_id}"
                )
                continue
            result.projected[asset_id] = value
            result.rows_with_value += 1
    return result
