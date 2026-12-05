"""Explicit transfer interface for an already assembled bundle.

The build never imports or calls this module.  Deployment is a separate,
opt-in action.  The real ADB backend is owned by the transfer workstream; this
module only prepares the manifest-backed file list and calls whatever transport
object the caller supplies (or the current mock factory, which fails closed
when no mock root is configured).

A missing backend is reported as a dependency error, never as a successful
transfer.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.transport import (
    MockAdbTransport,
    ResumableTransfer,
    TransferFile,
    TransferRefused,
    open_transport,
)

from .util import read_json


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
    final_manifest: Path
    files: list[TransferFile]
    bytes: int

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "deploy-plan-1",
            "bundle_dir": str(self.bundle_dir),
            "payload_root": str(self.payload_root),
            "target_root": self.target_root,
            "final_manifest": str(self.final_manifest),
            "files": len(self.files),
            "bytes": self.bytes,
            "transfer_performed": False,
        }


def _load_bundle(bundle_dir: str | Path) -> tuple[dict[str, Any], list[TransferFile], Path]:
    bundle = Path(bundle_dir)
    manual_path = bundle / "manual-transfer.json"
    manifest_path = bundle / "final-manifest.jsonl"
    if not manual_path.is_file():
        raise DeployError("bundle_missing", f"no manual-transfer.json in {bundle}")
    if not manifest_path.is_file():
        raise DeployError("bundle_missing", f"no final-manifest.jsonl in {bundle}")
    manual = read_json(manual_path)
    payload_root = Path(str(manual.get("payload_root", "")))
    if not payload_root.is_dir():
        raise DeployError("payload_missing", f"payload root is missing: {payload_root}")
    files: list[TransferFile] = []
    with manifest_path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            import json

            row = json.loads(line)
            relative = str(row["target_relative"])
            local = payload_root / Path(relative)
            if not local.is_file():
                raise DeployError("payload_missing", f"manifest file is missing: {local}")
            size = local.stat().st_size
            if size != int(row["bytes"]):
                raise DeployError(
                    "payload_size_mismatch",
                    f"{relative}: local size {size} != manifest {row['bytes']}",
                )
            digest = str(row["sha256"])
            if len(digest) != 64:
                raise DeployError(
                    "manifest_hash_missing", f"{relative}: final manifest has no sha256"
                )
            files.append(
                TransferFile(
                    local_path=local,
                    remote_relative=relative,
                    size=size,
                    sha256=digest,
                )
            )
    return manual, files, payload_root


def plan_deploy(bundle_dir: str | Path) -> DeployPlan:
    manual, files, payload_root = _load_bundle(bundle_dir)
    target_root = str(manual.get("target_root", ""))
    if not target_root:
        raise DeployError("target_root_missing", "bundle has no target root")
    return DeployPlan(
        bundle_dir=Path(bundle_dir),
        payload_root=payload_root,
        target_root=target_root,
        final_manifest=Path(bundle_dir) / "final-manifest.jsonl",
        files=files,
        bytes=sum(item.size for item in files),
    )


def deploy_bundle(
    bundle_dir: str | Path,
    *,
    transport: MockAdbTransport | Any | None = None,
    serial: str | None = None,
    mock_root: str | Path | None = None,
    capacity_bytes: int | None = None,
    reserve_bytes: int = 0,
    chunk_size: int = 65536,
) -> dict[str, Any]:
    """Push a bundle through an explicit transport.

    ``transport`` is the integration point for the real backend.  Without one,
    the current mock factory is used; it refuses when ``mock_root`` is unset.
    """

    plan = plan_deploy(bundle_dir)
    if transport is None:
        if not serial:
            raise DeployError(
                "device_serial_missing",
                "an explicit device serial or transport is required",
            )
        try:
            transport = open_transport(
                serial, mock_root=mock_root, capacity_bytes=capacity_bytes
            )
        except TransferRefused as exc:
            raise DeployError("transfer_backend_unavailable", str(exc)) from exc

    journal = Path(bundle_dir) / "transfer" / "journal.json"
    try:
        resumable = ResumableTransfer(
            transport,
            journal,
            plan.target_root,
            game_root=plan.target_root,
            chunk_size=chunk_size,
            reserve_bytes=reserve_bytes,
        )
        result = resumable.push(plan.files)
    except TransferRefused as exc:
        raise DeployError("transfer_refused", str(exc)) from exc
    return {
        "schema": "deploy-result-1",
        "bundle_dir": str(plan.bundle_dir),
        "target_root": plan.target_root,
        "files": len(plan.files),
        "bytes": plan.bytes,
        "completed": len(result.completed),
        "skipped": len(result.skipped),
        "journal": result.journal_path,
        "transfer_verified": False,
        "runtime_verified": False,
        "note": (
            "transfer completion is not verification; size coverage and "
            "runtime success must be recorded separately"
        ),
    }
