"""One resumable, user-input-driven build command.

The command runs inventory -> mobile config -> texture plan -> pinned atlas ->
texture staging -> local assembly -> manual bundle.  It never calls ADB and
never needs a device serial.  Every stage is keyed by its inputs, parameters,
tools and upstream keys, and writes to a content-addressed directory so a tier,
encoder or input change cannot reuse stale outputs.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from total_overhaul_mobile.inventory.analyze import analyze, write_outputs as write_inventory_outputs
from total_overhaul_mobile.mobile_config.generate import (
    GenerateOptions,
    PlanError,
    build_plan as build_mobile_plan,
    write_outputs as write_mobile_outputs,
)
from total_overhaul_mobile.mobile_config.profile import ProfileError, SourceProfile
from total_overhaul_mobile.packaging.budget import GIB, BudgetPolicy
from total_overhaul_mobile.packaging.finalize import (
    AssemblyRefused,
    assemble_local,
    build_assembly_plan,
    snapshot_batch,
)
from total_overhaul_mobile.packaging.gates import CompatibilityClearance, TargetFilesystem
from total_overhaul_mobile.packaging.plan import PlanRequest, build_plan as build_packaging_plan
from total_overhaul_mobile.packaging.report import write_outputs as write_packaging_outputs
from total_overhaul_mobile.packaging.texture_batch import load_batch, load_batch_summary
from total_overhaul_mobile.textures.batch import BatchWorker, LayerLayout, OutputOverride
from total_overhaul_mobile.textures.planner import build_plan as build_texture_plan
from total_overhaul_mobile.textures.planner import write_outputs as write_texture_outputs
from total_overhaul_mobile.textures.semantics import DEFAULT_CONFIG

from .atlas import (
    MAX_TEXTURE_SIZE,
    REFERENCE_ENCODER,
    AtlasDependencyError,
    AtlasValidationError,
    find_candidates,
    resolve_atlas,
)
from .config import ResolvedConfig
from .manifest import write_manual_bundle
from .stages import StageContext, StageEngine, code_digest, python_sources
from .util import (
    atomic_write_json,
    atomic_write_text,
    canonical_json,
    find_git_root,
    iter_jsonl,
    now_iso,
    read_json,
    sha256_file,
    sha256_json,
)

STAGES = (
    "inventory",
    "mobile-config",
    "texture-plan",
    "atlas",
    "textures",
    "assemble",
    "bundle",
)


class BuildError(RuntimeError):
    def __init__(
        self,
        code: str,
        detail: str,
        samples: Iterable[str] = (),
        *,
        stage: str | None = None,
    ) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.samples = list(samples)
        # Name of the running stage on failure or cancellation; ``None`` when
        # the error predates any stage (configuration and output checks).
        self.stage = stage


@dataclass
class BuildResult:
    out_root: Path
    stages: dict[str, dict[str, Any]] = field(default_factory=dict)
    payload_root: Path | None = None
    bundle_dir: Path | None = None
    final_manifest: Path | None = None
    payload_digest: str = ""
    files: int = 0
    bytes: int = 0
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    # Deployment-only blockers carried by the assembly summary.  They never
    # stop a local build; the GUI uses them to hide the device steps.
    deployment_blockers: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "tom-build-result-1",
            "out_root": str(self.out_root),
            "stages": self.stages,
            "payload_root": str(self.payload_root) if self.payload_root else None,
            "bundle_dir": str(self.bundle_dir) if self.bundle_dir else None,
            "final_manifest": str(self.final_manifest) if self.final_manifest else None,
            "payload_digest": self.payload_digest,
            "files": self.files,
            "bytes": self.bytes,
            "warnings": self.warnings,
            "limitations": self.limitations,
            "deployment_blockers": self.deployment_blockers,
            "transfer_performed": False,
            "runtime_verified": False,
        }


def _sha_or_none(value: str | Path | None) -> str | None:
    if value in (None, ""):
        return None
    path = Path(value)
    if not path.is_file():
        return None
    return sha256_file(path)


def _require_file(path: Path, code: str, label: str) -> Path:
    if not path.is_file():
        raise BuildError(code, f"{label} is missing: {path}")
    return path


def _source_parameters(config: ResolvedConfig) -> tuple[Path, Path | None, Path | None]:
    source = Path(str(config.require("source.config"))).expanduser()
    if source.is_dir():
        config_dir = source
        config_file = _require_file(
            config_dir / "openmw.cfg", "source_config_missing", "openmw.cfg"
        )
    else:
        config_file = _require_file(
            source, "source_config_missing", "source configuration"
        )
        if config_file.name.lower() != "openmw.cfg":
            raise BuildError(
                "source_config_invalid",
                (
                    f"source.config must be an openmw.cfg file or its directory, "
                    f"found {config_file.name!r}"
                ),
            )
        config_dir = config_file.parent
    base_config = config.path("source.base_config")
    settings = config.path("source.settings")
    if base_config is not None:
        _require_file(base_config, "source_base_config_missing", "base config")
    if settings is not None:
        _require_file(settings, "source_settings_missing", "settings.cfg")
    return config_dir, base_config, settings


def _load_profile(summary_path: Path) -> SourceProfile:
    summary = read_json(summary_path)
    try:
        return SourceProfile.from_summary(summary)
    except ProfileError as exc:
        raise BuildError("inventory_profile_invalid", str(exc)) from exc


def _write_source_stats(manifest: Path, out_path: Path) -> Path:
    """Freeze every physical source size and mtime after inventory."""

    rows = iter_jsonl(manifest)
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("container_id") is not None:
            continue
        path = str(row.get("source_path", ""))
        if not path or path in seen:
            continue
        try:
            stat = Path(path).stat()
        except OSError:
            seen[path] = {"path": path, "size": None, "mtime_ns": None}
            continue
        seen[path] = {
            "path": path,
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
        }
    temporary = out_path.with_name(out_path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        for path in sorted(seen):
            stream.write(json.dumps(seen[path], ensure_ascii=False) + "\n")
    temporary.replace(out_path)
    return out_path


def _verify_frozen_sources(stats_path: Path) -> None:
    changed: list[str] = []
    missing: list[str] = []
    for row in iter_jsonl(stats_path):
        path = str(row.get("path", ""))
        try:
            stat = Path(path).stat()
        except OSError:
            missing.append(path)
            if len(missing) >= 20:
                break
            continue
        if stat.st_size != row.get("size") or stat.st_mtime_ns != row.get("mtime_ns"):
            changed.append(path)
            if len(changed) >= 20:
                break
    if missing or changed:
        raise BuildError(
            "source_changed_since_inventory",
            (
                "the source tree changed after the frozen inventory; run a new "
                "inventory instead of resuming (rerun with --no-resume or a "
                "fresh output staging root)"
            ),
            missing + changed,
        )


def _stage_error(ctx: StageContext, error: Exception) -> None:
    try:
        ctx.fail(str(error))
    except Exception:
        pass


def _count_lines(path: Path) -> int:
    total = 0
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                total += 1
    return total


def _item_emitter(
    progress: Callable[[dict[str, Any]], None] | None,
    stage: str,
    total: int,
) -> Callable[[int], None]:
    """Coalesce per-file progress to roughly 20 events per second."""

    last = 0.0

    def report(done: int) -> None:
        nonlocal last
        now = time.monotonic()
        if done < total and now - last < 0.05:
            return
        last = now
        if progress is None:
            return
        try:
            progress(
                {
                    "event": "items",
                    "stage": stage,
                    "done": int(done),
                    "total": int(total),
                }
            )
        except Exception:
            pass

    return report


def _run_inventory(
    engine: StageEngine,
    config: ResolvedConfig,
) -> tuple[dict[str, Any], StageContext]:
    config_dir, base_config, settings = _source_parameters(config)
    config_file = config_dir / "openmw.cfg"
    inputs: dict[str, Any] = {"openmw.cfg": sha256_file(config_file)}
    if base_config is not None:
        inputs["base_config"] = sha256_file(base_config)
    effective_settings = config_dir / "settings.cfg"
    if effective_settings.is_file():
        inputs["settings.cfg"] = sha256_file(effective_settings)
    if settings is not None and settings != effective_settings:
        inputs["source.settings"] = sha256_file(settings)
    mod_root = config.path("source.mod_root")
    params = {
        "config_dir": str(config_dir),
        "base_config": str(base_config) if base_config else None,
        "tree_root": str(mod_root) if mod_root else None,
        "hash_content": True,
    }
    ctx = engine.start("inventory", inputs=inputs, params=params)
    if ctx.resumed and not ctx.output("source-stats.jsonl").is_file():
        ctx.resumed = False
    if not ctx.resumed:
        try:
            result = analyze(
                config_dir,
                results_dir=ctx.directory,
                base_config=base_config,
                tree_root=mod_root,
                hash_content=True,
            )
            if result.blockers:
                codes = ", ".join(sorted({item.code for item in result.blockers}))
                raise BuildError(
                    "inventory_blocked",
                    f"inventory reported blockers: {codes}",
                    [item.detail for item in result.blockers[:10]],
                )
            written = write_inventory_outputs(result, ctx.directory)
            stats = _write_source_stats(
                Path(written["manifest"]), ctx.output("source-stats.jsonl")
            )
            ctx.complete(
                {
                    "manifest": written["manifest"],
                    "summary": written["summary"],
                    "report": written["report"],
                    "source_stats": stats,
                },
                warnings=list(result.warnings[:50]),
            )
        except Exception as exc:
            _stage_error(ctx, exc)
            if isinstance(exc, BuildError):
                raise
            raise BuildError("inventory_failed", str(exc)) from exc
    return read_json(ctx.output("summary.json")), ctx


def _run_mobile_config(
    engine: StageEngine,
    config: ResolvedConfig,
    inventory: dict[str, Any],
    inventory_ctx: StageContext,
) -> tuple[dict[str, Any], StageContext]:
    manifest = inventory_ctx.output("manifest.jsonl")
    summary = inventory_ctx.output("summary.json")
    settings = config.path("source.settings")
    inputs = {
        "manifest": sha256_file(manifest),
        "summary": sha256_file(summary),
        "settings.cfg": _sha_or_none(settings),
    }
    target_root = str(config.require("layout.target_root"))
    budget = float(config.get("build.budget_gib"))
    params = {
        "target_root": target_root,
        "prefix": str(config.get("layout.prefix")),
        "preset": str(config.get("build.preset")),
        "resolution": str(config.get("build.resolution")),
        "package": str(config.get("build.package")),
        "engine": str(config.get("build.engine")),
        "budget_gib": budget,
        "reserve_gib": float(config.get("build.reserve_gib")),
        "texture_tier": str(config.get("build.texture_tier")),
    }
    ctx = engine.start("mobile-config", inputs=inputs, params=params)
    if not ctx.resumed:
        try:
            profile = _load_profile(summary)
            options = GenerateOptions(
                target_root=target_root,
                preset=str(config.get("build.preset")),
                layout_prefix=str(config.get("layout.prefix")),
                include_defaults_overrides=True,
                planning_min_gib=max(0.000001, budget * 0.8),
                planning_max_gib=budget,
                reserve_gib=float(config.get("build.reserve_gib")),
                free_space_gib=None,
                resolution=str(config.get("build.resolution")),
                device_serial="",
                package=str(config.get("build.package")),
                target_engine=str(config.get("build.engine")),
                texture_tier=str(config.get("build.texture_tier")),
            )
            bundle = build_mobile_plan(
                profile,
                options,
                source_settings_path=settings,
                manifest_path=manifest,
            )
            if bundle.validation.errors:
                raise BuildError(
                    "mobile_config_invalid",
                    "generated mobile config failed validation",
                    list(bundle.validation.errors[:10]),
                )
            written = write_mobile_outputs(bundle, ctx.directory)
            ctx.complete(
                {name: item["path"] for name, item in written["files"].items()},
                warnings=list(bundle.plan.get("warnings", [])[:50]),
                limitations=list(bundle.plan.get("unknowns", [])[:50]),
            )
        except Exception as exc:
            _stage_error(ctx, exc)
            if isinstance(exc, BuildError):
                raise
            if isinstance(exc, (PlanError, ProfileError, ValueError, OSError)):
                raise BuildError("mobile_config_failed", str(exc)) from exc
            raise
    return read_json(ctx.output("config-plan.json")), ctx


def _run_texture_plan(
    engine: StageEngine,
    config: ResolvedConfig,
    inventory_ctx: StageContext,
) -> tuple[list[dict[str, Any]], StageContext]:
    manifest = inventory_ctx.output("manifest.jsonl")
    tier = int(config.get("build.texture_tier"))
    inputs = {"manifest": sha256_file(manifest)}
    params = {
        "tier": tier,
        "semantic_config": sha256_json(DEFAULT_CONFIG.to_dict()),
    }
    ctx = engine.start("texture-plan", inputs=inputs, params=params)
    if not ctx.resumed:
        try:
            result = build_texture_plan(
                manifest,
                tiers=[tier],
                config=DEFAULT_CONFIG,
            )
            if not result.rows:
                raise BuildError(
                    "texture_plan_empty", "the inventory manifest has no texture rows"
                )
            write_texture_outputs(result, ctx.directory)
            warnings = list(result.warnings[:100])
            warnings.extend(
                f"texture plan blocker {item['code']}: {item['detail']}"
                for item in result.blockers[:50]
            )
            ctx.complete(
                {
                    "plan": ctx.output("texture-plan.jsonl"),
                    "summary": ctx.output("texture-summary.json"),
                    "report": ctx.output("texture-report.md"),
                    "transform_results": ctx.output("texture-transform-results.jsonl"),
                },
                warnings=warnings,
            )
        except Exception as exc:
            _stage_error(ctx, exc)
            if isinstance(exc, BuildError):
                raise
            raise BuildError("texture_plan_failed", str(exc)) from exc
    return iter_jsonl(ctx.output("texture-plan.jsonl")), ctx


def _run_atlas(
    engine: StageEngine,
    config: ResolvedConfig,
    texture_rows: list[dict[str, Any]],
    texture_ctx: StageContext,
) -> tuple[dict[str, Any], StageContext]:
    policy = str(config.get("build.atlas_policy"))
    encoder = config.path("build.encoder")
    candidates = find_candidates(texture_rows, limit=MAX_TEXTURE_SIZE)
    inputs: dict[str, Any] = {
        "texture-plan": sha256_file(texture_ctx.output("texture-plan.jsonl")),
    }
    for item in candidates:
        inputs[f"source:{item.asset_id}"] = sha256_file(item.source_path)
    params = {
        "policy": policy,
        "limit": MAX_TEXTURE_SIZE,
        "candidate": candidates[0].asset_id if len(candidates) == 1 else None,
        "validation_grid": 64,
    }
    tools = (
        {"encoder": REFERENCE_ENCODER.to_json()}
        if policy == "pinned-required"
        else {}
    )
    ctx = engine.start("atlas", inputs=inputs, params=params, tools=tools)
    if not ctx.resumed:
        try:
            result = resolve_atlas(
                texture_rows,
                policy=policy,
                encoder_path=encoder,
                out_dir=ctx.directory,
                limit=MAX_TEXTURE_SIZE,
            )
            atomic_write_json(ctx.output("atlas.json"), result.to_json())
            outputs = {"atlas": ctx.output("atlas.json")}
            if result.override_path is not None:
                outputs["override"] = result.override_path
            ctx.complete(
                outputs,
                warnings=result.warnings,
                limitations=result.limitations,
            )
        except (AtlasDependencyError, AtlasValidationError) as exc:
            _stage_error(ctx, exc)
            raise BuildError(getattr(exc, "code", "atlas_failed"), str(exc)) from exc
        except Exception as exc:
            _stage_error(ctx, exc)
            raise BuildError("atlas_failed", str(exc)) from exc
    return read_json(ctx.output("atlas.json")), ctx


def _run_textures(
    engine: StageEngine,
    config: ResolvedConfig,
    inventory_ctx: StageContext,
    mobile_ctx: StageContext,
    texture_ctx: StageContext,
    atlas_ctx: StageContext,
    atlas_result: dict[str, Any],
    resume: bool,
    *,
    progress: Callable[[dict[str, Any]], None] | None = None,
    cancel: threading.Event | None = None,
) -> tuple[dict[str, Any], StageContext]:
    layout_path = _require_file(
        mobile_ctx.output("config-plan.json"),
        "mobile_config_missing",
        "config-plan.json",
    )
    overrides: dict[str, OutputOverride] = {}
    override_path = atlas_ctx.output("override.json")
    if atlas_result.get("applied"):
        if not override_path.is_file():
            raise BuildError(
                "atlas_override_missing",
                f"the atlas stage recorded an override but {override_path} is missing",
            )
        overrides = OutputOverride.load(override_path)
    inputs = {
        "manifest": sha256_file(inventory_ctx.output("manifest.jsonl")),
        "config-plan": sha256_file(layout_path),
        "texture-plan": sha256_file(texture_ctx.output("texture-plan.jsonl")),
        "atlas": sha256_file(atlas_ctx.output("atlas.json")),
        "override": _sha_or_none(override_path),
    }
    tier = int(config.get("build.texture_tier"))
    params = {
        "tier": tier,
        "semantic_config": sha256_json(DEFAULT_CONFIG.to_dict()),
        "verify_resume_hashes": bool(config.get("build.verify_resume_hashes")),
        "min_free_gib": float(config.get("build.local_reserve_gib")),
    }
    ctx = engine.start(
        "textures",
        inputs=inputs,
        params=params,
        upstream={"texture-plan": texture_ctx.key, "atlas": atlas_ctx.key},
    )
    if not ctx.resumed:
        try:
            texture_total = _count_lines(texture_ctx.output("texture-plan.jsonl"))
            worker = BatchWorker(
                inventory_ctx.output("manifest.jsonl"),
                LayerLayout.from_plan(layout_path),
                ctx.output("staging"),
                ctx.directory,
                tier=tier,
                config=DEFAULT_CONFIG,
                overrides=overrides,
                resume=resume,
                verify_resume_hashes=bool(
                    config.get("build.verify_resume_hashes")
                ),
                min_free_bytes=int(
                    float(config.get("build.local_reserve_gib")) * GIB
                ),
                progress=_item_emitter(progress, "textures", texture_total),
                cancel=cancel,
            )
            summary = worker.run()
            errors = int(summary.get("errors", {}).get("count", 0) or 0)
            validation = int(
                summary.get("validation", {}).get("failure_count", 0) or 0
            )
            if errors or validation:
                raise BuildError(
                    "texture_staging_failed",
                    f"texture worker reported {errors} errors and "
                    f"{validation} validation failures",
                )
            ctx.complete(
                {
                    "worker_manifest": ctx.output("worker-manifest.jsonl"),
                    "batch_summary": ctx.output("batch-summary.json"),
                },
                warnings=[
                    f"texture worker staged {summary.get('coverage', {}).get('staged_rows', 0)} rows"
                ],
            )
        except Exception as exc:
            _stage_error(ctx, exc)
            if cancel is not None and cancel.is_set():
                raise BuildError(
                    "cancelled", "build cancelled", stage="textures"
                ) from exc
            if isinstance(exc, BuildError):
                raise
            raise BuildError("texture_staging_failed", str(exc)) from exc
    return read_json(ctx.output("batch-summary.json")), ctx


def _compatibility(config: ResolvedConfig) -> CompatibilityClearance:
    path = config.path("build.compatibility")
    if path is None:
        raise BuildError(
            "compatibility_clearance_missing",
            (
                "build.compatibility is not configured. A local build still "
                "needs an offline compatibility clearance artifact; the pipeline "
                "will not invent one."
            ),
        )
    if not path.is_file():
        raise BuildError(
            "compatibility_clearance_missing",
            f"compatibility clearance is missing: {path}",
        )
    try:
        return CompatibilityClearance.load(path)
    except (OSError, ValueError) as exc:
        raise BuildError("compatibility_clearance_invalid", str(exc)) from exc


def _extra_files(config: ResolvedConfig) -> list[tuple[str, str]]:
    extras: list[tuple[str, str]] = []
    for item in config.get("build.extra_files") or []:
        if "=" not in item:
            raise BuildError(
                "extra_file_invalid",
                f"build.extra_files entries must be TARGET=SOURCE: {item!r}",
            )
        target, source = item.split("=", 1)
        path = Path(source)
        if not path.is_file():
            raise BuildError(
                "extra_file_missing", f"extra file source is missing: {path}"
            )
        extras.append((target, str(path)))
    return extras


def _verify_assembly_payload(payload_root: Path, files: list[Any]) -> None:
    planned = {item.target_relative: item.bytes for item in files}
    actual: dict[str, int] = {}
    for path in payload_root.rglob("*"):
        if path.is_file():
            actual[path.relative_to(payload_root).as_posix()] = path.stat().st_size
    missing = sorted(set(planned) - set(actual))
    extra = sorted(set(actual) - set(planned))
    mismatch = sorted(
        key for key in set(planned) & set(actual) if planned[key] != actual[key]
    )
    if missing or extra or mismatch:
        raise BuildError(
            "assembly_payload_mismatch",
            (
                f"payload listing differs from the assembly plan: "
                f"{len(missing)} missing, {len(extra)} extra, "
                f"{len(mismatch)} size mismatch"
            ),
            (missing + extra + mismatch)[:20],
        )


def _run_assemble(
    engine: StageEngine,
    config: ResolvedConfig,
    out_root: Path,
    inventory_ctx: StageContext,
    mobile_ctx: StageContext,
    texture_ctx: StageContext,
    textures_ctx: StageContext,
    fail_after: int | None,
    resume: bool,
    *,
    progress: Callable[[dict[str, Any]], None] | None = None,
    cancel: threading.Event | None = None,
) -> tuple[dict[str, Any], StageContext]:
    profile = _load_profile(inventory_ctx.output("summary.json"))
    order = {
        "data_dirs": list(profile.data_dirs),
        "fallback_archives": list(profile.fallback_archives),
        "content": list(profile.content),
        "groundcover": list(profile.groundcover),
    }
    order_digest = sha256_json(order)
    layout_path = mobile_ctx.output("config-plan.json")
    compatibility = _compatibility(config)
    extras = _extra_files(config)
    inputs = {
        "manifest": sha256_file(inventory_ctx.output("manifest.jsonl")),
        "order": order_digest,
        "layout": sha256_file(layout_path),
        "texture_worker_manifest": sha256_file(
            textures_ctx.output("worker-manifest.jsonl")
        ),
        "texture_summary": sha256_file(textures_ctx.output("batch-summary.json")),
        "compatibility": sha256_file(config.path("build.compatibility")),
        "extra_files": sorted(
            {f"{target}={sha256_file(source)}" for target, source in extras}
        ),
    }
    params = {
        "budget_bytes": int(float(config.get("build.budget_gib")) * GIB),
        "reserve_bytes": int(float(config.get("build.reserve_gib")) * GIB),
        "local_reserve_bytes": int(float(config.get("build.local_reserve_gib")) * GIB),
        "verify_hashes": "none",
    }
    ctx = engine.start(
        "assemble",
        inputs=inputs,
        params=params,
        upstream={
            "inventory": inventory_ctx.key,
            "mobile-config": mobile_ctx.key,
            "textures": textures_ctx.key,
        },
    )
    if not ctx.resumed:
        try:
            if not resume:
                state = ctx.directory / "assembly-state.json"
                if state.is_file():
                    state.unlink()
                payload = ctx.output("payload")
                if payload.is_dir():
                    shutil.rmtree(payload)
            atomic_write_text(ctx.output("order.json"), canonical_json(order) + "\n")
            local_free = shutil.disk_usage(out_root).free
            policy = BudgetPolicy(
                target_min_bytes=0,
                target_max_bytes=params["budget_bytes"],
                reserve_bytes=params["local_reserve_bytes"],
                measured_free_bytes=local_free,
                measured_at=now_iso(),
            )
            request = PlanRequest(
                manifest_path=inventory_ctx.output("manifest.jsonl"),
                order_path=ctx.output("order.json"),
                device_serial="",
                layout_path=layout_path,
                policy=policy,
                target_filesystem=TargetFilesystem.unknown(),
                compatibility=compatibility,
                verify_hashes="none",
            )
            plan = build_packaging_plan(request)
            write_packaging_outputs(plan, ctx.directory)

            snapshot_dir = ctx.output("snapshot")
            snapshot_batch(
                textures_ctx.output("worker-manifest.jsonl"),
                textures_ctx.output("batch-summary.json"),
                snapshot_dir,
            )
            batch = load_batch(snapshot_dir / "worker-manifest.jsonl")
            summary = load_batch_summary(snapshot_dir / "batch-summary.json")
            assembly = build_assembly_plan(
                plan,
                batch,
                summary,
                staging_root=textures_ctx.output("staging"),
                extra_files=extras,
                budget_bytes=params["budget_bytes"],
                free_bytes=local_free,
                reserve_bytes=params["local_reserve_bytes"],
            )
            atomic_write_json(ctx.output("assembly-plan.json"), assembly.to_json())
            if assembly.blockers:
                codes = ", ".join(sorted({item["code"] for item in assembly.blockers}))
                raise BuildError(
                    "assembly_blocked",
                    f"assembly plan has blockers: {codes}",
                    [item["detail"] for item in assembly.blockers[:10]],
                )
            result = assemble_local(
                assembly,
                payload_root=ctx.output("payload"),
                results_dir=ctx.directory,
                apply=True,
                fail_after=fail_after,
                progress=_item_emitter(progress, "assemble", len(assembly.files)),
                cancel=cancel,
            )
            _verify_assembly_payload(ctx.output("payload"), assembly.files)
            ctx.complete(
                {
                    "payload_listing": ctx.output("final-manifest.jsonl"),
                    "assembly_summary": ctx.output("assembly-summary.json"),
                    "assembly_plan": ctx.output("assembly-plan.json"),
                    "packaging_plan": ctx.output("packaging-plan.json"),
                },
                warnings=list(result.get("warnings", [])),
                summary={
                    "files": result.get("files"),
                    "logical_bytes": result.get("logical_bytes"),
                    "copy_bytes": result.get("copy_bytes"),
                    "hardlink_bytes": result.get("hardlink_bytes"),
                },
            )
        except Exception as exc:
            _stage_error(ctx, exc)
            if cancel is not None and cancel.is_set():
                raise BuildError(
                    "cancelled", "build cancelled", stage="assemble"
                ) from exc
            if isinstance(exc, BuildError):
                raise
            if isinstance(exc, AssemblyRefused):
                raise BuildError("assembly_failed", str(exc)) from exc
            raise BuildError("assembly_failed", str(exc)) from exc
    return read_json(ctx.output("assembly-summary.json")), ctx


def _run_bundle(
    engine: StageEngine,
    config: ResolvedConfig,
    inventory_ctx: StageContext,
    mobile_ctx: StageContext,
    assemble_ctx: StageContext,
    warnings: list[str],
    limitations: list[str],
) -> tuple[dict[str, Any], StageContext]:
    config_plan = read_json(mobile_ctx.output("config-plan.json"))
    override = config_plan.get("override") or {}
    target_root = str(config.require("layout.target_root"))
    instructions: list[str] = []
    commandline = override.get("commandline_value")
    if isinstance(commandline, str) and commandline:
        instructions.append(f"Launcher command line: {commandline}")
    config_dir = override.get("config_dir")
    if isinstance(config_dir, str) and config_dir:
        instructions.append(f"Install the override config directory as: {config_dir}")
    inputs = {
        "assembly_manifest": sha256_file(assemble_ctx.output("final-manifest.jsonl")),
        "assembly_summary": sha256_file(assemble_ctx.output("assembly-summary.json")),
        "mobile_artifacts": sha256_file(mobile_ctx.output("artifacts.json")),
    }
    params = {
        "target_root": target_root,
        "config_files": True,
    }
    ctx = engine.start(
        "bundle",
        inputs=inputs,
        params=params,
        upstream={"assemble": assemble_ctx.key, "mobile-config": mobile_ctx.key},
    )
    if not ctx.resumed:
        try:
            manual = write_manual_bundle(
                ctx.directory,
                payload_root=assemble_ctx.output("payload"),
                target_root=target_root,
                assembly_manifest=assemble_ctx.output("final-manifest.jsonl"),
                config_dir=mobile_ctx.directory,
                game_root_instructions=instructions,
                warnings=warnings,
                limitations=limitations,
            )
            ctx.complete(
                {
                    "final_manifest": manual.final_manifest,
                    "manual_transfer": ctx.output("manual-transfer.json"),
                    "instructions": ctx.output("README.md"),
                },
                warnings=manual.warnings,
                limitations=manual.limitations,
                summary={
                    "payload_digest": manual.payload_digest,
                    "files": manual.files,
                    "bytes": manual.bytes,
                },
            )
        except Exception as exc:
            _stage_error(ctx, exc)
            raise BuildError("bundle_failed", str(exc)) from exc
    return read_json(ctx.output("manual-transfer.json")), ctx


def run_build(
    config: ResolvedConfig,
    *,
    through: str | None = None,
    resume: bool = True,
    fail_after: int | None = None,
    src_root: str | Path | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
    cancel: threading.Event | None = None,
) -> BuildResult:
    if through is not None and through not in STAGES:
        raise BuildError(
            "unknown_stage", f"unknown stage {through!r}; choose one of {STAGES}"
        )
    # One namespace owns every module the pipeline calls.  Hashing this root
    # covers inventory, textures, mobile-config, packaging and the pipeline
    # itself, so a code change invalidates downstream stages.  In a frozen
    # layout the same directory name carries the shipped ``.py`` data files.
    package_root = (
        Path(src_root)
        if src_root is not None
        else Path(__file__).resolve().parents[1]
    )
    if not python_sources(package_root):
        raise BuildError(
            "code_digest_unavailable",
            (
                f"no Python sources were found under {package_root}; a frozen "
                "build must ship the package sources as data, and the build "
                "refuses a constant empty code digest"
            ),
            [str(package_root)],
        )
    digest = code_digest(package_root)

    out_root = Path(str(config.require("output.staging"))).expanduser().resolve()
    repo = find_git_root(out_root)
    if repo is not None and repo in out_root.parents:
        raise BuildError(
            "output_inside_repository",
            f"output.staging {out_root} is inside the Git repository {repo}",
        )
    try:
        out_root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(out_root / "resolved-config.json", config.to_json())
    except OSError as exc:
        raise BuildError("output_unwritable", f"cannot use {out_root}: {exc}") from exc

    stage_count = STAGES.index(through) + 1 if through is not None else len(STAGES)

    def emit(event: dict[str, Any]) -> None:
        if progress is None:
            return
        try:
            progress(event)
        except Exception:
            pass

    def cancelled() -> bool:
        return cancel is not None and cancel.is_set()

    def enter(stage: str) -> None:
        if cancelled():
            raise BuildError("cancelled", "build cancelled", stage=stage)

    def tag(exc: BuildError, stage: str) -> None:
        if exc.stage is None:
            exc.stage = stage

    def finish(stage: str, ctx: StageContext) -> None:
        emit(
            {
                "event": "stage_finished",
                "stage": stage,
                "index": STAGES.index(stage),
                "stage_count": stage_count,
                "resumed": ctx.resumed,
            }
        )
        if cancelled():
            raise BuildError("cancelled", "build cancelled", stage=stage)

    engine = StageEngine(
        out_root,
        src_roots=[package_root],
        resume=resume,
        progress=emit,
        stage_order=STAGES,
        stage_count=stage_count,
        code_digest_override=digest,
    )
    result = BuildResult(out_root=out_root)
    warnings: list[str] = []
    limitations: list[str] = []

    def record(stage: str, ctx: StageContext, extra: dict[str, Any] | None = None) -> None:
        result.stages[stage] = {
            "key": ctx.key,
            "directory": str(ctx.directory),
            "resumed": ctx.resumed,
            **(extra or {}),
        }

    def snapshot() -> BuildResult:
        result.warnings = list(dict.fromkeys(warnings))
        result.limitations = list(dict.fromkeys(limitations))
        return result

    enter("inventory")
    try:
        inventory_summary, inventory_ctx = _run_inventory(engine, config)
        _verify_frozen_sources(inventory_ctx.output("source-stats.jsonl"))
    except BuildError as exc:
        tag(exc, "inventory")
        raise
    record("inventory", inventory_ctx)
    finish("inventory", inventory_ctx)
    if through == "inventory":
        return snapshot()

    enter("mobile-config")
    try:
        _, mobile_ctx = _run_mobile_config(
            engine, config, inventory_summary, inventory_ctx
        )
    except BuildError as exc:
        tag(exc, "mobile-config")
        raise
    record("mobile-config", mobile_ctx)
    limitations.extend(mobile_ctx.record.get("limitations", []))
    finish("mobile-config", mobile_ctx)
    if through == "mobile-config":
        return snapshot()

    enter("texture-plan")
    try:
        texture_rows, texture_ctx = _run_texture_plan(engine, config, inventory_ctx)
    except BuildError as exc:
        tag(exc, "texture-plan")
        raise
    record("texture-plan", texture_ctx)
    warnings.extend(texture_ctx.record.get("warnings", []))
    finish("texture-plan", texture_ctx)
    if through == "texture-plan":
        return snapshot()

    enter("atlas")
    try:
        atlas_result, atlas_ctx = _run_atlas(
            engine, config, texture_rows, texture_ctx
        )
    except BuildError as exc:
        tag(exc, "atlas")
        raise
    record("atlas", atlas_ctx, {"status": atlas_result.get("status")})
    limitations.extend(atlas_result.get("limitations", []))
    warnings.extend(atlas_result.get("warnings", []))
    finish("atlas", atlas_ctx)
    if through == "atlas":
        return snapshot()

    # The texture stage needs the config-plan path; pass it explicitly to avoid
    # coupling the pipeline to a private field in the inventory summary.
    enter("textures")
    try:
        _, textures_ctx = _run_textures(
            engine,
            config,
            inventory_ctx,
            mobile_ctx,
            texture_ctx,
            atlas_ctx,
            atlas_result,
            resume,
            progress=progress,
            cancel=cancel,
        )
    except BuildError as exc:
        tag(exc, "textures")
        raise
    record("textures", textures_ctx)
    finish("textures", textures_ctx)
    if through == "textures":
        return snapshot()

    enter("assemble")
    try:
        assembly_summary, assemble_ctx = _run_assemble(
            engine,
            config,
            out_root,
            inventory_ctx,
            mobile_ctx,
            texture_ctx,
            textures_ctx,
            fail_after,
            resume,
            progress=progress,
            cancel=cancel,
        )
    except BuildError as exc:
        tag(exc, "assemble")
        raise
    record("assemble", assemble_ctx)
    result.deployment_blockers = list(
        assembly_summary.get("deployment_blockers") or []
    )
    warnings.extend(assembly_summary.get("warnings", []))
    finish("assemble", assemble_ctx)
    if through == "assemble":
        result.payload_root = assemble_ctx.output("payload")
        return snapshot()

    enter("bundle")
    try:
        manual, bundle_ctx = _run_bundle(
            engine,
            config,
            inventory_ctx,
            mobile_ctx,
            assemble_ctx,
            warnings,
            limitations,
        )
    except BuildError as exc:
        tag(exc, "bundle")
        raise
    record("bundle", bundle_ctx)
    finish("bundle", bundle_ctx)
    result.bundle_dir = bundle_ctx.directory
    result.payload_root = Path(str(manual["payload_root"]))
    result.final_manifest = Path(str(manual["final_manifest"]))
    result.payload_digest = str(manual["payload_digest"])
    result.files = int(manual["files"])
    result.bytes = int(manual["bytes"])
    return snapshot()
