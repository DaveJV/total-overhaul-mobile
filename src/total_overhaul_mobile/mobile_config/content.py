"""Preserve and verify the ordered content, groundcover and archive lists.

Order is part of the profile: changing it changes plugin precedence.  This
module copies the lists verbatim, resolves them with the inventory module's
engine-faithful rules, and proves that every entry resolves from a directory
that will exist on the target.  Nothing is sorted, deduplicated or renamed.
"""

from __future__ import annotations

import collections
import os
from dataclasses import dataclass, field

from total_overhaul_mobile.inventory.analyze import CONTENT_EXTENSIONS, resolve_content
from total_overhaul_mobile.inventory.config import ConfigModel
from total_overhaul_mobile.inventory.kinds import ascii_only_lower, split_extension
from total_overhaul_mobile.inventory.scan import resolve_archive

from .paths import is_within


@dataclass
class ContentPlan:
    content: list[str]
    groundcover: list[str]
    fallback_archives: list[str]
    content_found: list[dict] = field(default_factory=list)
    content_missing: list[str] = field(default_factory=list)
    groundcover_found: list[dict] = field(default_factory=list)
    groundcover_missing: list[str] = field(default_factory=list)
    fallback_resolved: list[dict] = field(default_factory=list)
    fallback_missing: list[str] = field(default_factory=list)
    duplicates: dict[str, list[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self, *, include_lists: bool = True) -> dict:
        result = {
            "content_count": len(self.content),
            "groundcover_count": len(self.groundcover),
            "fallback_archive_count": len(self.fallback_archives),
            "content_found": len(self.content_found),
            "content_missing": list(self.content_missing),
            "groundcover_found": len(self.groundcover_found),
            "groundcover_missing": list(self.groundcover_missing),
            "fallback_resolved": list(self.fallback_resolved),
            "fallback_missing": list(self.fallback_missing),
            "duplicates": {key: list(value) for key, value in self.duplicates.items()},
            "order_preserved": True,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }
        if include_lists:
            result["content"] = list(self.content)
            result["groundcover"] = list(self.groundcover)
            result["fallback_archives"] = list(self.fallback_archives)
        return result


def _check_duplicates(name: str, values: list[str]) -> dict[str, list[str]]:
    counts = collections.Counter(values)
    duplicates = {value: [name] for value, count in counts.items() if count > 1}
    return duplicates


def _resolved_in_included(path: str, included: list[str]) -> bool:
    return any(is_within(path, root) for root in included)


def _find_case_variants(names: list[str]) -> list[list[str]]:
    groups: dict[str, list[str]] = collections.defaultdict(list)
    for name in names:
        groups[ascii_only_lower(name)].append(name)
    return [
        sorted(set(values))
        for values in groups.values()
        if len(set(values)) > 1
    ]


def _case_variant_top_level(dirs: list[str]) -> dict[str, list[str]]:
    """Find top-level names in one directory that differ only by ASCII case.

    ``MultiDirCollection`` stores one key per ASCII-lowercased name, so a
    case variant in the same directory is hidden.  The inventory's resolution
    check keeps the last spelling and can silently hide the one named in
    ``content=``; report both spellings instead of guessing.
    """
    found: dict[str, list[str]] = {}
    for directory in dirs:
        try:
            with os.scandir(directory) as iterator:
                names = [
                    entry.name
                    for entry in iterator
                    if entry.is_file(follow_symlinks=True)
                    and split_extension(entry.name) in CONTENT_EXTENSIONS
                ]
        except OSError:
            continue
        for values in _find_case_variants(names):
            found[f"{directory}:{values[0]}"] = values
    return found


def build_content_plan(
    profile,
    *,
    effective_dirs: list[str],
    included_dirs: list[str],
    cross_check_summary: bool = True,
) -> ContentPlan:
    """Build and verify the ordered lists for the target profile."""
    plan = ContentPlan(
        content=list(profile.content),
        groundcover=list(profile.groundcover),
        fallback_archives=list(profile.fallback_archives),
    )

    for name, values, code in (
        ("content", plan.content, "content"),
        ("groundcover", plan.groundcover, "groundcover"),
        ("fallback", plan.fallback_archives, "fallback"),
    ):
        duplicates = _check_duplicates(name, values)
        if duplicates:
            plan.duplicates.update(duplicates)
            if code == "content":
                plan.errors.append(
                    "content list repeats entries; the engine aborts on a "
                    f"duplicate: {sorted(duplicates)[:10]}"
                )
            else:
                plan.warnings.append(
                    f"{name} list repeats entries; preserved verbatim: "
                    f"{sorted(duplicates)[:10]}"
                )

    model = ConfigModel(content=list(plan.content), groundcover=list(plan.groundcover))
    resolution = resolve_content(model, effective_dirs, [])
    plan.content_found = resolution["content_found"]
    plan.content_missing = resolution["content_missing"]
    plan.groundcover_found = resolution["groundcover_found"]
    plan.groundcover_missing = resolution["groundcover_missing"]

    if plan.content_missing:
        plan.errors.append(
            f"{len(plan.content_missing)} content entries do not resolve: "
            f"{plan.content_missing[:10]}"
        )
    if plan.groundcover_missing:
        plan.errors.append(
            f"{len(plan.groundcover_missing)} groundcover entries do not resolve: "
            f"{plan.groundcover_missing[:10]}"
        )

    for item in plan.content_found + plan.groundcover_found:
        if not _resolved_in_included(item["path"], included_dirs):
            plan.errors.append(
                f"{item['name']} resolves only from an excluded or engine-owned "
                f"directory: {item['path']}"
            )

    case_variants = resolution.get("case_variant_names") or {}
    top_level_variants = _case_variant_top_level(effective_dirs)
    if case_variants or top_level_variants:
        details: list[str] = []
        if case_variants:
            details.extend(
                f"{ext}={names[:5]}" for ext, names in case_variants.items()
            )
        if top_level_variants:
            details.extend(
                f"{location}={names}"
                for location, names in list(top_level_variants.items())[:5]
            )
        plan.errors.append(
            "case-variant top-level content names can hide a plugin under the "
            "engine's exact-byte MultiDirCollection lookup: "
            + "; ".join(details)
        )

    for position, name in enumerate(plan.fallback_archives):
        resolved = resolve_archive(name, effective_dirs)
        if resolved is None:
            plan.fallback_missing.append(name)
            plan.errors.append(f"fallback archive does not resolve: {name}")
            continue
        plan.fallback_resolved.append(
            {"position": position, "name": name, "path": resolved}
        )
        if not _resolved_in_included(resolved, included_dirs):
            plan.errors.append(
                f"fallback archive {name} resolves only outside the target "
                f"data directories: {resolved}"
            )

    if cross_check_summary and profile.content_report:
        report = profile.content_report
        summary_content = [
            item.get("name") for item in report.get("content_found") or []
        ]
        generated_content = [item["name"] for item in plan.content_found]
        if summary_content and summary_content != generated_content:
            plan.errors.append(
                "content resolution disagrees with the inventory summary; "
                "the source profile changed or the inventory is stale"
            )
        summary_missing = report.get("content_missing")
        if isinstance(summary_missing, list) and summary_missing != plan.content_missing:
            plan.errors.append(
                "content missing list disagrees with the inventory summary"
            )
        for key, actual in (
            ("content_total", len(plan.content)),
            ("groundcover_total", len(plan.groundcover)),
        ):
            expected = report.get(key)
            if isinstance(expected, int) and expected != actual:
                plan.errors.append(
                    f"summary {key}={expected} but generated list has {actual}"
                )

    return plan
