"""Explicit transfer of an assembled bundle through the real ADB backend.

The build never imports or calls this module.  Deployment is a separate,
opt-in action.  The bundle's final manifest is the only file list; the bundle's
config plan supplies the remote config directory and the exact config files.

``run_deploy`` owns discovery, explicit serial selection, identity checks,
journaling, bounded batches, verification levels and finalization.  This module
only resolves bundle paths and adapts the root CLI to ``DeploySettings``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .util import read_json
from ..packaging.adb import AdbError
from ..packaging.deploy import (
    DeployReport,
    DeploySettings,
    run_deploy,
)
from ..packaging.devices import DeviceError
from ..packaging.transferplan import (
    AuxiliaryFile,
    PlanRefused,
    TransferEntry,
    TransferPlan,
    load_auxiliary_files,
    load_transfer_plan,
)
from ..packaging.transport import TransferRefused, TransportError
from ..paths import is_launcher_owned_config_path, posix_paths_overlap

CONFIG_PLAN = "config-plan.json"
MANUAL_TRANSFER = "manual-transfer.json"
FINAL_MANIFEST = "final-manifest.jsonl"


class DeployError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass
class DeployPlan:
    bundle_dir: Path
    payload_root: Path
    target_root: str
    game_root: str
    final_manifest: Path
    transfer: TransferPlan
    config_root: str | None = None
    config_files: list[AuxiliaryFile] = field(default_factory=list)

    @property
    def files(self) -> list[TransferEntry]:
        return self.transfer.entries

    @property
    def bytes(self) -> int:
        return self.transfer.total_bytes

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "deploy-plan-1",
            "bundle_dir": str(self.bundle_dir),
            "payload_root": str(self.payload_root),
            "target_root": self.target_root,
            "game_root": self.game_root,
            "final_manifest": str(self.final_manifest),
            "payload_digest": self.transfer.payload_digest,
            "plan_digest": self.transfer.plan_digest,
            "files": len(self.files),
            "bytes": self.bytes,
            "config_root": self.config_root,
            "config_files": [
                {"local_path": str(item.local_path), "remote_path": item.remote_path}
                for item in self.config_files
            ],
            "transfer_performed": False,
            "runtime_verified": False,
        }


def _bundle_file(bundle: Path, value: Any, fallback: str) -> Path:
    path = Path(str(value)) if value else bundle / fallback
    if not path.is_absolute():
        path = bundle / path
    return path


def _load_config_files(
    bundle: Path,
) -> tuple[str | None, list[AuxiliaryFile]]:
    """Read the build's config plan and bind config files to its remote root."""
    plan_path = bundle / "config" / CONFIG_PLAN
    if not plan_path.is_file():
        return None, []
    try:
        document = read_json(plan_path)
    except (OSError, ValueError) as exc:
        raise DeployError("config_plan_invalid", str(exc)) from exc
    override = document.get("override") if isinstance(document, dict) else None
    if not isinstance(override, dict):
        return None, []
    config_dir = override.get("config_dir")
    if not isinstance(config_dir, str) or not config_dir:
        return None, []

    specs: list[dict[str, str]] = []
    override_file = bundle / "config" / "openmw-user-override.cfg"
    if override_file.is_file():
        specs.append(
            {
                "local_path": str(override_file),
                "remote_path": f"{config_dir}/openmw.cfg",
                "role": "override",
            }
        )
    settings = bundle / "config" / "settings.cfg"
    if settings.is_file():
        specs.append(
            {
                "local_path": str(settings),
                "remote_path": f"{config_dir}/settings.cfg",
                "role": "settings",
            }
        )
    if not specs:
        return config_dir, []
    try:
        files = load_auxiliary_files(specs, config_root=config_dir)
    except PlanRefused as exc:
        raise DeployError(exc.code, str(exc)) from exc
    return config_dir, files


def plan_deploy(bundle_dir: str | Path) -> DeployPlan:
    """Resolve bundle paths and verify the local payload without a device."""
    bundle = Path(bundle_dir)
    manual_path = bundle / MANUAL_TRANSFER
    if not manual_path.is_file():
        raise DeployError("bundle_missing", f"no {MANUAL_TRANSFER} in {bundle}")
    try:
        manual = read_json(manual_path)
    except (OSError, ValueError) as exc:
        raise DeployError("bundle_invalid", str(exc)) from exc
    if not isinstance(manual, dict):
        raise DeployError("bundle_invalid", f"{manual_path} is not an object")

    payload_root = _bundle_file(bundle, manual.get("payload_root"), "payload")
    if not payload_root.is_dir():
        raise DeployError("payload_missing", f"payload root is missing: {payload_root}")
    manifest = _bundle_file(bundle, manual.get("final_manifest"), FINAL_MANIFEST)
    if not manifest.is_file():
        raise DeployError("bundle_missing", f"final manifest is missing: {manifest}")

    target_root = str(manual.get("target_root") or "")
    if not target_root.startswith("/"):
        raise DeployError(
            "target_root_missing",
            f"bundle target root is not an absolute device path: {target_root!r}",
        )
    parent = target_root.rstrip("/").rsplit("/", 1)[0]
    if not parent or parent == "/":
        raise DeployError(
            "game_root_invalid",
            f"target root {target_root!r} has no scoped parent game root",
        )

    try:
        transfer = load_transfer_plan(manifest, payload_root)
    except PlanRefused as exc:
        raise DeployError(exc.code, str(exc)) from exc
    config_root, config_files = _load_config_files(bundle)
    if config_root is not None and is_launcher_owned_config_path(config_root):
        raise DeployError(
            "config_root_launcher_owned",
            (
                f"config directory {config_root!r} is the launcher's own user "
                "config location; regenerate the bundle with a tool-owned "
                "sibling config directory"
            ),
        )
    if config_root is not None and posix_paths_overlap(
        target_root.rstrip("/"), config_root
    ):
        raise DeployError(
            "config_target_overlap",
            (
                f"config directory {config_root!r} overlaps the target root "
                f"{target_root.rstrip('/')!r}; the config directory must be a "
                "separate tool-owned sibling"
            ),
        )
    return DeployPlan(
        bundle_dir=bundle,
        payload_root=payload_root,
        target_root=target_root.rstrip("/"),
        game_root=parent,
        final_manifest=manifest,
        transfer=transfer,
        config_root=config_root,
        config_files=config_files,
    )


def deploy_bundle(
    bundle_dir: str | Path,
    *,
    serial: str | None,
    adb_command: str | Sequence[str] = "adb",
    verification: str = "sizes",
    reserve_bytes: int = 0,
    replace_recognized: bool = False,
    transport: str | None = None,
    dry_run: bool = False,
    verify_only: bool = False,
    game_root: str | None = None,
    progress: Callable[[Any], None] | None = None,
    confirm: Callable[[str], bool] | None = None,
    env: Mapping[str, str] | None = None,
    files_per_batch: int = 256,
    bytes_per_batch: int = 64 * 1024 * 1024,
    wsa_test_identity: bool = False,
) -> DeployReport:
    """Run the real deploy backend with the bundle as the only file list."""
    plan = plan_deploy(bundle_dir)
    if not serial:
        raise DeployError(
            "device_serial_missing",
            "deploy requires an explicit serial or ip:port; there is no default device",
        )
    if verification not in ("sizes", "full"):
        raise DeployError("verification_level", f"unknown level {verification!r}")
    if transport is not None and transport not in ("usb", "wireless"):
        raise DeployError("transport_invalid", f"unknown transport {transport!r}")
    if isinstance(adb_command, str):
        adb = (adb_command,)
    else:
        adb = tuple(adb_command)
    if not adb or not all(adb):
        raise DeployError("adb_missing", "an explicit adb command is required")
    settings = DeploySettings(
        final_manifest=plan.final_manifest,
        payload_root=plan.payload_root,
        game_root=game_root or plan.game_root,
        target_root=plan.target_root,
        serial=serial,
        artifact_root=plan.bundle_dir,
        adb_command=adb,
        verification=verification,
        reserve_bytes=max(int(reserve_bytes), 0),
        replace_recognized=replace_recognized,
        expected_transport=transport,
        config_root=plan.config_root,
        config_files=plan.config_files,
        dry_run=dry_run,
        verify_only=verify_only,
        files_per_batch=files_per_batch,
        bytes_per_batch=bytes_per_batch,
        progress=progress,
        confirm=confirm,
        env=dict(env) if env is not None else None,
        wsa_test_identity=wsa_test_identity,
    )
    try:
        return run_deploy(settings)
    except (TransferRefused, TransportError, PlanRefused, DeviceError, AdbError) as exc:
        raise DeployError(getattr(exc, "code", "transfer_refused"), str(exc)) from exc
