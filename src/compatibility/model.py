"""Data types shared by the compatibility audit."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Status(str, Enum):
    """Outcome of one capability check."""

    VERIFIED = "verified"
    NEEDS_DEVICE_TEST = "needs_device_test"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class Evidence:
    """A claim and where it was observed.

    Sources are public URLs, pinned source revisions or local read-only paths.
    Device-specific claims must name the read-only ADB probe that produced
    them; if no probe exists the capability is not verified.
    """

    claim: str
    source: str
    detail: str = ""


@dataclass
class Capability:
    """One row of the target capability matrix."""

    key: str
    status: Status
    summary: str
    evidence: list[Evidence] = field(default_factory=list)


@dataclass(frozen=True)
class Finding:
    """A compatibility finding with a severity of info, warning or blocker."""

    severity: str
    key: str
    message: str
    remediation: str = ""
