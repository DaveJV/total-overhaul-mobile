"""Read-only input preflight for the beta wizard and CLI.

``preflight`` inspects a :class:`ResolvedConfig` and reports what would block a
build.  It is additive: alpha commands never call it, it runs no stage and it
writes nothing.  Every failing check uses an existing ``BuildError`` code
string, so the beta error catalog needs no preflight-specific entries.

The compatibility-staleness check is shared with W1b: when
``compatibility.clearance`` publishes ``resolve_source_model`` or
``source_config_sha256``, this module uses them; until that module lands it
falls back to the same derivation ``pipeline.build._source_parameters`` uses.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from total_overhaul_mobile.inventory.config import load_profile
from total_overhaul_mobile.packaging.budget import GIB
from total_overhaul_mobile.packaging.gates import CompatibilityClearance

from .atlas import AtlasDependencyError, verify_encoder
from .build import BuildError
from .config import ResolvedConfig
from .util import find_git_root, sha256_file

Progress = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class PreflightCheck:
    check: str
    ok: bool
    code: str
    detail: str


@dataclass(frozen=True)
class PreflightResult:
    ok: bool
    checks: tuple[PreflightCheck, ...]
    warnings: tuple[str, ...]


class _CheckFailed(RuntimeError):
    def __init__(self, check: str, code: str, detail: str) -> None:
        super().__init__(detail)
        self.check = check
        self.code = code
        self.detail = detail


def _clearance_module() -> Any:
    """Return W1b's clearance module when it exists; never import it eagerly."""

    try:
        from total_overhaul_mobile.compatibility import clearance
    except ImportError:
        return None
    return clearance


def _existing_ancestor(path: Path) -> Path:
    candidate = path
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent
    return candidate


def _source_paths(
    config: ResolvedConfig,
) -> tuple[Path, Path, Path | None, Path | None]:
    """Derive config_dir/config_file/base/settings exactly as the build does."""

    source = config.path("source.config")
    if source is None:
        raise _CheckFailed(
            "source_config", "source_config_missing", "source.config is not configured"
        )
    source = source.expanduser()
    if source.is_dir():
        config_dir = source
        config_file = config_dir / "openmw.cfg"
        if not config_file.is_file():
            raise _CheckFailed(
                "source_config",
                "source_config_missing",
                f"openmw.cfg is missing: {config_file}",
            )
    else:
        config_file = source
        if not config_file.is_file():
            raise _CheckFailed(
                "source_config",
                "source_config_missing",
                f"source configuration is missing: {source}",
            )
        if config_file.name.lower() != "openmw.cfg":
            raise _CheckFailed(
                "source_config",
                "source_config_invalid",
                (
                    "source.config must be an openmw.cfg file or its directory, "
                    f"found {config_file.name!r}"
                ),
            )
        config_dir = config_file.parent
    base_config = config.path("source.base_config")
    if base_config is not None:
        base_config = base_config.expanduser()
        if not base_config.is_file():
            raise _CheckFailed(
                "source_config",
                "source_base_config_missing",
                f"base config is missing: {base_config}",
            )
    settings = config.path("source.settings")
    if settings is not None:
        settings = settings.expanduser()
        if not settings.is_file():
            raise _CheckFailed(
                "source_config",
                "source_settings_missing",
                f"settings.cfg is missing: {settings}",
            )
    return config_dir, config_file, base_config, settings


def _load_source_model(
    config: ResolvedConfig, config_dir: Path, base_config: Path | None
) -> Any:
    module = _clearance_module()
    resolver = getattr(module, "resolve_source_model", None) if module else None
    if resolver is not None:
        return resolver(config)
    return load_profile(config_dir, base_config=base_config)


def _source_config_sha256(
    config: ResolvedConfig,
    config_dir: Path,
    base_config: Path | None,
) -> str | None:
    """Digest the ordered config chain from file content only.

    The fallback encoding is ``sha256`` over one line per file digest, base
    config first.  W1b's published helper wins when it exists so the GUI's
    staleness test and ``tom audit`` share one computation.
    """

    module = _clearance_module()
    helper = getattr(module, "source_config_sha256", None) if module else None
    if helper is not None:
        try:
            return str(helper(config))
        except Exception:
            return None
    chain: list[Path] = []
    if base_config is not None:
        chain.append(base_config)
    chain.append(config_dir / "openmw.cfg")
    effective_settings = config_dir / "settings.cfg"
    if effective_settings.is_file():
        chain.append(effective_settings)
    configured = config.path("source.settings")
    if configured is not None and configured != effective_settings:
        chain.append(configured.expanduser())
    try:
        digests = [sha256_file(path) for path in chain]
    except OSError:
        return None
    return hashlib.sha256("\n".join(digests).encode("ascii")).hexdigest()


def _inside_source_trees(
    staging: Path,
    config: ResolvedConfig,
    config_dir: Path,
    base_config: Path | None,
    model: Any,
) -> Path | None:
    trees: list[Path] = [config_dir]
    if base_config is not None:
        trees.append(base_config.parent)
    mod_root = config.path("source.mod_root")
    if mod_root is not None:
        trees.append(mod_root)
    if model is not None:
        trees.extend(Path(str(item)) for item in getattr(model, "data_dirs", ()) or ())
        data_local = getattr(model, "data_local", "")
        if data_local:
            trees.append(Path(str(data_local)))
    resolved = staging.resolve()
    for tree in trees:
        try:
            candidate = Path(tree).expanduser().resolve()
        except OSError:
            continue
        if resolved == candidate or candidate in resolved.parents:
            return candidate
    return None


def preflight(
    config: ResolvedConfig,
    *,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> PreflightResult:
    """Check a resolved configuration without running or writing anything."""

    # ``progress`` is accepted for signature parity with the other jobs.  No
    # event shape is documented for preflight, so none is invented here.
    _ = progress
    checks: list[PreflightCheck] = []
    warnings: list[str] = []
    model: Any = None
    config_dir: Path | None = None
    base_config: Path | None = None

    def stop() -> None:
        if cancel is not None and cancel.is_set():
            raise BuildError("cancelled", "preflight cancelled")

    stop()
    try:
        config_dir, config_file, base_config, _settings = _source_paths(config)
        try:
            model = _load_source_model(config, config_dir, base_config)
        except Exception as exc:
            raise _CheckFailed("source_config", "source_config_invalid", str(exc)) from exc
        checks.append(
            PreflightCheck("source_config", True, "", f"parsed {config_file}")
        )
    except _CheckFailed as exc:
        checks.append(PreflightCheck(exc.check, False, exc.code, exc.detail))

    stop()
    clearance_path = config.path("build.compatibility")
    if clearance_path is None:
        checks.append(
            PreflightCheck(
                "compatibility_clearance",
                False,
                "compatibility_clearance_missing",
                "build.compatibility is not configured",
            )
        )
    elif not clearance_path.is_file():
        checks.append(
            PreflightCheck(
                "compatibility_clearance",
                False,
                "compatibility_clearance_missing",
                f"compatibility clearance is missing: {clearance_path}",
            )
        )
    else:
        try:
            CompatibilityClearance.load(clearance_path)
            document = json.loads(clearance_path.read_text(encoding="utf-8"))
        except Exception as exc:
            checks.append(
                PreflightCheck(
                    "compatibility_clearance",
                    False,
                    "compatibility_clearance_invalid",
                    str(exc),
                )
            )
        else:
            recorded = (
                document.get("source_config_sha256")
                if isinstance(document, dict)
                else None
            )
            expected = (
                _source_config_sha256(config, config_dir, base_config)
                if config_dir is not None
                else None
            )
            if not recorded:
                warnings.append(
                    "compatibility clearance has no source_config_sha256; "
                    "provenance unknown and staleness was not checked"
                )
                checks.append(
                    PreflightCheck(
                        "compatibility_clearance",
                        True,
                        "",
                        f"loaded {clearance_path.name} without a config digest",
                    )
                )
            elif expected is None:
                warnings.append(
                    "the current config digest could not be computed; clearance "
                    "staleness was not checked"
                )
                checks.append(
                    PreflightCheck(
                        "compatibility_clearance",
                        True,
                        "",
                        f"loaded {clearance_path.name}; staleness unverified",
                    )
                )
            elif str(recorded) != expected:
                checks.append(
                    PreflightCheck(
                        "compatibility_clearance",
                        False,
                        "compatibility_clearance_invalid",
                        (
                            "the clearance source_config_sha256 is stale for the "
                            "current config; re-run tom audit and update "
                            "build.compatibility"
                        ),
                    )
                )
            else:
                checks.append(
                    PreflightCheck(
                        "compatibility_clearance",
                        True,
                        "",
                        f"loaded {clearance_path.name}; config digest current",
                    )
                )

    stop()
    staging = config.path("output.staging")
    free_bytes: int | None = None
    if staging is None:
        checks.append(
            PreflightCheck(
                "output_staging",
                False,
                "output_unwritable",
                "output.staging is not configured",
            )
        )
    else:
        staging = staging.expanduser()
        failure: tuple[str, str] | None = None
        if staging.exists() and not staging.is_dir():
            failure = ("output_unwritable", f"output.staging is not a directory: {staging}")
        else:
            resolved = staging.resolve()
            repo = find_git_root(staging)
            if repo is not None and (resolved == repo or repo in resolved.parents):
                failure = (
                    "output_inside_repository",
                    f"output.staging {staging} is inside the Git repository {repo}",
                )
            else:
                inside = (
                    _inside_source_trees(
                        staging, config, config_dir, base_config, model
                    )
                    if config_dir is not None
                    else None
                )
                if inside is not None:
                    failure = (
                        "output_unwritable",
                        (
                            f"output.staging {staging} is inside the read-only "
                            f"source tree {inside}; choose a staging folder "
                            "outside the game and mod trees"
                        ),
                    )
                else:
                    ancestor = _existing_ancestor(staging)
                    if not os.access(ancestor, os.W_OK):
                        failure = (
                            "output_unwritable",
                            f"output.staging is not writable: {staging}",
                        )
                    else:
                        try:
                            free_bytes = shutil.disk_usage(ancestor).free
                        except OSError as exc:
                            failure = (
                                "output_unwritable",
                                f"cannot measure free space for {staging}: {exc}",
                            )
        if failure is not None:
            checks.append(
                PreflightCheck("output_staging", False, failure[0], failure[1])
            )
        else:
            checks.append(
                PreflightCheck("output_staging", True, "", f"writable {staging}")
            )

    stop()
    if free_bytes is None:
        checks.append(
            PreflightCheck(
                "free_space",
                False,
                "output_unwritable",
                "free space could not be measured for the staging folder",
            )
        )
    else:
        budget = float(config.get("build.budget_gib") or 0.0)
        reserve = float(config.get("build.local_reserve_gib") or 0.0)
        required = int((budget + reserve) * GIB)
        if free_bytes < required:
            checks.append(
                PreflightCheck(
                    "free_space",
                    False,
                    "insufficient_free_space",
                    (
                        f"staging volume has {free_bytes} free bytes; "
                        f"budget plus reserve requires {required} bytes"
                    ),
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    "free_space",
                    True,
                    "",
                    f"{free_bytes} free, {required} required",
                )
            )

    stop()
    policy = str(config.get("build.atlas_policy"))
    encoder = config.path("build.encoder")
    if encoder is None:
        if policy == "pinned-required":
            checks.append(
                PreflightCheck(
                    "atlas_encoder",
                    False,
                    "atlas_encoder_missing",
                    (
                        "atlas_policy pinned-required needs the pinned texconv; "
                        "set build.encoder to the user-owned binary"
                    ),
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    "atlas_encoder",
                    True,
                    "",
                    f"not required for atlas_policy {policy}",
                )
            )
    else:
        try:
            info = verify_encoder(encoder)
        except AtlasDependencyError as exc:
            checks.append(
                PreflightCheck("atlas_encoder", False, exc.code, exc.detail)
            )
        else:
            checks.append(
                PreflightCheck(
                    "atlas_encoder",
                    True,
                    "",
                    f"{info['name']} {info['version']} {info['sha256'][:12]}",
                )
            )

    stop()
    return PreflightResult(
        ok=all(check.ok for check in checks),
        checks=tuple(checks),
        warnings=tuple(warnings),
    )
