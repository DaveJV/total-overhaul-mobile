"""Resumable, manifest-backed deployment over explicit ADB routes.

Deployment is file-granular because ``adb push`` cannot resume at a byte
offset.  Batches move ``planned -> pushed -> verified`` in a journal keyed by
the payload digest, the selected target and the device identity digest.  On
resume the identity, marker and fresh free space are re-checked; every file in
a batch that is not ``verified`` is deleted from the owned target and pushed
again.  A same-size file is never trusted without a verified journal entry.

Verification levels:

* ``sizes`` (default): adb exit status, exact path coverage and exact sizes
  against the final manifest; missing, extra or size-mismatched files block
  finalization.
* ``full`` (opt-in): device ``sha256sum`` in bounded batches compared with the
  manifest hashes.  No local re-hash is performed.

Critical files (config, launcher files and the install marker) are hash-verified
at every level.  Transfer completion, verification level and runtime success
are reported as three separate fields.

Interrupted marker writes and confirmed replacements are resumed from a durable
journal claim.  A temp marker is never adopted by filename alone: its schema,
payload, target and identity must match the local journal.  A confirmed
replacement keeps the target marker in a ``replacing`` state until the new
payload is complete.

This module never selects a device silently, never switches routes, never
enables debugging, never deletes outside the owned install target and never
touches saves.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import sys
import threading
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .adb import (
    AdbError,
    AdbInfo,
    AdbRunner,
    host_argv_length,
    collect_adb_info,
    require_minimum_version,
)
from .devices import (
    DeviceError,
    DeviceIdentity,
    DeviceRow,
    STATE_DEVICE,
    WSA_TEST_ENDPOINT,
    device_identity,
    discover,
    identity_duplicates,
    require_single_route,
    select,
)
from .transferplan import (
    AuxiliaryFile,
    PlanRefused,
    TransferPlan,
    load_auxiliary_files,
    load_transfer_plan,
)
from .transport import (
    Transport,
    TransportError,
    TransferRefused,
    validate_absolute_root,
    validate_target_under_game_root,
)
from ..paths import is_launcher_owned_config_path, posix_paths_overlap

JOURNAL_SCHEMA = "transfer-journal-1"
MARKER_NAME = ".tom-install.json"
MARKER_SCHEMA = "tom-install-1"
MARKER_TEMP_SUFFIX = ".tom-part"
CONFIG_MARKER_NAME = ".tom-config.json"
CONFIG_MARKER_SCHEMA = "tom-config-1"
CLAIM_SCHEMA = "tom-claim-1"
CONFIG_REPLACEMENT_SCHEMA = "tom-config-replacement-1"
REPORT_SCHEMA = "deploy-report-1"
VERIFICATION_LEVELS = ("sizes", "full")
BATCH_FILES = 256
BATCH_BYTES = 64 * 1024 * 1024
FREE_SPACE_EVERY = 10


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _backup_stamp(journal: dict[str, Any]) -> str:
    """A stable directory stamp for backup files from one replacement."""

    record = journal.get("config_replacement")
    value = record.get("confirmed_at") if isinstance(record, dict) else None
    if not isinstance(value, str):
        value = _now()
    cleaned = "".join(char for char in value if char.isalnum())
    return cleaned[:20] or "backup"


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


# ---------------------------------------------------------------------------
# install marker


@dataclass(frozen=True)
class InstallMarker:
    install_id: str
    payload_digest: str
    identity_digest: str
    state: str
    created_at: str
    updated_at: str

    def to_json(self) -> dict[str, str]:
        return {
            "schema": MARKER_SCHEMA,
            "install_id": self.install_id,
            "payload_digest": self.payload_digest,
            "identity_digest": self.identity_digest,
            "state": self.state,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def to_bytes(self) -> bytes:
        text = json.dumps(
            self.to_json(), ensure_ascii=False, indent=2, sort_keys=True
        )
        return (text + "\n").encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes) -> "InstallMarker":
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TransferRefused(
                "target_marker_invalid", f"install marker is not valid JSON: {exc}"
            ) from exc
        if not isinstance(payload, dict) or payload.get("schema") != MARKER_SCHEMA:
            raise TransferRefused(
                "target_marker_invalid", "install marker has an unexpected schema"
            )
        required = (
            "install_id",
            "payload_digest",
            "identity_digest",
            "state",
            "created_at",
            "updated_at",
        )
        missing = [name for name in required if not isinstance(payload.get(name), str)]
        if missing:
            raise TransferRefused(
                "target_marker_invalid",
                "install marker is missing " + ", ".join(missing),
            )
        if payload["state"] not in {"incomplete", "complete", "replacing"}:
            raise TransferRefused(
                "target_marker_invalid", "install marker has an unknown state"
            )
        for name in ("payload_digest", "identity_digest"):
            value = payload[name]
            if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise TransferRefused(
                    "target_marker_invalid", f"install marker {name} is malformed"
                )
        return cls(
            install_id=payload["install_id"],
            payload_digest=payload["payload_digest"],
            identity_digest=payload["identity_digest"],
            state=payload["state"],
            created_at=payload["created_at"],
            updated_at=payload["updated_at"],
        )


@dataclass(frozen=True)
class ConfigMarker:
    """Ownership marker for the tool-owned config directory.

    The config directory lives outside the payload target, so the target install
    marker cannot claim it.  A pre-existing non-empty config directory without
    this marker is never written to.
    """

    payload_digest: str
    identity_digest: str
    state: str
    created_at: str
    updated_at: str

    def to_json(self) -> dict[str, str]:
        return {
            "schema": CONFIG_MARKER_SCHEMA,
            "payload_digest": self.payload_digest,
            "identity_digest": self.identity_digest,
            "state": self.state,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    def to_bytes(self) -> bytes:
        text = json.dumps(
            self.to_json(), ensure_ascii=False, indent=2, sort_keys=True
        )
        return (text + "\n").encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes) -> "ConfigMarker":
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TransferRefused(
                "config_marker_invalid",
                f"config marker is not valid JSON: {exc}",
            ) from exc
        if not isinstance(payload, dict) or payload.get("schema") != CONFIG_MARKER_SCHEMA:
            raise TransferRefused(
                "config_marker_invalid", "config marker has an unexpected schema"
            )
        required = (
            "payload_digest",
            "identity_digest",
            "state",
            "created_at",
            "updated_at",
        )
        missing = [name for name in required if not isinstance(payload.get(name), str)]
        if missing:
            raise TransferRefused(
                "config_marker_invalid",
                "config marker is missing " + ", ".join(missing),
            )
        if payload["state"] not in {"incomplete", "complete"}:
            raise TransferRefused(
                "config_marker_invalid", "config marker has an unknown state"
            )
        for name in ("payload_digest", "identity_digest"):
            value = payload[name]
            if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise TransferRefused(
                    "config_marker_invalid", f"config marker {name} is malformed"
                )
        return cls(
            payload_digest=payload["payload_digest"],
            identity_digest=payload["identity_digest"],
            state=payload["state"],
            created_at=payload["created_at"],
            updated_at=payload["updated_at"],
        )


# ---------------------------------------------------------------------------
# journal


def journal_path(
    artifact_root: str | Path,
    *,
    payload_digest: str,
    target: str,
    identity_digest: str,
) -> Path:
    key = _sha256_bytes(
        f"{payload_digest}|{target}|{identity_digest}".encode("utf-8")
    )[:16]
    return Path(artifact_root) / "transfer" / key / "journal.json"


def _new_journal(
    *, plan: TransferPlan, target: str, identity: DeviceIdentity, verification: str
) -> dict[str, Any]:
    return {
        "schema": JOURNAL_SCHEMA,
        "payload_digest": plan.payload_digest,
        "plan_digest": plan.plan_digest,
        "target": target,
        "identity": identity.to_json(),
        "verification": verification,
        "created_at": _now(),
        "updated_at": _now(),
        "batches": {},
    }


def _load_journal(
    path: Path,
    *,
    plan: TransferPlan,
    target: str,
    identity: DeviceIdentity,
    verification: str,
) -> tuple[dict[str, Any], str | None]:
    if not path.is_file():
        return _new_journal(
            plan=plan, target=target, identity=identity, verification=verification
        ), None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _new_journal(
            plan=plan, target=target, identity=identity, verification=verification
        ), "journal_unreadable"
    if not isinstance(payload, dict) or payload.get("schema") != JOURNAL_SCHEMA:
        return _new_journal(
            plan=plan, target=target, identity=identity, verification=verification
        ), "journal_schema_mismatch"
    expected = {
        "payload_digest": plan.payload_digest,
        "plan_digest": plan.plan_digest,
        "target": target,
        "identity_digest": identity.digest,
    }
    actual = {
        "payload_digest": payload.get("payload_digest"),
        "plan_digest": payload.get("plan_digest"),
        "target": payload.get("target"),
        "identity_digest": (payload.get("identity") or {}).get("digest")
        if isinstance(payload.get("identity"), dict)
        else None,
    }
    if any(actual[key] != value for key, value in expected.items()):
        return _new_journal(
            plan=plan, target=target, identity=identity, verification=verification
        ), "journal_ignored_stale"
    if not isinstance(payload.get("batches"), dict):
        return _new_journal(
            plan=plan, target=target, identity=identity, verification=verification
        ), "journal_batches_invalid"
    return payload, None


def _journal_claim(
    journal: dict[str, Any],
    *,
    payload_digest: str,
    target: str,
    identity_digest: str,
) -> dict[str, Any] | None:
    """Return the durable claim only when it belongs to this exact transfer.

    A temp marker is never adopted from its filename alone.  The claim must be
    present in the local journal and bound to the same payload, target and
    device identity that the current run selected.
    """

    claim = journal.get("claim")
    if not isinstance(claim, dict) or claim.get("schema") != CLAIM_SCHEMA:
        return None
    expected = {
        "payload_digest": payload_digest,
        "target": target,
        "identity_digest": identity_digest,
    }
    if any(claim.get(key) != value for key, value in expected.items()):
        return None
    return claim


# ---------------------------------------------------------------------------
# batching


@dataclass(frozen=True)
class Batch:
    batch_id: str
    remote_dir: str
    entries: tuple[TransferEntry, ...]

    @property
    def bytes(self) -> int:
        return sum(entry.bytes for entry in self.entries)

    def to_json(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "remote_dir": self.remote_dir,
            "files": len(self.entries),
            "bytes": self.bytes,
        }


def build_batches(
    plan: TransferPlan,
    *,
    files_per_batch: int = BATCH_FILES,
    bytes_per_batch: int = BATCH_BYTES,
    runner: AdbRunner | None = None,
) -> list[Batch]:
    groups: dict[str, list[TransferEntry]] = defaultdict(list)
    for entry in plan.entries:
        relative = entry.target_relative
        parent = relative.rsplit("/", 1)[0] if "/" in relative else ""
        groups[parent].append(entry)
    batches: list[Batch] = []
    for parent in sorted(groups):
        current: list[TransferEntry] = []
        current_bytes = 0
        for entry in sorted(groups[parent], key=lambda item: item.target_relative):
            candidate_bytes = current_bytes + entry.bytes
            over = current and (
                len(current) >= files_per_batch or candidate_bytes > bytes_per_batch
            )
            if runner is not None:
                destination = f"{parent}/" if parent else ""
                argv = (
                    list(runner.route_argv)
                    + ["push", *(str(item.local_path) for item in current), str(entry.local_path), destination]
                )
                over = over or host_argv_length(argv) > runner.budget.host_chars
            if over:
                batches.append(_make_batch(parent, current))
                current = []
                current_bytes = 0
            current.append(entry)
            current_bytes += entry.bytes
        if current:
            batches.append(_make_batch(parent, current))
    return batches


def _make_batch(parent: str, entries: Sequence[TransferEntry]) -> Batch:
    key = "|".join([parent, *(entry.target_relative for entry in entries)])
    batch_id = _sha256_bytes(key.encode("utf-8"))[:16]
    return Batch(batch_id=batch_id, remote_dir=parent, entries=tuple(entries))


# ---------------------------------------------------------------------------
# report / progress


@dataclass
class Progress:
    files_done: int
    files_total: int
    bytes_done: int
    bytes_total: int
    batch_index: int
    batch_total: int
    batch_id: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "files_done": self.files_done,
            "files_total": self.files_total,
            "bytes_done": self.bytes_done,
            "bytes_total": self.bytes_total,
            "batch_index": self.batch_index,
            "batch_total": self.batch_total,
            "batch_id": self.batch_id,
        }


@dataclass
class DeployReport:
    transfer_complete: bool = False
    cancelled: bool = False
    dry_run: bool = False
    verify_only: bool = False
    verification_requested: str = "sizes"
    verification_achieved: str = "none"
    runtime_verified: bool = False
    target: str = ""
    game_root: str = ""
    route: str = ""
    device: dict[str, str] = field(default_factory=dict)
    identity: dict[str, str] = field(default_factory=dict)
    adb: dict[str, Any] = field(default_factory=dict)
    payload_digest: str = ""
    plan_digest: str = ""
    files_planned: int = 0
    bytes_planned: int = 0
    files_pushed: int = 0
    bytes_pushed: int = 0
    files_skipped: int = 0
    batches: int = 0
    batches_verified: int = 0
    journal: str = ""
    install_marker: str = "absent"
    config_root: str = ""
    config_marker: str = "absent"
    replacement_planned: bool = False
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    critical_files: list[dict[str, Any]] = field(default_factory=list)
    started_at: str = field(default_factory=_now)
    finished_at: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": REPORT_SCHEMA,
            "transfer_complete": self.transfer_complete,
            "cancelled": self.cancelled,
            "dry_run": self.dry_run,
            "verify_only": self.verify_only,
            "verification_requested": self.verification_requested,
            "verification_achieved": self.verification_achieved,
            "runtime_verified": self.runtime_verified,
            "target": self.target,
            "game_root": self.game_root,
            "route": self.route,
            "device": self.device,
            "identity": self.identity,
            "adb": self.adb,
            "payload_digest": self.payload_digest,
            "plan_digest": self.plan_digest,
            "files_planned": self.files_planned,
            "bytes_planned": self.bytes_planned,
            "files_pushed": self.files_pushed,
            "bytes_pushed": self.bytes_pushed,
            "files_skipped": self.files_skipped,
            "batches": self.batches,
            "batches_verified": self.batches_verified,
            "journal": self.journal,
            "install_marker": self.install_marker,
            "config_root": self.config_root,
            "config_marker": self.config_marker,
            "replacement_planned": self.replacement_planned,
            "warnings": self.warnings,
            "limitations": self.limitations,
            "critical_files": self.critical_files,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


# ---------------------------------------------------------------------------
# deployer


class Deployer:
    def __init__(
        self,
        *,
        plan: TransferPlan,
        transport: Transport,
        identity: DeviceIdentity,
        adb_info: AdbInfo | None = None,
        game_root: str,
        artifact_root: str | Path,
        config_files: Sequence[AuxiliaryFile] = (),
        config_root: str | None = None,
        verification: str = "sizes",
        reserve_bytes: int = 0,
        replace_recognized: bool = False,
        confirm: Callable[[str], bool] | None = None,
        progress: Callable[[Progress], None] | None = None,
        cancel: threading.Event | None = None,
        files_per_batch: int = BATCH_FILES,
        bytes_per_batch: int = BATCH_BYTES,
        free_space_every: int = FREE_SPACE_EVERY,
        warnings: Iterable[str] = (),
    ) -> None:
        if verification not in VERIFICATION_LEVELS:
            raise TransferRefused(
                "verification_level", f"unknown verification level {verification!r}"
            )
        self.plan = plan
        self.transport = transport
        self.identity = identity
        self.adb_info = adb_info
        self.game_root = validate_absolute_root(game_root, label="game root")
        self.target = validate_target_under_game_root(transport.target_root, game_root)
        self.artifact_root = Path(artifact_root)
        self.config_files = list(config_files)
        self.config_root = (
            validate_absolute_root(config_root, label="config root")
            if config_root
            else None
        )
        if self.config_root and is_launcher_owned_config_path(self.config_root):
            raise TransferRefused(
                "config_root_launcher_owned",
                f"config root {self.config_root!r} is the launcher's own user "
                "config location; choose a tool-owned directory",
            )
        if self.config_root and posix_paths_overlap(self.config_root, self.target):
            raise TransferRefused(
                "config_target_overlap",
                f"config root {self.config_root!r} overlaps the install target "
                f"{self.target!r}; choose a separate tool-owned directory",
            )
        self.verification = verification
        self.reserve_bytes = max(int(reserve_bytes), 0)
        self.replace_recognized = replace_recognized
        self.confirm = confirm
        self.progress = progress
        self.cancel = cancel
        self.files_per_batch = max(int(files_per_batch), 1)
        self.bytes_per_batch = max(int(bytes_per_batch), 1)
        self.free_space_every = max(int(free_space_every), 1)
        self.warnings = list(warnings)
        self.journal_file = journal_path(
            self.artifact_root,
            payload_digest=plan.payload_digest,
            target=self.target,
            identity_digest=identity.digest,
        )
        self.journal: dict[str, Any] = {}
        self.journal_warning: str | None = None
        self._journal_loaded = False
        self.marker: InstallMarker | None = None
        self.config_marker: ConfigMarker | None = None
        self.target_decision = "unknown"
        self.config_decision = "none"
        self.config_modified = False
        self.replacement_planned = False
        self._pending_config_confirmation: str | None = None
        self.batches: list[Batch] = []
        self._verified_digests: dict[str, str] = {}
        self.report = DeployReport(
            verification_requested=verification,
            target=self.target,
            game_root=self.game_root,
            route=transport.row.route,
            device=transport.row.to_json(),
            identity=identity.to_json(),
            adb=adb_info.to_json() if adb_info else {},
            payload_digest=plan.payload_digest,
            plan_digest=plan.plan_digest,
            files_planned=plan.total_files,
            bytes_planned=plan.total_bytes,
            journal=str(self.journal_file),
            config_root=self.config_root or "",
        )
        self.report.warnings = self.warnings
        self.report.limitations = [
            "runtime_not_verified",
            "adb_backend_exercised_against_synthetic_adb_only",
        ]
        if verification == "sizes":
            self.report.limitations.append(
                "same_size_corruption_not_detected_at_sizes_level"
            )

    # -- preflight --------------------------------------------------------
    def _load_journal_once(self) -> None:
        if self._journal_loaded:
            return
        self.journal, self.journal_warning = _load_journal(
            self.journal_file,
            plan=self.plan,
            target=self.target,
            identity=self.identity,
            verification=self.verification,
        )
        self._journal_loaded = True

    def _trusted_claim(self) -> dict[str, Any] | None:
        """A claim is trusted only from an existing, non-stale local journal."""

        if not self.journal_file.is_file() or self.journal_warning is not None:
            return None
        return _journal_claim(
            self.journal,
            payload_digest=self.plan.payload_digest,
            target=self.target,
            identity_digest=self.identity.digest,
        )

    def prepare(self) -> DeployReport:
        self._load_journal_once()
        self._check_local_payload()
        if not self.transport.is_dir(self.game_root):
            raise TransferRefused(
                "game_root_missing", f"game root does not exist: {self.game_root}"
            )
        require_hash = (
            self.verification == "full"
            or bool(self.config_files)
            or any(entry.critical for entry in self.plan.entries)
        )
        capabilities = self.transport.probe(probe_dir=self.game_root)
        missing = capabilities.missing(require_hash=require_hash)
        if missing:
            raise TransferRefused(
                "device_toolbox_incomplete",
                "the device is missing required tools: " + ", ".join(missing),
            )
        self._inspect_target()
        if self.config_files:
            if not self.config_root:
                raise TransferRefused(
                    "config_root_missing", "config files require an explicit config root"
                )
            self._inspect_config()
        self._check_capacity()
        return self.report

    def _check_local_payload(self) -> None:
        for entry in self.plan.entries:
            try:
                stat = entry.local_path.stat()
            except OSError as exc:
                raise TransferRefused(
                    "payload_file_missing",
                    f"{entry.target_relative}: {exc}",
                ) from exc
            if not entry.local_path.is_file():
                raise TransferRefused(
                    "payload_file_missing",
                    f"{entry.target_relative}: not a regular file",
                )
            if stat.st_size != entry.bytes:
                raise TransferRefused(
                    "payload_size_mismatch",
                    f"{entry.target_relative}: local size {stat.st_size} != "
                    f"manifest {entry.bytes}",
                )
        for item in self.config_files:
            if not item.local_path.is_file():
                raise TransferRefused(
                    "config_file_missing", f"config file is missing: {item.local_path}"
                )
            if item.sha256 is not None:
                actual = _sha256_file(item.local_path)
                if actual != item.sha256:
                    raise TransferRefused(
                        "config_hash_mismatch",
                        f"{item.local_path}: local sha256 no longer matches",
                    )

    def _inspect_target(self) -> None:
        exists = self.transport.exists(self.target)
        if exists and not self.transport.is_dir(self.target):
            raise TransferRefused(
                "target_not_directory", f"target is not a directory: {self.target}"
            )
        names: list[str] = []
        if exists:
            names = self.transport.list_dir(self.target)
        if any(name.lower() == "saves" for name in names):
            raise TransferRefused(
                "saves_inside_target",
                f"{self.target} contains a 'saves' directory; refusing to touch it",
            )
        temp_name = MARKER_NAME + MARKER_TEMP_SUFFIX
        if not exists or not names:
            self.target_decision = "fresh"
            return
        if MARKER_NAME not in names:
            if names == [temp_name]:
                self._validate_interrupted_install_claim(temp_name)
                self.target_decision = "fresh"
                self.report.install_marker = "interrupted_claim"
                return
            raise TransferRefused(
                "target_not_owned",
                f"{self.target} is not empty and has no {MARKER_NAME} marker",
            )
        self.marker = InstallMarker.from_bytes(
            self.transport.read_file(
                f"{self.target}/{MARKER_NAME}", max_bytes=64 * 1024
            )
        )
        if self.marker.state == "replacing":
            # A replacement keeps this marker until the new payload is complete.
            # It is only resumable when the local journal proves the same
            # acknowledged replacement, or when replacement is requested again.
            self.replacement_planned = True
            self.report.install_marker = "replacing"
            if not (
                self.replace_recognized
                or self._replacement_resume_authorized(self.marker)
            ):
                raise TransferRefused(
                    "replacement_incomplete",
                    "an earlier confirmed replacement of this target was "
                    "interrupted and its intent is not in the local journal; "
                    "pass --replace-recognized and confirm to finish it",
                )
            self.target_decision = "replace"
            self.report.replacement_planned = True
            return
        if self.marker.identity_digest != self.identity.digest:
            self.replacement_planned = True
            if not (
                self.replace_recognized
                or self._replacement_resume_authorized(self.marker)
            ):
                raise TransferRefused(
                    "identity_mismatch",
                    "the target was installed for another device identity; "
                    "pass --replace-recognized to replace it",
                )
            self.target_decision = "replace"
        elif self.marker.payload_digest != self.plan.payload_digest:
            self.replacement_planned = True
            if not (
                self.replace_recognized
                or self._replacement_resume_authorized(self.marker)
            ):
                raise TransferRefused(
                    "recognized_installation",
                    "the target holds a different recognized installation; "
                    "pass --replace-recognized to replace it",
                )
            self.target_decision = "replace"
        elif self.marker.state == "complete":
            self.target_decision = "existing_complete"
        else:
            self.target_decision = "resume"
        self.report.install_marker = self.marker.state
        self.report.replacement_planned = self.replacement_planned

    def _validate_interrupted_install_claim(self, temp_name: str) -> None:
        """Adopt an interrupted first marker write only when it is provably ours.

        A lone ``.tom-install.json.tom-part`` is not ownership evidence.  The
        temp file must be a valid marker that matches the durable local claim
        for this payload, target and device identity.
        """

        claim = self._trusted_claim()
        if claim is None or claim.get("state") not in {"claimed", "replacing"}:
            raise TransferRefused(
                "target_not_owned",
                f"{self.target} contains only a temporary marker and no matching "
                "local journal claim; refusing to adopt it",
            )
        marker = InstallMarker.from_bytes(
            self.transport.read_file(f"{self.target}/{temp_name}", max_bytes=64 * 1024)
        )
        if (
            marker.payload_digest != self.plan.payload_digest
            or marker.identity_digest != self.identity.digest
            or marker.install_id != claim.get("install_id")
            or marker.created_at != claim.get("created_at")
        ):
            raise TransferRefused(
                "target_not_owned",
                f"{self.target} contains a temporary marker that does not match "
                "the local journal claim; refusing to adopt it",
            )

    def _replacement_claim(self) -> dict[str, Any] | None:
        claim = self._trusted_claim()
        if claim is None or claim.get("replacement") is not True:
            return None
        return claim

    def _replacement_resume_authorized(self, marker: InstallMarker) -> bool:
        """True only for the same acknowledged replacement recorded locally.

        The acknowledgement names one exact marker generation: its install id,
        creation and update times, payload, identity and state.  A later run
        that rewrites the same install id (for example after the user reverts
        to an earlier payload) is a different generation and is not covered by
        the old acknowledgement.  A ``replacing`` marker is likewise accepted
        only when it still carries this run's payload and identity and the
        exact rewrite the claim recorded.
        """

        claim = self._replacement_claim()
        if claim is None or not isinstance(claim.get("confirmed_at"), str):
            return False
        if claim.get("state") not in {"replacing", "claimed"}:
            # A completed replacement is not a standing authorization for a
            # later, different replacement.
            return False
        previous = claim.get("previous")
        if not isinstance(previous, dict):
            return False
        if marker.state == "replacing":
            # The marker carries the new payload and identity but keeps the
            # previous install id and creation time.  Its rewrite time must be
            # the one this claim persisted, so a stale claim cannot authorize
            # a later, unrelated ``replacing`` marker.
            return (
                previous.get("install_id") == marker.install_id
                and previous.get("created_at") == marker.created_at
                and marker.payload_digest == self.plan.payload_digest
                and marker.identity_digest == self.identity.digest
                and isinstance(claim.get("replacing_updated_at"), str)
                and claim.get("replacing_updated_at") == marker.updated_at
            )
        return (
            previous.get("install_id") == marker.install_id
            and previous.get("created_at") == marker.created_at
            and previous.get("payload_digest") == marker.payload_digest
            and previous.get("identity_digest") == marker.identity_digest
            and previous.get("updated_at") == marker.updated_at
            and previous.get("state") == marker.state
        )

    # -- config ownership -------------------------------------------------
    def _inspect_config(self) -> None:
        """Decide how to install config before any device mutation.

        A non-empty config directory is only usable when this tool wrote the
        marker.  Changed owned files are detected here and are never
        overwritten without ``replace_recognized`` plus confirmation, or a
        durable confirmation for a replacement that is still in progress.
        """

        assert self.config_root is not None
        exists = self.transport.exists(self.config_root)
        if exists and not self.transport.is_dir(self.config_root):
            raise TransferRefused(
                "config_not_directory",
                f"config root is not a directory: {self.config_root}",
            )
        names = self.transport.list_dir(self.config_root) if exists else []
        temp_name = CONFIG_MARKER_NAME + MARKER_TEMP_SUFFIX
        if not exists or not names:
            self.config_decision = "fresh"
            self.report.config_marker = "absent"
            return
        if CONFIG_MARKER_NAME not in names:
            if names == [temp_name]:
                self.config_marker = self._interrupted_config_marker()
                self.config_decision = "resume"
                self.report.config_marker = "interrupted_claim"
                return
            raise TransferRefused(
                "config_not_owned",
                (
                    f"{self.config_root} is not empty and has no "
                    f"{CONFIG_MARKER_NAME} marker; choose a new tool-owned "
                    "config directory instead of overwriting existing files"
                ),
            )
        self.config_marker = ConfigMarker.from_bytes(
            self.transport.read_file(
                f"{self.config_root}/{CONFIG_MARKER_NAME}", max_bytes=64 * 1024
            )
        )
        self.report.config_marker = self.config_marker.state
        if self.report.verify_only:
            # Verify-only never mutates, so it records the marker and lets
            # _verify_config_state report any mismatch as a verification error.
            self.config_decision = "verify"
            return
        confirmed = self._config_replacement_confirmed()
        replacement = False
        if self.config_marker.identity_digest != self.identity.digest:
            replacement = True
            if not (self.replace_recognized or confirmed):
                raise TransferRefused(
                    "config_identity_mismatch",
                    "the config directory belongs to another device identity; "
                    "pass --replace-recognized to replace it",
                )
        elif self.config_marker.payload_digest != self.plan.payload_digest:
            replacement = True
            if not (self.replace_recognized or confirmed):
                raise TransferRefused(
                    "config_recognized",
                    "the config directory holds a different recognized "
                    "installation; pass --replace-recognized to replace it",
                )

        self.config_modified = self._config_files_changed()
        if (
            self.config_modified
            and not replacement
            and not (self.replace_recognized or confirmed)
        ):
            raise TransferRefused(
                "config_modified",
                (
                    f"{self.config_root} contains changed files (for example a "
                    "runtime-written settings.cfg); pass --replace-recognized "
                    "to back them up and overwrite them"
                ),
            )
        if replacement or self.config_modified:
            self.config_decision = "replace"
        elif self.config_marker.state == "complete":
            self.config_decision = "existing_complete"
        else:
            self.config_decision = "resume"

    def _interrupted_config_marker(self) -> ConfigMarker:
        """Validate a lone config temp marker against the durable local claim."""

        assert self.config_root is not None
        claim = self._trusted_claim()
        if (
            claim is None
            or claim.get("state") not in {"claimed", "replacing"}
            or claim.get("config_root") != self.config_root
        ):
            raise TransferRefused(
                "config_not_owned",
                f"{self.config_root} contains only a temporary marker and no "
                "matching local journal claim; refusing to adopt it",
            )
        marker = ConfigMarker.from_bytes(
            self.transport.read_file(
                f"{self.config_root}/{CONFIG_MARKER_NAME}{MARKER_TEMP_SUFFIX}",
                max_bytes=64 * 1024,
            )
        )
        if (
            marker.payload_digest != self.plan.payload_digest
            or marker.identity_digest != self.identity.digest
            or marker.created_at != claim.get("config_created_at")
        ):
            raise TransferRefused(
                "config_not_owned",
                f"{self.config_root} contains a temporary marker that does not "
                "match the local journal claim; refusing to adopt it",
            )
        return marker

    def _config_replacement_confirmed(self) -> bool:
        """True only for a still-unfinished, already confirmed replacement.

        The confirmation is bound to one exact config marker generation.  A
        confirmed record that was written before the marker was rewritten only
        covers that recorded generation; once ``applying`` it covers only the
        marker rewrite this run recorded.  A request that was superseded (for
        example a revert to another payload) is not silently confirmed again.
        """

        record = self.journal.get("config_replacement")
        if not isinstance(record, dict):
            return False
        state = record.get("state")
        if state not in {"confirmed", "applying"}:
            return False
        expected = {
            "config_root": self.config_root,
            "target": self.target,
            "payload_digest": self.plan.payload_digest,
            "identity_digest": self.identity.digest,
        }
        if any(record.get(key) != value for key, value in expected.items()):
            return False
        if not isinstance(record.get("confirmed_at"), str):
            return False
        marker = self.config_marker
        if marker is None:
            return False
        if state == "confirmed":
            previous = record.get("previous")
            if not isinstance(previous, dict):
                return False
            return (
                previous.get("payload_digest") == marker.payload_digest
                and previous.get("identity_digest") == marker.identity_digest
                and previous.get("created_at") == marker.created_at
                and previous.get("updated_at") == marker.updated_at
                and previous.get("state") == marker.state
            )
        applying_at = record.get("applying_at")
        return (
            isinstance(applying_at, str)
            and marker.payload_digest == self.plan.payload_digest
            and marker.identity_digest == self.identity.digest
            and marker.updated_at == applying_at
        )

    def _config_files_changed(self) -> bool:
        if not self.config_files:
            return False
        changed = False
        for item in self.config_files:
            if not self.transport.is_file(item.remote_path):
                continue
            try:
                digest = self.transport.sha256_many([item.remote_path])[
                    item.remote_path
                ]
            except (TransferRefused, TransportError) as exc:
                raise TransferRefused(
                    "config_hash_unreadable",
                    f"cannot hash existing config file {item.remote_path}: {exc}",
                ) from exc
            expected = item.sha256 or _sha256_file(item.local_path)
            if digest != expected:
                changed = True
        return changed

    def _prepare_config(self) -> None:
        """Confirm and back up a replacement before any target mutation."""

        if not self.config_files or self.config_decision != "replace":
            return
        assert self.config_root is not None
        if not self._config_replacement_confirmed():
            prompt = (
                f"Replace the tool-owned config files at {self.config_root}? "
                "Existing files will be backed up on this host first."
            )
            if self.confirm is None or not self.confirm(prompt):
                raise TransferRefused(
                    "replace_not_confirmed",
                    "replacement of the tool-owned config directory was not confirmed",
                )
            # Held in memory until the target prompt (if any) also succeeds, so
            # a declined replacement leaves no durable auto-replace intent.
            self._pending_config_confirmation = _now()
        self._backup_config()
        self.report.replacement_planned = True

    def _record_config_confirmation(self) -> None:
        """Persist an accepted config replacement before the first mutation."""

        if not self.config_files or self._pending_config_confirmation is None:
            return
        if self._config_replacement_confirmed():
            return
        confirmed_at = self._pending_config_confirmation
        previous = self.config_marker
        self.journal["config_replacement"] = {
            "schema": CONFIG_REPLACEMENT_SCHEMA,
            "config_root": self.config_root,
            "target": self.target,
            "payload_digest": self.plan.payload_digest,
            "identity_digest": self.identity.digest,
            "state": "confirmed",
            "confirmed_at": confirmed_at,
            "previous": {
                "payload_digest": previous.payload_digest if previous else None,
                "identity_digest": previous.identity_digest if previous else None,
                "created_at": previous.created_at if previous else None,
                "updated_at": previous.updated_at if previous else None,
                "state": previous.state if previous else None,
            },
        }
        self._save_journal()

    def _backup_config(self) -> None:
        """Pull changed owned config files without overwriting older backups.

        Each replacement event gets its own directory.  The journal records the
        event and exact host path so a retry of the same event does not pull
        the same file twice, while a later replacement keeps every earlier
        backup intact.
        """

        assert self.config_root is not None
        recorded = self.journal.get("config_backup")
        if not isinstance(recorded, dict):
            recorded = {}
            self.journal["config_backup"] = recorded
        event = self._pending_config_confirmation
        if event is None:
            replacement = self.journal.get("config_replacement")
            if isinstance(replacement, dict):
                event = replacement.get("confirmed_at")
        changed = False
        for item in self.config_files:
            if not self.transport.is_file(item.remote_path):
                continue
            try:
                digest = self.transport.sha256_many([item.remote_path])[
                    item.remote_path
                ]
            except (TransferRefused, TransportError) as exc:
                raise TransferRefused(
                    "config_hash_unreadable",
                    f"cannot hash existing config file {item.remote_path}: {exc}",
                ) from exc
            existing = recorded.get(item.remote_path)
            if (
                isinstance(existing, dict)
                and existing.get("event") == event
                and existing.get("sha256") == digest
                and isinstance(existing.get("path"), str)
                and Path(existing["path"]).is_file()
                and _sha256_file(existing["path"]) == digest
            ):
                # Reuse a backup only when it still holds exactly the bytes
                # that are on the device now.  Newer runtime writes always get
                # their own directory so the earlier backup is preserved.
                continue
            stamp = str(event or _backup_stamp(self.journal))
            stamp = "".join(char for char in stamp if char.isalnum())[:20] or "backup"
            destination = (
                self.artifact_root
                / "backup"
                / f"{stamp}-{uuid.uuid4().hex[:8]}"
                / (item.role or "config")
                / Path(item.remote_path).name
            )
            destination.parent.mkdir(parents=True, exist_ok=True)
            completed = self.transport.runner.run(
                ["pull", item.remote_path, str(destination)], timeout=120
            )
            if not completed.ok:
                raise TransportError(
                    f"cannot back up config file {item.remote_path}: "
                    f"{completed.error_text()}"
                )
            recorded[item.remote_path] = {
                "event": event,
                "path": str(destination),
                "sha256": digest,
            }
            changed = True
        if changed:
            self._save_journal()

    def _claim_config(self) -> None:
        if not self.config_files:
            return
        assert self.config_root is not None
        if not self.transport.exists(self.config_root):
            self._config_shell(f"mkdir -p {shlex.quote(self.config_root)}")
        timestamp = _now()
        previous = self.config_marker
        marker = ConfigMarker(
            payload_digest=self.plan.payload_digest,
            identity_digest=self.identity.digest,
            state="incomplete",
            created_at=previous.created_at if previous else timestamp,
            updated_at=timestamp,
        )
        # Persist the intended config marker identity and the in-progress
        # replacement before the temp marker can exist on the device.
        claim = self.journal.get("claim")
        if isinstance(claim, dict):
            claim["config_root"] = self.config_root
            claim["config_created_at"] = marker.created_at
        record = self.journal.get("config_replacement")
        if isinstance(record, dict) and record.get("state") == "confirmed":
            record["state"] = "applying"
            record["applying_at"] = timestamp
        self._save_journal()
        self._write_config_marker(marker)
        self.config_marker = marker
        self.report.config_marker = "incomplete"

    def _finalize_config(self) -> None:
        if not self.config_files:
            return
        assert self.config_marker is not None
        marker = ConfigMarker(
            payload_digest=self.plan.payload_digest,
            identity_digest=self.identity.digest,
            state="complete",
            created_at=self.config_marker.created_at,
            updated_at=_now(),
        )
        expected = marker.to_bytes()
        self._write_config_marker(marker)
        remote = f"{self.config_root}/{CONFIG_MARKER_NAME}"
        readback = self.transport.read_file(remote, max_bytes=64 * 1024)
        if readback != expected:
            raise TransferRefused(
                "config_marker_verify_failed",
                "tool-owned config marker read-back does not match",
            )
        self.config_marker = marker
        self.report.config_marker = "complete"
        record = self.journal.get("config_replacement")
        if isinstance(record, dict):
            record["state"] = "done"
            record["completed_at"] = _now()
            self._save_journal()

    def _write_config_marker(self, marker: ConfigMarker) -> None:
        assert self.config_root is not None
        remote = f"{self.config_root}/{CONFIG_MARKER_NAME}"
        temp = f"{remote}{MARKER_TEMP_SUFFIX}"
        data = marker.to_bytes()
        self._config_shell(f"cat > {shlex.quote(temp)}", data)
        self._config_shell(f"mv {shlex.quote(temp)} {shlex.quote(remote)}")

    def _config_shell(self, script: str, stdin: bytes | None = None) -> None:
        completed = self.transport.runner.shell(
            script, stdin=stdin, timeout=120
        )
        if not completed.ok:
            raise TransportError(
                f"config operation failed ({completed.returncode}): "
                f"{completed.error_text() or completed.text().strip()}"
            )

    def _verify_config_state(self) -> None:
        """Verify-only path: the config marker and files must be complete."""

        if not self.config_files:
            return
        assert self.config_root is not None
        if not self.transport.exists(self.config_root) or not self.transport.is_dir(
            self.config_root
        ):
            raise TransferRefused(
                "config_root_missing",
                f"tool-owned config directory is missing: {self.config_root}",
            )
        names = self.transport.list_dir(self.config_root)
        if CONFIG_MARKER_NAME not in names:
            raise TransferRefused(
                "config_not_owned",
                f"{self.config_root} has no {CONFIG_MARKER_NAME} marker",
            )
        marker = ConfigMarker.from_bytes(
            self.transport.read_file(
                f"{self.config_root}/{CONFIG_MARKER_NAME}", max_bytes=64 * 1024
            )
        )
        if marker.state != "complete":
            raise TransferRefused(
                "config_incomplete",
                "the tool-owned config directory was not finalized",
            )
        if (
            marker.payload_digest != self.plan.payload_digest
            or marker.identity_digest != self.identity.digest
        ):
            raise TransferRefused(
                "config_mismatch",
                "the tool-owned config marker does not match this payload or device",
            )
        self._verify_auxiliary()

    def _pending_bytes(self) -> int:
        journal, _ = _load_journal(
            self.journal_file,
            plan=self.plan,
            target=self.target,
            identity=self.identity,
            verification=self.verification,
        )
        verified = set()
        for batch in (journal.get("batches") or {}).values():
            if not isinstance(batch, dict):
                continue
            if batch.get("state") != "verified":
                continue
            for entry in batch.get("files") or []:
                if isinstance(entry, dict) and entry.get("state") == "verified":
                    verified.add(entry.get("target_relative"))
        pending = sum(
            entry.bytes
            for entry in self.plan.entries
            if entry.target_relative not in verified
        )
        pending += sum(item.local_path.stat().st_size for item in self.config_files if item.local_path.is_file())
        return pending

    def _check_capacity(self) -> None:
        required = self._pending_bytes() + self.reserve_bytes
        free = self.transport.free_bytes(self.game_root)
        if free < required:
            raise TransferRefused(
                "insufficient_device_space",
                f"need {required} bytes including a {self.reserve_bytes} reserve, "
                f"but only {free} are free",
            )

    # -- run --------------------------------------------------------------
    def run(self, *, dry_run: bool = False, verify_only: bool = False) -> DeployReport:
        self.report.dry_run = dry_run
        self.report.verify_only = verify_only
        self.prepare()
        if dry_run:
            self.report.transfer_complete = False
            self.report.finished_at = _now()
            return self.report
        self._load_journal_once()
        if self.journal_warning and self.journal_warning not in self.warnings:
            self.warnings.append(self.journal_warning)
        if verify_only:
            if not self.journal_file.is_file() or self.journal_warning:
                raise TransferRefused(
                    "journal_missing", "no matching transfer journal to verify"
                )
            self._verify_all()
            self._verify_config_state()
            self.report.verification_achieved = self.verification
            self.report.transfer_complete = True
            self.report.finished_at = _now()
            return self.report
        self._prepare_config()
        self._claim_target()
        self.batches = build_batches(
            self.plan,
            files_per_batch=self.files_per_batch,
            bytes_per_batch=self.bytes_per_batch,
            runner=self.transport.runner,
        )
        self.report.batches = len(self.batches)
        self._normalize_journal_batches()
        self._refresh_verified()
        self._check_capacity()

        directories = {self.transport.remote_path(batch.remote_dir) for batch in self.batches if batch.remote_dir}
        self.transport.ensure_dirs(directories)

        files_done = 0
        bytes_done = 0
        for index, batch in enumerate(self.batches):
            if self._cancelled():
                self.report.cancelled = True
                self.warnings.append("cancelled_before_batch")
                break
            record = self.journal["batches"].get(batch.batch_id)
            if record and record.get("state") == "verified":
                files_done += len(batch.entries)
                bytes_done += batch.bytes
                self.report.files_skipped += len(batch.entries)
                self.report.batches_verified += 1
                self._emit(index, files_done, bytes_done, len(self.batches), batch.batch_id)
                continue
            self._push_batch(batch, index, files_done, bytes_done)
            files_done += len(batch.entries)
            bytes_done += batch.bytes
            if index and index % self.free_space_every == 0:
                self._check_capacity()
            if self._cancelled():
                self.report.cancelled = True
                self.warnings.append("cancelled_after_batch")
                break

        if not self.report.cancelled:
            self._verify_all()
            self._push_config_files()
            self._verify_critical()
            self._finalize_config()
            self._finalize_marker()
            self.report.verification_achieved = self.verification
            self.report.transfer_complete = True
            self._write_report()
        self.report.finished_at = _now()
        return self.report

    def _cancelled(self) -> bool:
        return bool(self.cancel is not None and self.cancel.is_set())

    def _claim_target(self) -> None:
        marker_path = f"{self.target}/{MARKER_NAME}"
        temp_marker = f"{marker_path}{MARKER_TEMP_SUFFIX}"
        replacement_previous: dict[str, Any] | None = None
        confirmed_at: str | None = None
        replacing_updated_at: str | None = None
        if self.target_decision == "replace":
            previous = self.marker
            if previous is None:
                raise TransferRefused(
                    "target_not_owned", "replacement requires an inspected marker"
                )
            if not self._replacement_resume_authorized(previous):
                prompt = (
                    f"Replace the recognized installation at {self.target}? "
                    "Files in that directory will be deleted. Saves are never touched."
                )
                if self.confirm is None or not self.confirm(prompt):
                    raise TransferRefused(
                        "replace_not_confirmed",
                        "replacement of a recognized installation was not confirmed",
                    )
            timestamp = _now()
            replacing_updated_at = timestamp
            existing = self._replacement_claim()
            if existing is not None and previous.state == "replacing":
                recorded_previous = existing.get("previous")
                if isinstance(recorded_previous, dict):
                    replacement_previous = recorded_previous
                else:
                    replacement_previous = {
                        "install_id": previous.install_id,
                        "created_at": previous.created_at,
                        "payload_digest": previous.payload_digest,
                        "identity_digest": previous.identity_digest,
                        "updated_at": previous.updated_at,
                        "state": previous.state,
                    }
                confirmed_at = existing.get("confirmed_at") or timestamp
            else:
                replacement_previous = {
                    "install_id": previous.install_id,
                    "created_at": previous.created_at,
                    "payload_digest": previous.payload_digest,
                    "identity_digest": previous.identity_digest,
                    "updated_at": previous.updated_at,
                    "state": previous.state,
                }
                confirmed_at = timestamp
            # Persist the accepted replacement before any further device call,
            # including the read-only checks, so a drop cannot lose the
            # acknowledgment.  The on-device marker stays until the new
            # installation is complete.
            self.journal["claim"] = {
                "schema": CLAIM_SCHEMA,
                "target": self.target,
                "payload_digest": self.plan.payload_digest,
                "identity_digest": self.identity.digest,
                "install_id": previous.install_id,
                "created_at": previous.created_at,
                "state": "replacing",
                "replacement": True,
                "previous": replacement_previous,
                "confirmed_at": confirmed_at,
                "replacing_updated_at": timestamp,
            }
            self._save_journal()
            self._record_config_confirmation()
            # Re-read the marker immediately before the destructive step so a
            # changed device state cannot be claimed on the strength of an
            # earlier inspection.  The whole inspected generation must still
            # match, not only its install id.
            current = InstallMarker.from_bytes(
                self.transport.read_file(marker_path, max_bytes=64 * 1024)
            )
            if (
                current.install_id != previous.install_id
                or current.created_at != previous.created_at
                or current.updated_at != previous.updated_at
                or current.state != previous.state
                or current.payload_digest != previous.payload_digest
                or current.identity_digest != previous.identity_digest
            ):
                raise TransferRefused(
                    "target_changed",
                    "the target ownership marker changed after inspection; rerun",
                )
            names = self.transport.list_dir(self.target)
            if any(name.lower() == "saves" for name in names):
                raise TransferRefused(
                    "saves_inside_target",
                    "refusing to replace a target containing saves",
                )
            replacing = InstallMarker(
                install_id=previous.install_id,
                payload_digest=self.plan.payload_digest,
                identity_digest=self.identity.digest,
                state="replacing",
                created_at=previous.created_at,
                updated_at=timestamp,
            )
            expected_marker = replacing.to_bytes()
            self.transport.write_file_atomic(marker_path, expected_marker)
            self.marker = replacing
            # Revalidate the exact bytes and destination listing that the
            # deletion below acts on.  Nothing is removed unless the marker
            # read-back is this run's intent for this payload and identity.
            if (
                self.transport.read_file(marker_path, max_bytes=64 * 1024)
                != expected_marker
            ):
                raise TransferRefused(
                    "target_changed",
                    "the replacement marker read-back does not match; rerun",
                )
            names = self.transport.list_dir(self.target)
            if any(name.lower() == "saves" for name in names):
                raise TransferRefused(
                    "saves_inside_target",
                    "refusing to replace a target containing saves",
                )
            for name in names:
                if name == MARKER_NAME:
                    continue
                self.transport.remove_tree(f"{self.target}/{name}")
        elif not self.transport.exists(self.target):
            self._record_config_confirmation()
            self.transport.mkdir(self.target)
        else:
            self._record_config_confirmation()
        self.transport.delete_many([temp_marker])
        timestamp = _now()
        install_id = self.marker.install_id if self.marker else uuid.uuid4().hex
        created_at = self.marker.created_at if self.marker else timestamp
        self.marker = InstallMarker(
            install_id=install_id,
            payload_digest=self.plan.payload_digest,
            identity_digest=self.identity.digest,
            state="incomplete",
            created_at=created_at,
            updated_at=timestamp,
        )
        self.journal["claim"] = {
            "schema": CLAIM_SCHEMA,
            "target": self.target,
            "payload_digest": self.plan.payload_digest,
            "identity_digest": self.identity.digest,
            "install_id": install_id,
            "created_at": created_at,
            "state": "claimed",
            "replacement": replacement_previous is not None,
            "previous": replacement_previous,
            "confirmed_at": confirmed_at,
            "replacing_updated_at": replacing_updated_at,
        }
        self._save_journal()
        self.transport.write_file_atomic(marker_path, self.marker.to_bytes())
        self.report.install_marker = "incomplete"

    def _normalize_journal_batches(self) -> None:
        expected = {batch.batch_id: batch for batch in self.batches}
        kept: dict[str, Any] = {}
        for batch_id, record in (self.journal.get("batches") or {}).items():
            batch = expected.get(batch_id)
            if batch is None or not isinstance(record, dict):
                continue
            files = record.get("files")
            if not isinstance(files, list):
                continue
            by_relative = {entry.target_relative: entry for entry in batch.entries}
            normalized: list[dict[str, Any]] = []
            valid = True
            seen: set[str] = set()
            for item in files:
                if not isinstance(item, dict):
                    valid = False
                    break
                relative = item.get("target_relative")
                entry = by_relative.get(relative)
                if entry is None or relative in seen:
                    valid = False
                    break
                if item.get("bytes") != entry.bytes:
                    valid = False
                    break
                if (item.get("sha256") or None) != (entry.sha256 or None):
                    valid = False
                    break
                seen.add(relative)
                normalized.append(item)
            if not valid or seen != set(by_relative):
                continue
            if record.get("state") not in {"planned", "pushed", "verified"}:
                continue
            kept[batch_id] = {
                "batch_id": batch_id,
                "remote_dir": batch.remote_dir,
                "state": record["state"],
                "files": normalized,
            }
        self.journal["batches"] = kept
        self._save_journal()

    def _refresh_verified(self) -> None:
        verified = [
            batch
            for batch in self.batches
            if (self.journal["batches"].get(batch.batch_id) or {}).get("state")
            == "verified"
        ]
        if not verified:
            return
        listed = self.transport.list_files(
            self.target, expected_files=self.plan.total_files
        )
        sizes = self.transport.stat_sizes(listed) if listed else {}
        reset = 0
        for batch in verified:
            record = self.journal["batches"][batch.batch_id]
            for entry in batch.entries:
                remote = self.transport.remote_path(entry.target_relative)
                if sizes.get(remote) != entry.bytes:
                    record["state"] = "planned"
                    for item in record["files"]:
                        item["state"] = "planned"
                    reset += 1
                    break
        if reset:
            self.warnings.append("verified_batches_reset")
            self._save_journal()

    def _batch_record(self, batch: Batch) -> dict[str, Any]:
        record = self.journal["batches"].get(batch.batch_id)
        if record is None:
            record = {
                "batch_id": batch.batch_id,
                "remote_dir": batch.remote_dir,
                "state": "planned",
                "files": [],
            }
            self.journal["batches"][batch.batch_id] = record
        if not record.get("files"):
            record["files"] = [
                {
                    "target_relative": entry.target_relative,
                    "bytes": entry.bytes,
                    "sha256": entry.sha256,
                    "state": "planned",
                }
                for entry in batch.entries
            ]
        return record

    def _push_batch(
        self, batch: Batch, index: int, files_done: int, bytes_done: int
    ) -> None:
        for entry in batch.entries:
            try:
                actual = entry.local_path.stat().st_size
            except OSError as exc:
                raise TransferRefused(
                    "payload_file_missing", f"{entry.target_relative}: {exc}"
                ) from exc
            if actual != entry.bytes:
                raise TransferRefused(
                    "payload_size_mismatch",
                    f"{entry.target_relative}: local size changed to {actual}",
                )
        record = self._batch_record(batch)
        paths = [self.transport.remote_path(entry.target_relative) for entry in batch.entries]
        self.transport.delete_many(paths)
        record["state"] = "planned"
        for item in record["files"]:
            item["state"] = "planned"
        self._save_journal()
        try:
            pushed = self.transport.push(
                [entry.local_path for entry in batch.entries],
                self.transport.remote_path(batch.remote_dir) if batch.remote_dir else self.target,
            )
        except AdbError as exc:
            raise TransportError(str(exc)) from exc
        record["state"] = "pushed"
        for item in record["files"]:
            item["state"] = "pushed"
        self._save_journal()
        self.report.files_pushed += len(batch.entries)
        self.report.bytes_pushed += pushed

        sizes = self.transport.stat_sizes(paths)
        mismatched = [
            entry.target_relative
            for entry, remote in zip(batch.entries, paths)
            if sizes.get(remote) != entry.bytes
        ]
        if mismatched:
            record["state"] = "planned"
            for item in record["files"]:
                item["state"] = "planned"
            self._save_journal()
            raise TransferRefused(
                "verify_size",
                f"batch {batch.batch_id} has {len(mismatched)} size mismatch(es); "
                f"first: {mismatched[0]!r}",
            )
        record["state"] = "verified"
        for item in record["files"]:
            item["state"] = "verified"
        self._save_journal()
        self.report.batches_verified += 1
        self._emit(
            index,
            files_done + len(batch.entries),
            bytes_done + batch.bytes,
            len(self.batches),
            batch.batch_id,
        )

    def _emit(
        self,
        index: int,
        files_done: int,
        bytes_done: int,
        batch_total: int,
        batch_id: str,
    ) -> None:
        if self.progress is None:
            return
        self.progress(
            Progress(
                files_done=files_done,
                files_total=self.plan.total_files,
                bytes_done=bytes_done,
                bytes_total=self.plan.total_bytes,
                batch_index=index,
                batch_total=batch_total,
                batch_id=batch_id,
            )
        )

    # -- verification -----------------------------------------------------
    def _verify_all(self) -> None:
        listed = self.transport.list_files(
            self.target, expected_files=self.plan.total_files
        )
        found: set[str] = set()
        marker_path = f"{self.target}/{MARKER_NAME}"
        for path in listed:
            if not path.startswith(self.target + "/"):
                raise TransferRefused(
                    "verification_extra", f"device reported a path outside the target: {path}"
                )
            relative = path[len(self.target) + 1 :]
            if relative == MARKER_NAME:
                continue
            found.add(relative)
        planned = {entry.target_relative for entry in self.plan.entries}
        missing = sorted(planned - found)
        extra = sorted(found - planned)
        if missing:
            raise TransferRefused(
                "verification_missing",
                f"{len(missing)} planned file(s) missing; first: {missing[0]!r}",
            )
        if extra:
            raise TransferRefused(
                "verification_extra",
                f"{len(extra)} unplanned file(s) present; first: {extra[0]!r}",
            )
        paths = [path for path in listed if path != marker_path]
        sizes = self.transport.stat_sizes(paths)
        by_remote = {
            self.transport.remote_path(entry.target_relative): entry
            for entry in self.plan.entries
        }
        mismatched = [
            entry.target_relative
            for remote, entry in by_remote.items()
            if sizes.get(remote) != entry.bytes
        ]
        if mismatched:
            raise TransferRefused(
                "verification_size",
                f"{len(mismatched)} size mismatch(es); first: {mismatched[0]!r}",
            )
        if self.verification == "full":
            self._verify_hashes()

    def _verify_hashes(self) -> None:
        missing = [
            entry.target_relative
            for entry in self.plan.entries
            if not entry.sha256
        ]
        if missing:
            raise TransferRefused(
                "full_hash_unavailable",
                f"{len(missing)} file(s) have no manifest sha256; first: {missing[0]!r}",
            )
        digests = self.transport.sha256_many(
            [self.transport.remote_path(entry.target_relative) for entry in self.plan.entries]
        )
        self._verified_digests = digests
        mismatched = [
            entry.target_relative
            for entry in self.plan.entries
            if digests.get(self.transport.remote_path(entry.target_relative))
            != (entry.sha256 or "").lower()
        ]
        if mismatched:
            raise TransferRefused(
                "verification_hash",
                f"{len(mismatched)} sha256 mismatch(es); first: {mismatched[0]!r}",
            )

    def _verify_critical(self) -> None:
        critical = [entry for entry in self.plan.entries if entry.critical]
        for entry in critical:
            if not entry.sha256:
                raise TransferRefused(
                    "critical_hash_unavailable",
                    f"critical file {entry.target_relative!r} has no manifest sha256",
                )
        if critical:
            if self.verification == "full" and self._verified_digests:
                digests = {
                    self.transport.remote_path(entry.target_relative): self._verified_digests[
                        self.transport.remote_path(entry.target_relative)
                    ]
                    for entry in critical
                    if self.transport.remote_path(entry.target_relative)
                    in self._verified_digests
                }
            else:
                digests = self.transport.sha256_many(
                    [self.transport.remote_path(entry.target_relative) for entry in critical]
                )
            for entry in critical:
                remote = self.transport.remote_path(entry.target_relative)
                actual = digests.get(remote)
                if actual != (entry.sha256 or "").lower():
                    raise TransferRefused(
                        "critical_hash_mismatch",
                        f"critical file {entry.target_relative!r} hash mismatch",
                    )
                self.report.critical_files.append(
                    {
                        "target_relative": entry.target_relative,
                        "sha256": actual,
                        "verified": True,
                    }
                )
        self._verify_auxiliary()

    def _verify_auxiliary(self) -> None:
        for item in self.config_files:
            completed = self.transport.runner.shell(
                f"sha256sum {shlex.quote(item.remote_path)}", timeout=60
            )
            if not completed.ok:
                raise TransferRefused(
                    "critical_hash_mismatch",
                    f"cannot hash config file {item.remote_path}",
                )
            digest = completed.text().split()[0].lower() if completed.text().split() else ""
            local_digest = item.sha256 or _sha256_file(item.local_path)
            if digest != local_digest:
                raise TransferRefused(
                    "critical_hash_mismatch",
                    f"config file {item.remote_path} hash mismatch",
                )
            local_dir = self.artifact_root / "verify" / (item.role or "config")
            local_dir.mkdir(parents=True, exist_ok=True)
            local_path = local_dir / Path(item.remote_path).name
            completed = self.transport.runner.run(
                ["pull", item.remote_path, str(local_path)], timeout=60
            )
            if not completed.ok:
                raise TransferRefused(
                    "critical_pull_failed",
                    f"cannot pull config file {item.remote_path}",
                )
            pulled = _sha256_file(local_path)
            if pulled != local_digest:
                raise TransferRefused(
                    "critical_hash_mismatch",
                    f"pulled config file {item.remote_path} differs from the local copy",
                )
            self.report.critical_files.append(
                {
                    "target_relative": item.remote_path,
                    "sha256": pulled,
                    "verified": True,
                    "role": item.role,
                }
            )

    # -- finalization -----------------------------------------------------
    def _finalize_marker(self) -> None:
        assert self.marker is not None
        final = InstallMarker(
            install_id=self.marker.install_id,
            payload_digest=self.plan.payload_digest,
            identity_digest=self.identity.digest,
            state="complete",
            created_at=self.marker.created_at,
            updated_at=_now(),
        )
        expected = final.to_bytes()
        self.transport.write_file_atomic(f"{self.target}/{MARKER_NAME}", expected)
        readback = self.transport.read_file(
            f"{self.target}/{MARKER_NAME}", max_bytes=64 * 1024
        )
        if readback != expected:
            raise TransferRefused(
                "marker_verify_failed", "install marker read-back does not match"
            )
        self.marker = final
        self.report.install_marker = "complete"
        claim = self.journal.get("claim")
        if isinstance(claim, dict):
            claim["state"] = "complete"
            claim["completed_at"] = _now()
            self._save_journal()

    def _push_config_files(self) -> None:
        self._claim_config()
        # Stale partial config files from an interrupted push are inside the
        # tool-owned config directory only; remove them before this attempt.
        stale = [
            f"{item.remote_path}{MARKER_TEMP_SUFFIX}"
            for item in self.config_files
            if item.remote_path.startswith((self.config_root or "") + "/")
        ]
        if stale:
            self._config_shell("rm -f " + " ".join(shlex.quote(path) for path in stale))
        for item in self.config_files:
            if not item.remote_path.startswith((self.config_root or "") + "/"):
                raise TransferRefused(
                    "config_path_outside_root",
                    f"config file {item.remote_path} is outside {self.config_root}",
                )
            expected = item.sha256 or _sha256_file(item.local_path)
            if self.transport.is_file(item.remote_path):
                existing = self.transport.sha256_many([item.remote_path])[
                    item.remote_path
                ]
                if existing == expected:
                    # Repeated apply keeps identical bytes and leaves the file
                    # untouched.  A changed owned file was either refused or
                    # explicitly backed up and confirmed before this point.
                    continue
            temp = f"{item.remote_path}.tom-part"
            completed = self.transport.runner.run(
                ["push", str(item.local_path), temp], timeout=120
            )
            if not completed.ok:
                raise TransportError(
                    f"adb push config failed: {completed.error_text()}"
                )
            completed = self.transport.runner.shell(
                f"mv {shlex.quote(temp)} {shlex.quote(item.remote_path)}", timeout=60
            )
            if not completed.ok:
                raise TransportError(
                    f"finalizing config failed: {completed.error_text()}"
                )

    def _save_journal(self) -> None:
        self.journal["updated_at"] = _now()
        _write_json_atomic(self.journal_file, self.journal)

    def _write_report(self) -> None:
        _write_json_atomic(self.artifact_root / "deploy-report.json", self.report.to_json())


def _sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# explicit public entry point for the root CLI / build orchestrator


@dataclass
class DeploySettings:
    final_manifest: Path
    payload_root: Path
    game_root: str
    target_root: str
    serial: str
    artifact_root: Path
    adb_command: Sequence[str] = ("adb",)
    verification: str = "sizes"
    reserve_bytes: int = 0
    replace_recognized: bool = False
    expected_transport: str | None = None
    config_root: str | None = None
    config_files: Sequence[AuxiliaryFile] = ()
    dry_run: bool = False
    verify_only: bool = False
    files_per_batch: int = BATCH_FILES
    bytes_per_batch: int = BATCH_BYTES
    cancel: threading.Event | None = None
    progress: Callable[[Progress], None] | None = None
    confirm: Callable[[str], bool] | None = None
    env: dict[str, str] | None = None
    wsa_test_identity: bool = False


def run_deploy(settings: DeploySettings) -> DeployReport:
    """Discover, select by serial, identify, then deploy.  Never auto-selects."""
    settings.artifact_root.mkdir(parents=True, exist_ok=True)
    discovery = AdbRunner(settings.adb_command, env=settings.env)
    info = collect_adb_info(discovery)
    require_minimum_version(info)
    rows = discover(discovery)
    row = select(rows, serial=settings.serial)
    if settings.wsa_test_identity and row.adb_serial != WSA_TEST_ENDPOINT:
        raise TransferRefused(
            "wsa_endpoint_required",
            f"the WSA test identity is restricted to the explicitly selected "
            f"loopback endpoint {WSA_TEST_ENDPOINT}",
        )
    if settings.expected_transport is not None:
        if settings.expected_transport not in ("usb", "wireless"):
            raise TransferRefused(
                "transport_invalid",
                f"unknown configured transport {settings.expected_transport!r}",
            )
        if row.route != settings.expected_transport:
            raise TransferRefused(
                "transport_mismatch",
                (
                    f"deploy.transport is {settings.expected_transport!r} but the "
                    f"selected row {row.adb_serial!r} is a {row.route!r} route"
                ),
            )
    runner = discovery.rebind(
        transport_id=row.transport_id
    ) if row.transport_id else discovery.rebind(adb_serial=row.adb_serial)
    identity = device_identity(
        runner,
        wsa_test=settings.wsa_test_identity,
        adb_serial=row.adb_serial,
    )
    identities: dict[str, DeviceIdentity] = {row.adb_serial: identity}
    if settings.wsa_test_identity:
        # The WSA opt-in is scoped to the one loopback endpoint.  Do not read
        # identity properties from any other row, including a physical phone.
        other_rows: list[DeviceRow] = []
    else:
        other_rows = [
            other
            for other in rows
            if other.adb_serial != row.adb_serial and other.state == STATE_DEVICE
        ]
    for other in other_rows:
        other_runner = discovery.rebind(
            transport_id=other.transport_id
        ) if other.transport_id else discovery.rebind(adb_serial=other.adb_serial)
        try:
            identities[other.adb_serial] = device_identity(other_runner)
        except DeviceError:
            continue
    warnings: list[str] = []
    duplicates = identity_duplicates(rows, identities)
    if duplicates:
        warnings.append("duplicate_identity_routes")
    others = require_single_route(rows, identities, selected=row)
    if others:
        warnings.append("selected_route_only")

    try:
        plan = load_transfer_plan(settings.final_manifest, settings.payload_root)
    except PlanRefused as exc:
        raise TransferRefused(exc.code, str(exc)) from exc
    auxiliary = list(settings.config_files)
    if auxiliary and not settings.config_root:
        raise TransferRefused(
            "config_root_missing", "config files require an explicit config root"
        )
    transport = Transport(runner, row, settings.target_root)
    deployer = Deployer(
        plan=plan,
        transport=transport,
        identity=identity,
        adb_info=info,
        game_root=settings.game_root,
        artifact_root=settings.artifact_root,
        config_files=auxiliary,
        config_root=settings.config_root,
        verification=settings.verification,
        reserve_bytes=settings.reserve_bytes,
        replace_recognized=settings.replace_recognized,
        confirm=settings.confirm,
        progress=settings.progress,
        cancel=settings.cancel,
        files_per_batch=settings.files_per_batch,
        bytes_per_batch=settings.bytes_per_batch,
        warnings=warnings,
    )
    try:
        return deployer.run(
            dry_run=settings.dry_run, verify_only=settings.verify_only
        )
    except KeyboardInterrupt:
        deployer.report.cancelled = True
        deployer.report.finished_at = _now()
        return deployer.report


def _prompt(message: str) -> bool:
    try:
        answer = input(message + " [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def deploy_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m total_overhaul_mobile.packaging.deploy",
        description="Deploy a final payload over an explicit USB or wireless ADB route",
    )
    parser.add_argument("--final-manifest", required=True, type=Path)
    parser.add_argument("--payload-root", required=True, type=Path)
    parser.add_argument("--game-root", required=True)
    parser.add_argument("--target-root", required=True)
    parser.add_argument("--serial", required=True, help="explicit adb serial (adbd/ip:port)")
    parser.add_argument("--artifacts", required=True, type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--verification", choices=VERIFICATION_LEVELS, default="sizes")
    parser.add_argument("--reserve-bytes", type=int, default=0)
    parser.add_argument("--replace-recognized", action="store_true")
    parser.add_argument("--config-root")
    parser.add_argument("--config-file", action="append", default=[], metavar="LOCAL:REMOTE")
    parser.add_argument("--files-per-batch", type=int, default=BATCH_FILES)
    parser.add_argument("--bytes-per-batch", type=int, default=BATCH_BYTES)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument(
        "--wsa-test-identity",
        action="store_true",
        help=(
            "test-only: derive identity from a verified WSA guest at "
            "127.0.0.1:58526 when ro.serialno is empty"
        ),
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    auxiliary: list[AuxiliaryFile] = []
    if args.config_file:
        if not args.config_root:
            print("Refused: --config-file requires --config-root", file=sys.stderr)
            return 2
        specs = []
        for value in args.config_file:
            local, separator, remote = value.rpartition(":")
            if not separator or not local or not remote:
                print(f"Refused: invalid --config-file {value!r}", file=sys.stderr)
                return 2
            specs.append({"local_path": local, "remote_path": remote})
        try:
            auxiliary = load_auxiliary_files(specs, config_root=args.config_root)
        except PlanRefused as exc:
            print(f"Refused: {exc}", file=sys.stderr)
            return 2

    def progress(event: Progress) -> None:
        print(
            f"batch {event.batch_index + 1}/{event.batch_total}: "
            f"{event.files_done}/{event.files_total} files, "
            f"{event.bytes_done}/{event.bytes_total} bytes",
            flush=True,
        )

    settings = DeploySettings(
        final_manifest=args.final_manifest,
        payload_root=args.payload_root,
        game_root=args.game_root,
        target_root=args.target_root,
        serial=args.serial,
        artifact_root=args.artifacts,
        adb_command=(args.adb,),
        verification=args.verification,
        reserve_bytes=max(args.reserve_bytes, 0),
        replace_recognized=args.replace_recognized,
        config_root=args.config_root,
        config_files=auxiliary,
        dry_run=args.dry_run,
        verify_only=args.verify_only,
        files_per_batch=args.files_per_batch,
        bytes_per_batch=args.bytes_per_batch,
        progress=None if args.json else progress,
        confirm=_prompt if args.replace_recognized else None,
        wsa_test_identity=args.wsa_test_identity,
    )
    try:
        report = run_deploy(settings)
    except (TransferRefused, TransportError, DeviceError, AdbError, PlanRefused) as exc:
        code = getattr(exc, "code", type(exc).__name__)
        print(f"Refused ({code}): {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    else:
        print(f"transfer_complete: {report.transfer_complete}")
        print(f"verification: {report.verification_achieved}")
        print(f"runtime_verified: {report.runtime_verified}")
        print(f"files: {report.files_pushed} pushed, {report.files_skipped} skipped")
        print(f"bytes_pushed: {report.bytes_pushed}")
        print(f"journal: {report.journal}")
    return 0 if report.transfer_complete else 1


if __name__ == "__main__":
    raise SystemExit(deploy_main())
