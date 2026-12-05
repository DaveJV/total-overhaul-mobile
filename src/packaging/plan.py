"""Build a dry-run staging plan from a manifest, layout and policy inputs.

Planning reads source metadata and, optionally, hashes.  It never writes,
copies or removes anything.  The ordered target layer directories come from
the mobile-config ``config-plan.json``; packaging refuses to flatten them or to
guess a mapping.  Every unresolved policy question becomes a blocker; a plan
with blockers still renders for diagnosis but cannot be staged.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .budget import BudgetPolicy, evaluate_budget
from .accounting import account_sizes
from .collisions import (
    FS_UNKNOWN,
    check_target_collisions,
    collision_blockers,
)
from .gates import (
    CompatibilityClearance,
    TargetFilesystem,
    compatibility_blockers,
    target_filesystem_blockers,
)
from .hashing import HashCoverage, check_file, sha256_file
from .layout import (
    LayerMapping,
    LayoutError,
    TargetLayout,
    is_engine_resource_source,
    is_pc_builtin_script,
)
from .manifest import ManifestDataset, ManifestRecord, load_manifest
from .model import PlanEntry, StagingPlan
from .omissions import AuthorizationBook
from .order import OrderSpec, resolve_order
from .projection import load_projection
from .results import apply_transform_results, load_transform_results
from .safepaths import UnsafePath, resolve_under, validate_target_path
from .shadows import project_shadow_omissions

HASH_MODES = ("none", "manifest", "all")


@dataclass
class PlanRequest:
    manifest_path: Path
    order_path: Path
    device_serial: str
    layout_path: Path | None = None
    policy: BudgetPolicy = field(default_factory=BudgetPolicy)
    target_filesystem: TargetFilesystem = field(default_factory=TargetFilesystem.unknown)
    compatibility: CompatibilityClearance | None = None
    authorizations: AuthorizationBook = field(default_factory=AuthorizationBook.empty)
    transform_root: Path | None = None
    transform_results_path: Path | None = None
    verify_transform_hashes: bool = True
    projection_path: Path | None = None
    projection_tier: str = "1024"
    allow_absolute_transform_outputs: bool = False
    verify_hashes: str = "manifest"
    overhead_bytes: int = 0
    generated_at: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _serial_problem(serial: str) -> str | None:
    if not serial or not serial.strip():
        return "device serial is empty; an explicit serial is required"
    if serial.strip().lower() in {"any", "default", "*", "0"}:
        return f"device serial {serial!r} is not explicit"
    if any(char.isspace() for char in serial):
        return f"device serial {serial!r} contains whitespace"
    return None


def _add_blocker(plan: StagingPlan, code: str, detail: str, samples: object = ()) -> None:
    plan.add_blocker(code, detail, samples)


def _check_source(
    plan: StagingPlan,
    *,
    path: str | Path,
    expected_bytes: int | None,
    label: str,
    missing_code: str = "source_missing",
    size_code: str = "source_size_mismatch",
) -> bool:
    target = Path(path)
    try:
        stat = target.stat()
    except OSError as exc:
        _add_blocker(plan, missing_code, f"{label}: {exc}", [str(path)])
        return False
    if not target.is_file():
        _add_blocker(plan, missing_code, f"{label}: not a regular file", [str(path)])
        return False
    if expected_bytes is not None and stat.st_size != expected_bytes:
        _add_blocker(
            plan,
            size_code,
            f"{label}: expected {expected_bytes} bytes, found {stat.st_size}",
            [str(path)],
        )
        return False
    return True


def _is_engine_asset(record: ManifestRecord, layout: TargetLayout) -> bool:
    return is_pc_builtin_script(record.relative_path) or is_engine_resource_source(
        record.source_path, layout.engine_install_root
    )


def _exclude_engine_asset(
    record: ManifestRecord,
    layout: TargetLayout,
    plan: StagingPlan,
    required_asset_ids: set[str],
) -> bool:
    """Record an engine-owned row without staging it.

    Returns ``True`` when the row was excluded.  A required content entry or a
    builtin script is a blocker: it can neither be transferred nor dropped
    silently.
    """
    if not _is_engine_asset(record, layout):
        return False
    builtin = is_pc_builtin_script(record.relative_path)
    plan.excluded_engine_assets.append(
        {
            "asset_id": record.asset_id,
            "relative_path": record.relative_path,
            "source_path": record.source_path,
            "kind": record.kind,
            "bytes": record.bytes,
            "reason": (
                "PC engine builtin script must not replace the target build"
                if builtin
                else "desktop engine resources are provided by the target app"
            ),
        }
    )
    if builtin:
        if record.asset_id in required_asset_ids:
            _add_blocker(
                plan,
                "builtin_script_required_forbidden",
                (
                    f"PC engine builtin script {record.relative_path!r} is named "
                    "in required content and cannot be transferred"
                ),
                [record.relative_path],
            )
        else:
            plan.warnings.append(
                f"excluded PC engine builtin script {record.relative_path!r}; "
                "the target app provides its own"
            )
    elif record.asset_id in required_asset_ids or record.kind == "plugin":
        _add_blocker(
            plan,
            "engine_required_asset_forbidden",
            (
                f"required asset {record.relative_path!r} comes from PC engine "
                "resources and may not be transferred"
            ),
            [record.relative_path],
        )
    else:
        plan.warnings.append(
            f"excluded PC engine resource {record.relative_path!r} "
            f"({record.bytes} bytes)"
        )
    return True


def _place(
    record: ManifestRecord,
    layout: TargetLayout,
    plan: StagingPlan,
    *,
    label: str,
    layer_root: str | None = None,
) -> tuple[LayerMapping, str] | None:
    try:
        if layer_root:
            mapping = layout.mapping_for_source_root(layer_root)
        else:
            mapping = layout.mapping_for_source(record.source_path)
    except LayoutError as exc:
        _add_blocker(
            plan,
            "layout_unmapped_asset",
            f"{label} cannot be placed: {exc}",
            [record.source_path],
        )
        return None
    try:
        target = validate_target_path(
            f"{mapping.target_relative}/{record.relative_path}"
        )
    except UnsafePath as exc:
        _add_blocker(
            plan,
            "unsafe_target_path",
            f"{label} target path is unsafe: {exc}",
            [record.relative_path],
        )
        return None
    return mapping, target


def _container_entries(
    dataset: ManifestDataset,
    plan: StagingPlan,
    layout: TargetLayout,
    resolved_archive_order: list[dict[str, Any]],
    required_asset_ids: set[str],
    layer_roots: dict[int, str],
) -> list[PlanEntry]:
    ordered: list[ManifestRecord] = []
    seen: set[str] = set()
    for item in resolved_archive_order:
        record = dataset.by_asset_id.get(item["asset_id"])
        if record is not None and record.asset_id not in seen:
            ordered.append(record)
            seen.add(record.asset_id)
    for record in sorted(
        dataset.canonical_containers(),
        key=lambda item: (item.layer_index, item.relative_path),
    ):
        if record.asset_id not in seen:
            ordered.append(record)
            seen.add(record.asset_id)

    entries: list[PlanEntry] = []
    for record in ordered:
        if record.decision == "omit":
            _add_blocker(
                plan,
                "archive_omission_forbidden",
                f"whole archive {record.relative_path!r} may not be omitted in v1",
                [record.relative_path],
            )
        if _exclude_engine_asset(record, layout, plan, required_asset_ids):
            continue
        placed = _place(
            record,
            layout,
            plan,
            label=f"archive container {record.relative_path!r}",
            layer_root=layer_roots.get(record.layer_index),
        )
        if placed is None:
            continue
        mapping, target = placed
        _check_source(
            plan,
            path=record.source_path,
            expected_bytes=record.bytes,
            label=f"archive container {record.relative_path!r}",
        )
        entries.append(
            PlanEntry(
                asset_ids=(
                    record.asset_id,
                    *dataset.container_aliases().get(record.asset_id, ()),
                ),
                role="container",
                relative_path=record.relative_path,
                output_path=target,
                source_path=record.source_path,
                origin_source_path=record.source_path,
                kind="archive",
                bytes=record.bytes,
                sha256=record.sha256,
                decision="keep",
                effective=None,
                layer_index=record.layer_index,
                copy_mode="container-copy",
                note=(
                    "whole BSA copied byte-for-byte into its mapped layer "
                    f"{mapping.target_relative!r}; member bytes are logical only"
                ),
                layer_dir=mapping.target_relative,
                origin_bytes=record.bytes,
            )
        )
    return entries


def _transform_source(
    record: ManifestRecord, request: PlanRequest, plan: StagingPlan
) -> Path | None:
    if not record.output_path:
        _add_blocker(
            plan,
            "transform_output_incomplete",
            f"transform row {record.relative_path!r} has no output_path",
            [record.relative_path],
        )
        return None
    declaration = record.output_path
    candidate = Path(declaration)
    is_absolute = candidate.is_absolute() or (
        len(declaration) >= 2 and declaration[1] == ":"
    )
    if is_absolute:
        if not request.allow_absolute_transform_outputs:
            _add_blocker(
                plan,
                "transform_output_absolute",
                (
                    f"transform row {record.relative_path!r} declares an absolute "
                    "output path; supply transform_root and a relative output, or "
                    "explicitly allow absolute outputs"
                ),
                [declaration],
            )
            return None
        return candidate
    if request.transform_root is None:
        _add_blocker(
            plan,
            "transform_root_missing",
            f"transform row {record.relative_path!r} needs a transform_root",
            [declaration],
        )
        return None
    try:
        return resolve_under(request.transform_root, declaration)
    except (UnsafePath, OSError) as exc:
        _add_blocker(
            plan,
            "transform_output_unsafe",
            f"transform output path is unsafe: {exc}",
            [declaration],
        )
        return None


def _loose_entries(
    dataset: ManifestDataset,
    request: PlanRequest,
    plan: StagingPlan,
    layout: TargetLayout,
    required_asset_ids: set[str],
    layer_roots: dict[int, str],
) -> list[PlanEntry]:
    entries: list[PlanEntry] = []
    shadowed = 0
    for record in dataset.loose_records():
        if record.effective is False:
            shadowed += 1

        if record.decision == "unresolved":
            _add_blocker(
                plan,
                "unresolved_decision",
                (
                    f"row {record.relative_path!r} is unresolved "
                    f"(layer {record.layer_index}); packaging refuses it"
                ),
                [record.source_path],
            )
            continue

        if record.decision == "transform" and record.kind == "plugin":
            _add_blocker(
                plan,
                "plugin_transform_forbidden",
                f"plugin row {record.relative_path!r} may not be transformed",
                [record.relative_path],
            )

        if record.decision == "omit":
            authorization = request.authorizations.get(record.asset_id)
            plan.omission_requests.append(
                {
                    "asset_id": record.asset_id,
                    "relative_path": record.relative_path,
                    "layer_index": record.layer_index,
                    "bytes": record.bytes,
                    "effective": record.effective,
                    "authorization_present": authorization is not None,
                    "authorization_complete": bool(
                        authorization is not None and authorization.complete
                    ),
                    "applied": False,
                }
            )
            if record.effective is True:
                _add_blocker(
                    plan,
                    "omit_effective_winner",
                    (
                        f"row {record.relative_path!r} is an effective winner and "
                        "cannot be omitted"
                    ),
                    [record.source_path],
                )
            elif record.asset_id in required_asset_ids:
                _add_blocker(
                    plan,
                    "omit_required_plugin",
                    (
                        f"row {record.relative_path!r} is a required content or "
                        "groundcover plugin and cannot be omitted"
                    ),
                    [record.relative_path],
                )
            # Even a complete authorization does not omit a row yet: the
            # conditional policy needs device proof.  Fall through and retain.

        if _exclude_engine_asset(record, layout, plan, required_asset_ids):
            continue

        placed = _place(
            record,
            layout,
            plan,
            label=f"row {record.relative_path!r}",
            layer_root=layer_roots.get(record.layer_index),
        )
        if placed is None:
            continue
        mapping, target = placed

        if record.decision == "transform":
            source = _transform_source(record, request, plan)
            if source is None:
                continue
            if record.output_bytes is None or record.output_sha256 is None:
                _add_blocker(
                    plan,
                    "transform_output_incomplete",
                    (
                        f"transform row {record.relative_path!r} must declare "
                        "output_bytes and output_sha256"
                    ),
                    [record.relative_path],
                )
                continue
            if not _check_source(
                plan,
                path=source,
                expected_bytes=record.output_bytes,
                label=f"transform output for {record.relative_path!r}",
                missing_code="transform_output_missing",
                size_code="transform_output_size_mismatch",
            ):
                continue
            entry = PlanEntry(
                asset_ids=(record.asset_id,),
                role="loose",
                relative_path=record.relative_path,
                output_path=target,
                source_path=str(source),
                origin_source_path=record.source_path,
                kind=record.kind,
                bytes=record.output_bytes,
                sha256=record.output_sha256,
                decision="transform",
                effective=record.effective,
                layer_index=record.layer_index,
                copy_mode="transform-copy",
                note="independent copy of the transformed output",
                layer_dir=mapping.target_relative,
                origin_bytes=record.bytes,
            )
        else:
            if not _check_source(
                plan,
                path=record.source_path,
                expected_bytes=record.bytes,
                label=f"row {record.relative_path!r}",
            ):
                continue
            entry = PlanEntry(
                asset_ids=(record.asset_id,),
                role="loose",
                relative_path=record.relative_path,
                output_path=target,
                source_path=record.source_path,
                origin_source_path=record.source_path,
                kind=record.kind,
                bytes=record.bytes,
                sha256=record.sha256,
                decision="keep",
                effective=record.effective,
                layer_index=record.layer_index,
                copy_mode="source-copy",
                note=(
                    "retained shadowed provider; effectiveness does not authorize "
                    "omission"
                    if record.effective is False
                    else ""
                ),
                layer_dir=mapping.target_relative,
                origin_bytes=record.bytes,
            )
        entries.append(entry)

    if shadowed:
        plan.warnings.append(
            f"{shadowed} shadowed rows are retained; effective=false is not an "
            "omission licence"
        )
    return entries


def _deduplicate(entries: list[PlanEntry], plan: StagingPlan) -> list[PlanEntry]:
    """Collapse only rows that name the exact same physical source at one path."""
    grouped: dict[str, list[PlanEntry]] = {}
    order: list[str] = []
    for entry in entries:
        if entry.target_path not in grouped:
            order.append(entry.target_path)
        grouped.setdefault(entry.target_path, []).append(entry)

    result: list[PlanEntry] = []
    for target in order:
        group = grouped[target]
        if len(group) == 1:
            result.append(group[0])
            continue
        signature = {
            (item.source_path, item.bytes, item.sha256, item.copy_mode)
            for item in group
        }
        if len(signature) == 1:
            merged_ids: list[str] = []
            for item in group:
                for asset_id in item.asset_ids:
                    if asset_id not in merged_ids:
                        merged_ids.append(asset_id)
            first = group[0]
            result.append(
                PlanEntry(
                    asset_ids=tuple(merged_ids),
                    role=first.role,
                    relative_path=first.relative_path,
                    output_path=first.output_path,
                    source_path=first.source_path,
                    origin_source_path=first.origin_source_path,
                    kind=first.kind,
                    bytes=first.bytes,
                    sha256=first.sha256,
                    decision=first.decision,
                    effective=first.effective,
                    layer_index=first.layer_index,
                    copy_mode=first.copy_mode,
                    note="identical physical source indexed more than once; copied once",
                    layer_dir=first.layer_dir,
                    origin_bytes=first.origin_bytes,
                )
            )
            plan.warnings.append(
                f"coalesced {len(group)} identical-source rows at {target!r}"
            )
        else:
            # Leave them in place; collision analysis turns this into a blocker.
            result.extend(group)
    return result


def _hash_entries(
    plan: StagingPlan, entries: list[PlanEntry], mode: str
) -> HashCoverage:
    coverage = HashCoverage(mode=mode, entries=len(entries))
    if mode == "none":
        return coverage
    for entry in entries:
        expected = entry.sha256
        if expected is None and mode == "manifest":
            coverage.missing_hash += 1
            continue
        if expected is None:
            try:
                sha256_file(entry.source_path)
            except OSError as exc:
                coverage.missing_files.append(entry.source_path)
                _add_blocker(
                    plan,
                    "source_missing",
                    f"hash pass could not read {entry.source_path}: {exc}",
                    [entry.source_path],
                )
                continue
            coverage.verified += 1
            coverage.bytes_hashed += entry.bytes
            continue
        check = check_file(
            entry.source_path,
            expected_sha256=expected,
            expected_bytes=entry.bytes,
        )
        coverage.verified += 1
        coverage.bytes_hashed += entry.bytes
        if check.ok:
            coverage.matched += 1
        elif check.computed is None and "missing" in check.reason:
            coverage.missing_files.append(entry.source_path)
            _add_blocker(
                plan,
                "source_missing",
                f"hash pass: {entry.source_path}: {check.reason}",
                [entry.source_path],
            )
        else:
            coverage.mismatched.append(entry.source_path)
            code = (
                "transform_output_hash_mismatch"
                if entry.copy_mode == "transform-copy"
                else "source_hash_mismatch"
            )
            _add_blocker(
                plan,
                code,
                f"{entry.source_path}: {check.reason}",
                [entry.source_path],
            )
    return coverage


def _check_manifest_layers(dataset: ManifestDataset, plan: StagingPlan) -> None:
    archive_layers = sorted(
        {record.layer_index for record in dataset.canonical_containers()}
    )
    directory_layers = sorted(
        {record.layer_index for record in dataset.loose_records()}
    )
    if archive_layers and directory_layers and max(archive_layers) >= min(directory_layers):
        _add_blocker(
            plan,
            "layer_order_invalid",
            "archive layers must be registered before loose directory layers",
        )


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _cross_check_layout(
    layout: TargetLayout,
    spec: OrderSpec,
    dataset: ManifestDataset,
    resolution: Any,
    plan: StagingPlan,
) -> None:
    """Verify the order document and required assets against the layer layout."""
    if not spec.data_dirs:
        _add_blocker(
            plan,
            "order_data_dirs_missing",
            "order document does not declare the source data-directory order",
        )
        return

    declared_excluded = {_norm(item["source_path"]) for item in layout.excluded}
    engine_dirs = [
        item
        for item in spec.data_dirs
        if is_engine_resource_source(item, layout.engine_install_root)
    ]
    included = [item for item in spec.data_dirs if item not in engine_dirs]
    for item in engine_dirs:
        if _norm(item) not in declared_excluded:
            plan.warnings.append(
                "engine resource directory is excluded by classification and has "
                f"no target mapping: {item!r}"
            )

    mapped_sources = [mapping.source_path for mapping in layout.mappings]
    if len(included) != len(mapped_sources) or any(
        _norm(left) != _norm(right) for left, right in zip(included, mapped_sources)
    ):
        _add_blocker(
            plan,
            "layout_order_mismatch",
            (
                f"declared data-directory order ({len(included)} non-engine dirs) "
                f"does not match the {len(mapped_sources)} ordered layout mappings"
            ),
            [
                *[f"declared: {item}" for item in included[:5]],
                *[f"mapped: {item}" for item in mapped_sources[:5]],
            ],
        )

    # Every required content/groundcover file and archive container must have
    # exactly one mapped source directory.
    required_rows: list[tuple[str, str]] = []
    for item in resolution.content_order:
        required_rows.append(("content", item["asset_id"]))
    for item in resolution.groundcover_order:
        required_rows.append(("groundcover", item["asset_id"]))
    for item in resolution.archive_order:
        required_rows.append(("archive", item["asset_id"]))
    for label, asset_id in required_rows:
        record = dataset.by_asset_id.get(asset_id)
        if record is None:
            _add_blocker(
                plan,
                "required_asset_missing",
                f"{label} asset {asset_id} is not in the manifest",
            )
            continue
        if is_engine_resource_source(record.source_path, layout.engine_install_root):
            _add_blocker(
                plan,
                "engine_required_asset_forbidden",
                f"{label} asset {record.relative_path!r} comes from PC engine resources",
                [record.relative_path],
            )
            continue
        try:
            layout.mapping_for_source(record.source_path)
        except LayoutError as exc:
            code = (
                "archive_container_unmapped"
                if label == "archive"
                else "required_asset_unmapped"
            )
            _add_blocker(
                plan,
                code,
                f"{label} asset {record.relative_path!r} cannot be placed: {exc}",
                [record.relative_path],
            )


def build_plan(request: PlanRequest) -> StagingPlan:
    if request.verify_hashes not in HASH_MODES:
        raise ValueError(f"verify_hashes must be one of {HASH_MODES}")

    # Build-only planning does not need a device.  An empty serial is a local
    # build; a non-empty serial is validated when it is supplied.
    serial = (request.device_serial or "").strip()
    plan = StagingPlan(
        generated_at=request.generated_at or _now(),
        device_serial=serial,
    )
    plan.limitations.extend(
        [
            "G0 and G0.5 remain provisional for the target filesystem and runtime "
            "GL4ES behavior; no release gate is certified here.",
            "Actual deployment, APK install and phone writes are not implemented; "
            "device transfer is exercised against a mock transport only.",
            "Media optimization is deferred; plan sizes are manifest output sizes.",
            "Target layer directories are taken verbatim from config-plan.json; "
            "packaging refuses to flatten or re-sort them.",
            "Layer ownership comes from the manifest layer index and its derived "
            "source data directory; nested configured data directories are "
            "legitimate and are not collapsed.",
            "A projection is arithmetic from worker planning records, not an "
            "executed transform and not a budget certification.",
            "Desktop engine resources/vfs and resources/vfs-mw are excluded, and "
            "PC engine builtin scripts are never transferred.",
            "Packaging does not scan plugin records. Any omission authorization must "
            "carry external plugin-reference and target-filesystem proof.",
            "Whole BSA files are copied byte-for-byte; member transforms and repacks "
            "are refused in v1.",
            "A transform output_path is a build-machine file; the staged target name "
            "remains the unchanged relative_path under its mapped layer.",
            "Only caller-supplied overhead_bytes are counted beyond manifest entries; "
            "generated configuration is mobile-config scope.",
            "Target collision counts cover the staged loose and container tree only. "
            "Archive members are not loose target entries, so counts differ from the "
            "inventory's flatten analysis by design.",
            "Free space must be refreshed immediately before any transfer; this plan "
            "uses the supplied measurement and timestamp.",
            "Shadowed assets are retained. The conditional projection is diagnostic "
            "only; no omission is applied until device proof exists.",
        ]
    )

    if serial:
        serial_problem = _serial_problem(serial)
        if serial_problem:
            _add_blocker(plan, "device_serial_invalid", serial_problem)

    dataset = load_manifest(request.manifest_path)
    if dataset.errors:
        for error in dataset.errors[:50]:
            _add_blocker(plan, "invalid_manifest", error)
        if len(dataset.errors) > 50:
            _add_blocker(
                plan,
                "invalid_manifest",
                f"{len(dataset.errors) - 50} further manifest errors suppressed",
            )
        plan.limitations.append("Manifest is invalid; no entries were planned.")
        return plan

    if request.layout_path is None:
        _add_blocker(
            plan,
            "layout_missing",
            "no config-plan.json was supplied; the target layer layout is required",
        )
        plan.limitations.append("Layout is missing; no entries were planned.")
        return plan
    try:
        layout = TargetLayout.load(request.layout_path)
    except (OSError, ValueError) as exc:
        _add_blocker(plan, "invalid_layout", f"cannot load config plan: {exc}")
        plan.limitations.append("Layout is invalid; no entries were planned.")
        return plan
    plan.target_root = layout.root
    plan.layout = layout.to_json()
    for warning in layout.warnings:
        plan.warnings.append(f"layout: {warning}")
    if layout.errors:
        for error in layout.errors:
            _add_blocker(plan, "invalid_layout", error)
        plan.limitations.append("Layout is invalid; no entries were planned.")
        return plan

    try:
        spec = OrderSpec.load(request.order_path)
    except (OSError, ValueError) as exc:
        _add_blocker(plan, "invalid_order", f"cannot load order document: {exc}")
        return plan

    layer_roots, layer_issues = dataset.layer_roots()
    for issue in layer_issues[:50]:
        plan.warnings.append(f"manifest layer root: {issue}")
    if len(layer_issues) > 50:
        plan.warnings.append(
            f"manifest layer root: {len(layer_issues) - 50} further issues suppressed"
        )

    projection_load = None
    if request.projection_path is not None:
        projection_load = load_projection(
            request.projection_path, tier=request.projection_tier
        )
        plan.projection = {
            **projection_load.to_json(),
            "applied": False,
            "projected_bytes": 0,
        }
        for error in projection_load.errors[:50]:
            _add_blocker(plan, "invalid_projection", error)
        if len(projection_load.errors) > 50:
            _add_blocker(
                plan,
                "invalid_projection",
                f"{len(projection_load.errors) - 50} further projection errors suppressed",
            )

    if request.transform_results_path is not None:
        if request.transform_root is None:
            _add_blocker(
                plan,
                "transform_root_missing",
                "transform results require an explicit --transform-root stage directory",
            )
            plan.transform_results = {
                "path": str(request.transform_results_path),
                "accepted": 0,
                "rejected": 0,
                "error": "transform_root missing",
            }
        else:
            result_load = load_transform_results(request.transform_results_path)
            plan.transform_results = apply_transform_results(
                dataset,
                result_load,
                plan,
                transform_root=request.transform_root,
                verify_source_hashes=request.verify_transform_hashes,
                verify_output_hashes=request.verify_transform_hashes,
            )
    else:
        plan.transform_results = {"status": "not_supplied"}

    for error in request.authorizations.errors:
        _add_blocker(plan, "invalid_authorizations", error)

    resolution = resolve_order(dataset, spec)
    for error in resolution.errors:
        _add_blocker(plan, "order_invalid", error)

    _cross_check_layout(layout, spec, dataset, resolution, plan)

    # Names declared as content/groundcover are required even when resolution
    # fails because the row is omitted or loses effectiveness.  This keeps a
    # refused omission visible instead of silently disappearing.
    required_ids = set(resolution.required_asset_ids)
    required_names = set(spec.content) | set(spec.groundcover)
    for record in dataset.records:
        if record.is_member or record.is_container:
            continue
        if (
            record.kind == "plugin"
            and record.relative_path.replace("\\", "/") in required_names
        ):
            required_ids.add(record.asset_id)

    # Archive members are never staged independently.
    for member in dataset.member_records():
        if member.decision != "keep":
            _add_blocker(
                plan,
                "bsa_member_decision_forbidden",
                (
                    f"archive member {member.relative_path!r} (container "
                    f"{member.container_id}) has decision {member.decision!r}; "
                    "whole-BSA preservation forbids member transforms or omissions"
                ),
                [member.relative_path],
            )

    entries = _container_entries(
        dataset, plan, layout, resolution.archive_order, required_ids, layer_roots
    ) + _loose_entries(dataset, request, plan, layout, required_ids, layer_roots)
    entries = _deduplicate(entries, plan)
    plan.entries = entries

    aliases = dataset.container_aliases()
    if aliases:
        plan.warnings.append(
            f"{sum(len(value) for value in aliases.values())} duplicate archive "
            "container rows were coalesced by physical file identity"
        )

    # Required plugins and archives must survive selection unchanged.
    staged_asset_ids: set[str] = set()
    for entry in entries:
        staged_asset_ids.update(entry.asset_ids)
    for asset_id in sorted(required_ids):
        if asset_id not in staged_asset_ids:
            record = dataset.by_asset_id.get(asset_id)
            name = record.relative_path if record is not None else asset_id
            _add_blocker(
                plan,
                "required_asset_not_staged",
                f"required content/groundcover/archive asset is not staged: {name!r}",
                [name],
            )

    plan.content_order = resolution.content_order
    plan.groundcover_order = resolution.groundcover_order
    plan.archive_order = resolution.archive_order
    plan.layer_order = layout.as_layer_order()
    _check_manifest_layers(dataset, plan)

    if plan.omission_requests:
        _add_blocker(
            plan,
            "omission_not_authorized_pending_device_proof",
            (
                f"{len(plan.omission_requests)} omission request(s) are deferred; "
                "shadow omission is conditional until target and engine proof exists"
            ),
            [item["relative_path"] for item in plan.omission_requests[:10]],
        )

    projection = project_shadow_omissions(
        dataset,
        required_asset_ids=required_ids,
        retained_asset_ids=staged_asset_ids,
        target_filesystem_mode=request.target_filesystem.mode,
    )
    plan.shadow_projection = projection.to_json()
    if projection.candidates:
        plan.warnings.append(
            f"{len(projection.candidates)} shadowed asset(s) pass the structural "
            "conditions; the projection is diagnostic only and every shadowed row "
            "is retained, so no device proof is required for this plan"
        )

    plan.target_filesystem = request.target_filesystem.to_json()
    for payload in target_filesystem_blockers(
        request.target_filesystem, expected_serial=request.device_serial
    ):
        _add_blocker(
            plan,
            payload["code"],
            payload["detail"],
            payload.get("samples", ()),
        )

    plan.compatibility = (
        request.compatibility.to_json()
        if request.compatibility is not None
        else {"status": "missing"}
    )
    for payload in compatibility_blockers(
        request.compatibility,
        required_plugin_names=resolution.required_plugin_names,
    ):
        _add_blocker(
            plan,
            payload["code"],
            payload["detail"],
            payload.get("samples", ()),
        )

    collision_report = check_target_collisions(
        entries,
        filesystem_mode=request.target_filesystem.mode
        if request.target_filesystem.mode != FS_UNKNOWN
        else FS_UNKNOWN,
    )
    plan.collisions = collision_report.to_json()
    for payload in collision_blockers(collision_report):
        _add_blocker(
            plan,
            payload["code"],
            payload["detail"],
            payload.get("samples", ()),
        )
    if collision_report.non_ascii_paths:
        plan.warnings.append(
            f"{collision_report.non_ascii_paths} target paths contain non-ASCII "
            "characters; no Unicode folding is assumed"
        )

    if request.overhead_bytes < 0:
        _add_blocker(plan, "invalid_overhead", "overhead_bytes is negative")
    overhead = max(request.overhead_bytes, 0)
    projection_map = (
        projection_load.projected if projection_load is not None else None
    )
    size_account = account_sizes(
        entries,
        projection=projection_map,
        layer_order=layout.as_layer_order(),
    )
    plan.size_account = size_account.to_json()
    plan.required_bytes = max(size_account.staged_bytes + overhead, 0)
    budget = evaluate_budget(plan.required_bytes, request.policy)
    plan.budget = budget.to_json()
    for payload in budget.blockers:
        _add_blocker(
            plan,
            payload["code"],
            payload["detail"],
            payload.get("samples", ()),
        )
    if plan.required_bytes < request.policy.target_min_bytes:
        plan.warnings.append(
            f"plan is below the planning target minimum "
            f"({plan.required_bytes} < {request.policy.target_min_bytes} bytes); "
            "verify no fidelity-bearing asset was dropped"
        )
    if plan.required_bytes > request.policy.target_max_bytes:
        plan.warnings.append(
            f"staged size {plan.required_bytes} bytes exceeds the advisory "
            f"planning target {request.policy.target_max_bytes} bytes; only the "
            "measured free-space hard cap blocks staging"
        )

    if projection_load is not None:
        projected_total = max(size_account.projected_bytes + overhead, 0)
        projection_budget = evaluate_budget(projected_total, request.policy)
        unexecuted_files = 0
        unexecuted_baseline = 0
        unexecuted_projected = 0
        matched_entries = 0
        for entry in entries:
            value = None
            for asset_id in entry.asset_ids:
                if asset_id in projection_load.projected:
                    value = projection_load.projected[asset_id]
                    break
            if value is None:
                continue
            matched_entries += 1
            if value < entry.origin_bytes and entry.decision != "transform":
                unexecuted_files += 1
                unexecuted_baseline += entry.origin_bytes
                unexecuted_projected += value
        plan.projection.update(
            {
                "applied": bool(matched_entries),
                "matched_entries": matched_entries,
                "projected_bytes": projected_total,
                "baseline_bytes": size_account.baseline_bytes + overhead,
                "staged_bytes": plan.required_bytes,
                "saved_vs_baseline_bytes": max(
                    size_account.baseline_bytes + overhead - projected_total, 0
                ),
                "within_hard_cap": projection_budget.within_hard_cap,
                "within_target": projection_budget.within_target,
                "hard_cap_bytes": projection_budget.policy.hard_cap_bytes,
                "headroom_bytes": projection_budget.headroom_bytes,
                "unexecuted_files": unexecuted_files,
                "unexecuted_baseline_bytes": unexecuted_baseline,
                "unexecuted_projected_bytes": unexecuted_projected,
            }
        )
        if (
            projection_budget.within_hard_cap is False
            and projection_budget.policy.hard_cap_bytes is not None
        ):
            _add_blocker(
                plan,
                "projection_exceeds_hard_cap",
                (
                    f"post-transform projection is {projected_total} bytes; hard "
                    f"cap is {projection_budget.policy.hard_cap_bytes} bytes"
                ),
            )
        if unexecuted_files:
            _add_blocker(
                plan,
                "transform_execution_incomplete",
                (
                    f"{unexecuted_files} asset(s) have a validated transform "
                    "projection but no validated worker result yet; do not stage "
                    "the full payload until the transform run produces them"
                ),
                [
                    entry.relative_path
                    for entry in entries
                    if any(
                        projection_load.projected.get(asset_id, entry.origin_bytes)
                        < entry.origin_bytes
                        for asset_id in entry.asset_ids
                    )
                    and entry.decision != "transform"
                ][:10],
            )
        elif (
            size_account.staged_bytes + overhead
            > (projection_budget.policy.hard_cap_bytes or 0)
            and projection_budget.within_hard_cap
        ):
            plan.warnings.append(
                "full-layer post-transform projection fits the hard cap, so no "
                "shadow omission is required; execute the validated transforms "
                "before staging"
            )

    plan.hash_coverage = _hash_entries(
        plan, entries, request.verify_hashes
    ).to_json()

    plan.warnings.append(
        "planning is not deployment permission; integrator approval and device "
        "evidence are still required"
    )
    return plan
