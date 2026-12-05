"""Budget and free-space gates.

Planning target: 40-50 GiB.  Hard cap: measured free space minus the explicit
reserve (default 10 GiB).  The free-space measurement must be supplied with a
timestamp; an estimate is not accepted.  The mobile-config/deploy stage is
responsible for refreshing it immediately before any transfer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

GIB = 1024**3
DEFAULT_TARGET_MIN = 40 * GIB
DEFAULT_TARGET_MAX = 50 * GIB
DEFAULT_RESERVE = 10 * GIB


@dataclass(frozen=True)
class BudgetPolicy:
    target_min_bytes: int = DEFAULT_TARGET_MIN
    target_max_bytes: int = DEFAULT_TARGET_MAX
    reserve_bytes: int = DEFAULT_RESERVE
    measured_free_bytes: int | None = None
    measured_at: str = ""

    @property
    def hard_cap_bytes(self) -> int | None:
        if self.measured_free_bytes is None:
            return None
        return self.measured_free_bytes - self.reserve_bytes

    def to_json(self) -> dict[str, Any]:
        return {
            "target_min_bytes": self.target_min_bytes,
            "target_max_bytes": self.target_max_bytes,
            "reserve_bytes": self.reserve_bytes,
            "measured_free_bytes": self.measured_free_bytes,
            "measured_at": self.measured_at,
            "hard_cap_bytes": self.hard_cap_bytes,
        }


@dataclass
class BudgetReport:
    required_bytes: int
    policy: BudgetPolicy
    within_target: bool | None = None
    within_hard_cap: bool | None = None
    headroom_bytes: int | None = None
    blockers: list[dict] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        data = {
            "required_bytes": self.required_bytes,
            "within_target": self.within_target,
            "within_hard_cap": self.within_hard_cap,
            "headroom_bytes": self.headroom_bytes,
        }
        data.update(self.policy.to_json())
        return data


def evaluate_budget(required_bytes: int, policy: BudgetPolicy) -> BudgetReport:
    report = BudgetReport(required_bytes=required_bytes, policy=policy)
    report.within_target = required_bytes <= policy.target_max_bytes
    if required_bytes == 0:
        report.blockers.append(
            {
                "code": "empty_plan",
                "detail": "packaging plan contains no files",
                "samples": [],
            }
        )
    if required_bytes > policy.target_max_bytes:
        report.blockers.append(
            {
                "code": "budget_exceeds_target",
                "detail": (
                    f"plan requires {required_bytes} bytes, above the 50 GiB-class "
                    f"target maximum of {policy.target_max_bytes} bytes"
                ),
                "samples": [],
            }
        )
    if policy.measured_free_bytes is None:
        report.within_hard_cap = None
        report.blockers.append(
            {
                "code": "free_space_unmeasured",
                "detail": (
                    "device free space was not measured; the hard cap is measured "
                    "free space minus the reserve"
                ),
                "samples": [],
            }
        )
        return report
    hard_cap = policy.hard_cap_bytes
    if hard_cap is None:
        report.within_hard_cap = None
        return report
    report.headroom_bytes = hard_cap - required_bytes
    report.within_hard_cap = required_bytes <= hard_cap
    if hard_cap < 0:
        report.blockers.append(
            {
                "code": "reserve_exceeds_free_space",
                "detail": (
                    f"reserve {policy.reserve_bytes} exceeds measured free space "
                    f"{policy.measured_free_bytes}"
                ),
                "samples": [],
            }
        )
    elif not report.within_hard_cap:
        report.blockers.append(
            {
                "code": "insufficient_free_space",
                "detail": (
                    f"plan requires {required_bytes} bytes; hard cap is {hard_cap} "
                    f"bytes (measured free minus reserve)"
                ),
                "samples": [],
            }
        )
    if not policy.measured_at:
        report.blockers.append(
            {
                "code": "free_space_timestamp_missing",
                "detail": "free-space measurement has no timestamp",
                "samples": [],
            }
        )
    return report


def staging_space_blockers(
    required_bytes: int, *, free_bytes: int, reserve_bytes: int = 0
) -> list[dict]:
    """Gate local staging or a resumable transfer on measured free space."""
    if free_bytes - reserve_bytes < required_bytes:
        return [
            {
                "code": "staging_space_insufficient",
                "detail": (
                    f"need {required_bytes} bytes plus {reserve_bytes} reserve; "
                    f"only {free_bytes} bytes are free"
                ),
                "samples": [],
            }
        ]
    return []
