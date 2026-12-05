"""Explicit target collision checks.

The target filesystem's case and Unicode folding are *unproven* until a
read-only device probe records them.  Packaging therefore computes three
separate views and keeps them separate:

* exact target key: separators normalized, spelling preserved;
* ASCII case key: only ``A``-``Z`` folded, mirroring OpenMW's proven lowercase
  table, used only as a risk signal;
* file/directory prefix conflicts inside the staging tree.

No generic Unicode casefold is used.  With an ``unknown`` target filesystem a
case-variant group is a blocker, not a warning, because packaging cannot prove
that both files remain reachable.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import PlanEntry
from .safepaths import validate_target_path

FS_SENSITIVE = "case_sensitive"
FS_INSENSITIVE = "case_insensitive"
FS_UNKNOWN = "unknown"


def ascii_case_key(path: str) -> str:
    return "".join(
        chr(ord(char) + 32) if "A" <= char <= "Z" else char for char in path
    )


@dataclass
class CollisionReport:
    checked_paths: int = 0
    exact_collisions: list[dict] = field(default_factory=list)
    case_groups: list[dict] = field(default_factory=list)
    prefix_conflicts: list[dict] = field(default_factory=list)
    non_ascii_paths: int = 0
    filesystem_mode: str = FS_UNKNOWN

    def to_json(self) -> dict:
        return {
            "checked_paths": self.checked_paths,
            "exact_collisions": self.exact_collisions,
            "case_groups": self.case_groups,
            "prefix_conflicts": self.prefix_conflicts,
            "non_ascii_paths": self.non_ascii_paths,
            "filesystem_mode": self.filesystem_mode,
        }


def check_target_collisions(
    entries: list[PlanEntry], *, filesystem_mode: str = FS_UNKNOWN
) -> CollisionReport:
    report = CollisionReport(filesystem_mode=filesystem_mode)
    by_exact: dict[str, list[PlanEntry]] = {}
    for entry in entries:
        try:
            key = validate_target_path(entry.target_path)
        except ValueError:
            # Safe-path validation reports the blocker; skip the collision view.
            continue
        by_exact.setdefault(key, []).append(entry)
        if any(ord(char) > 127 for char in key):
            report.non_ascii_paths += 1
    report.checked_paths = len(by_exact)

    for key, group in by_exact.items():
        if len(group) > 1:
            report.exact_collisions.append(
                {
                    "key": key,
                    "providers": [
                        {
                            "asset_ids": list(item.asset_ids),
                            "source_path": item.source_path,
                            "bytes": item.bytes,
                        }
                        for item in group
                    ],
                }
            )

    # ASCII case variants are only a risk when the target folds case.  Keep the
    # groups for every mode so the report is auditable.
    by_case: dict[str, list[str]] = {}
    for key in by_exact:
        by_case.setdefault(ascii_case_key(key), []).append(key)
    for folded, keys in by_case.items():
        distinct = sorted(keys)
        if len(distinct) > 1:
            report.case_groups.append({"folded": folded, "paths": distinct})

    # A file cannot also be a parent directory of another file.
    keys = set(by_exact)
    for key in keys:
        parts = key.split("/")
        for index in range(1, len(parts)):
            prefix = "/".join(parts[:index])
            if prefix in keys:
                report.prefix_conflicts.append({"file": prefix, "child": key})
                break
    return report


def collision_blockers(report: CollisionReport) -> list[dict]:
    """Return aggregated blocker payloads for a report.

    Full collision groups stay in ``CollisionReport.to_json``; blockers carry
    counts and a bounded sample so a real profile with tens of thousands of
    collisions still produces a readable report.
    """
    blockers: list[dict] = []
    if report.exact_collisions:
        blockers.append(
            {
                "code": "target_collision",
                "detail": (
                    f"{len(report.exact_collisions)} target paths have more than one "
                    "provider; packaging does not pick a winner"
                ),
                "samples": [
                    collision["key"] for collision in report.exact_collisions[:10]
                ],
            }
        )
    if report.prefix_conflicts:
        blockers.append(
            {
                "code": "target_prefix_conflict",
                "detail": (
                    f"{len(report.prefix_conflicts)} target paths are both files and "
                    "parent directories"
                ),
                "samples": [
                    f"{conflict['file']} / {conflict['child']}"
                    for conflict in report.prefix_conflicts[:10]
                ],
            }
        )
    if report.filesystem_mode == FS_INSENSITIVE:
        if report.case_groups:
            blockers.append(
                {
                    "code": "target_case_collision",
                    "detail": (
                        "target filesystem is proven case-insensitive and "
                        f"{len(report.case_groups)} path groups collide under ASCII "
                        "case folding"
                    ),
                    "samples": [
                        " | ".join(group["paths"])
                        for group in report.case_groups[:10]
                    ],
                }
            )
    elif report.filesystem_mode == FS_UNKNOWN:
        if report.case_groups:
            blockers.append(
                {
                    "code": "target_case_fold_unproven",
                    "detail": (
                        "target filesystem folding is unproven and "
                        f"{len(report.case_groups)} path groups may collide"
                    ),
                    "samples": [
                        " | ".join(group["paths"])
                        for group in report.case_groups[:10]
                    ],
                }
            )
    return blockers
