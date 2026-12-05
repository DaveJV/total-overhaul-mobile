"""Local staging assembler with independent copies and resumable state.

This assembles an *explicit staging tree outside the repository*.  It is not a
device deployment path and it refuses to run against a plan with blockers.

Integrity rules:

* every output is an independent copy; source hardlinks are never created and
  are detected if they somehow appear;
* whole BSA containers are copied byte-for-byte;
* each copy is hashed while streaming, checked against any declared hash and
  size, then atomically renamed into place;
* completed entries are recorded in a state file so an interrupted run can be
  resumed without re-copying verified files.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .hashing import CHUNK_SIZE, sha256_file
from .model import PlanEntry, StagingPlan
from .safepaths import UnsafePath, resolve_under

STATE_FILE = ".packaging-state.json"
STAGING_MANIFEST = "staging-manifest.json"
PART_SUFFIX = ".packaging-part"


class StagingRefused(RuntimeError):
    """Raised when staging would violate a safety or integrity gate."""


class StagingInterrupted(RuntimeError):
    """Test hook: raised after ``fail_after`` completed copies."""


@dataclass(frozen=True)
class StagingAction:
    target_path: str
    source_path: str
    bytes: int
    sha256: str | None
    action: str  # "copy" | "skip"
    note: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "target_path": self.target_path,
            "source_path": self.source_path,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "action": self.action,
            "note": self.note,
        }


@dataclass
class StagingResult:
    dry_run: bool
    staging_root: str
    actions: list[StagingAction] = field(default_factory=list)
    copied: int = 0
    skipped: int = 0
    bytes_copied: int = 0
    state_path: str = ""
    staging_manifest: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "staging_root": self.staging_root,
            "copied": self.copied,
            "skipped": self.skipped,
            "bytes_copied": self.bytes_copied,
            "state_path": self.state_path,
            "staging_manifest": self.staging_manifest,
            "actions": [action.to_json() for action in self.actions],
        }


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _load_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"entries": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"entries": {}}
    if not isinstance(data, dict):
        return {"entries": {}}
    data.setdefault("entries", {})
    return data


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def _copy_streamed(
    source: Path,
    destination: Path,
    *,
    expected_bytes: int,
    expected_sha256: str | None,
) -> str:
    temp = destination.with_name(destination.name + PART_SUFFIX)
    temp.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    try:
        with source.open("rb") as reader, temp.open("wb") as writer:
            while True:
                chunk = reader.read(CHUNK_SIZE)
                if not chunk:
                    break
                writer.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        if size != expected_bytes:
            raise StagingRefused(
                f"{source}: copied {size} bytes, expected {expected_bytes}"
            )
        computed = digest.hexdigest()
        if expected_sha256 and computed.lower() != expected_sha256.lower():
            raise StagingRefused(f"{source}: sha256 mismatch after copy")
        os.replace(temp, destination)
        return computed
    except Exception:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def _free_bytes(path: Path) -> int:
    target = path
    while not target.exists() and target.parent != target:
        target = target.parent
    return shutil.disk_usage(target).free


def _find_git_root(path: Path) -> Path | None:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    for candidate in [probe, *probe.parents]:
        if (candidate / ".git").exists():
            return candidate
    return None


def _preflight_path_length(root: Path, entries: list[PlanEntry], limit: int) -> None:
    """Refuse a staging tree whose deepest output would exceed the host limit."""
    base = os.path.abspath(str(root))
    if len(base) >= limit:
        raise StagingRefused(
            f"staging root path is {len(base)} characters, limit {limit}: {base}"
        )
    for entry in entries:
        candidate = os.path.abspath(
            os.path.join(base, *entry.output_path.replace("\\", "/").split("/"))
        )
        # Leave room for the atomic part suffix used during a copy.
        if len(candidate) + len(PART_SUFFIX) > limit:
            raise StagingRefused(
                f"staging path would be {len(candidate) + len(PART_SUFFIX)} "
                f"characters, limit {limit}: {candidate}"
            )


def _assert_independent(source: Path, destination: Path) -> None:
    try:
        if os.path.samefile(source, destination):
            raise StagingRefused(
                f"{destination}: output is the same file as its source (hardlink)"
            )
    except FileNotFoundError:
        raise StagingRefused(f"{destination}: output was not created")


def _verify_entry_source(entry: PlanEntry) -> None:
    source = Path(entry.source_path)
    if not source.is_file():
        raise StagingRefused(f"{entry.target_path}: source missing: {source}")
    stat = source.stat()
    if stat.st_size != entry.bytes:
        raise StagingRefused(
            f"{entry.target_path}: source size {stat.st_size} != {entry.bytes}"
        )
    if entry.sha256:
        computed = sha256_file(source)
        if computed.lower() != entry.sha256.lower():
            raise StagingRefused(
                f"{entry.target_path}: source sha256 mismatch before copy"
            )


def assemble(
    plan: StagingPlan,
    staging_root: str | Path,
    *,
    dry_run: bool = True,
    allow_write: bool = False,
    fail_after: int | None = None,
    free_bytes: int | Callable[[], int] | None = None,
    reserve_bytes: int = 0,
    max_path_length: int = 259,
) -> StagingResult:
    """Plan or perform local staging.  Writes only when all gates pass."""
    root = Path(staging_root).expanduser()
    result = StagingResult(dry_run=dry_run, staging_root=str(root))

    repository = _find_git_root(root)
    if repository is not None:
        raise StagingRefused(
            f"staging root is inside a Git repository ({repository}); generated "
            f"files must go to explicit staging outside the repository: {root}"
        )
    _preflight_path_length(root, plan.entries, max_path_length)

    if dry_run:
        for entry in plan.entries:
            _verify_entry_source(entry)
            result.actions.append(
                StagingAction(
                    target_path=entry.target_path,
                    source_path=entry.source_path,
                    bytes=entry.bytes,
                    sha256=entry.sha256,
                    action="copy",
                    note=entry.note,
                )
            )
            result.copied += 1
            result.bytes_copied += entry.bytes
        return result

    if not allow_write:
        raise StagingRefused("staging writes require explicit allow_write=True")
    if plan.blockers:
        codes = ", ".join(sorted({blocker.code for blocker in plan.blockers}))
        raise StagingRefused(f"plan has blockers and cannot be staged: {codes}")
    if not plan.entries:
        raise StagingRefused("plan has no entries")

    root.mkdir(parents=True, exist_ok=True)
    state_path = root / STATE_FILE
    state = _load_state(state_path)
    if not state_path.exists():
        existing = [
            item
            for item in root.iterdir()
            if item.name not in (STATE_FILE,)
            and not item.name.endswith(PART_SUFFIX)
        ]
        if existing:
            raise StagingRefused(
                f"staging directory is not empty and has no state file: {existing[:5]}"
            )
    state.setdefault("entries", {})
    state["plan_schema"] = plan.to_json(include_entries=False)["plan_schema"]
    state["updated_at"] = _now()
    state["device_serial"] = plan.device_serial

    # Remove abandoned partial files; completed files are verified below.
    for partial in root.rglob(f"*{PART_SUFFIX}"):
        try:
            partial.unlink()
        except OSError:
            pass

    pending = []
    for entry in plan.entries:
        record = state["entries"].get(entry.target_path)
        try:
            destination = resolve_under(root, entry.output_path)
        except (UnsafePath, OSError) as exc:
            raise StagingRefused(f"{entry.target_path}: unsafe output path: {exc}")
        if destination.exists():
            if destination.is_symlink():
                raise StagingRefused(
                    f"{entry.target_path}: staging destination is a symlink"
                )
            if not destination.is_file():
                raise StagingRefused(
                    f"{entry.target_path}: staging destination is not a regular file"
                )
            size = destination.stat().st_size
            if size == entry.bytes:
                if entry.sha256:
                    if sha256_file(destination).lower() == entry.sha256.lower():
                        result.skipped += 1
                        result.actions.append(
                            StagingAction(
                                entry.target_path,
                                entry.source_path,
                                entry.bytes,
                                entry.sha256,
                                "skip",
                                "already staged and hash verified",
                            )
                        )
                        state["entries"][entry.target_path] = {
                            "sha256": entry.sha256,
                            "bytes": entry.bytes,
                            "completed": True,
                        }
                        continue
                elif record and record.get("completed"):
                    result.skipped += 1
                    result.actions.append(
                        StagingAction(
                            entry.target_path,
                            entry.source_path,
                            entry.bytes,
                            None,
                            "skip",
                            "already staged; hash recorded earlier",
                        )
                    )
                    continue
        pending.append((entry, destination))

    required = sum(entry.bytes for entry, _ in pending)
    measured_free = free_bytes() if callable(free_bytes) else free_bytes
    if measured_free is None:
        measured_free = _free_bytes(root)
    if measured_free - reserve_bytes < required:
        raise StagingRefused(
            f"staging space insufficient: need {required} bytes plus "
            f"{reserve_bytes} reserve, {measured_free} free"
        )

    completed = 0
    for entry, destination in pending:
        if fail_after is not None and completed >= fail_after:
            state["updated_at"] = _now()
            _write_json_atomic(state_path, state)
            raise StagingInterrupted(
                f"interrupted after {completed} copies for resume testing"
            )
        _verify_entry_source(entry)
        computed = _copy_streamed(
            Path(entry.source_path),
            destination,
            expected_bytes=entry.bytes,
            expected_sha256=entry.sha256,
        )
        _assert_independent(Path(entry.source_path), destination)
        state["entries"][entry.target_path] = {
            "sha256": computed,
            "bytes": entry.bytes,
            "completed": True,
            "source_asset_ids": list(entry.asset_ids),
            "copy_mode": entry.copy_mode,
        }
        state["updated_at"] = _now()
        _write_json_atomic(state_path, state)
        completed += 1
        result.copied += 1
        result.bytes_copied += entry.bytes
        result.actions.append(
            StagingAction(
                entry.target_path,
                entry.source_path,
                entry.bytes,
                computed,
                "copy",
                entry.note,
            )
        )

    result.state_path = str(state_path)
    manifest_path = root / STAGING_MANIFEST
    _write_json_atomic(
        manifest_path,
        {
            "generated_at": _now(),
            "device_serial": plan.device_serial,
            "required_bytes": plan.required_bytes,
            "entries": [
                {
                    "target_path": entry.target_path,
                    "output_path": entry.output_path,
                    "bytes": entry.bytes,
                    "sha256": state["entries"].get(entry.target_path, {}).get("sha256"),
                    "source_asset_ids": list(entry.asset_ids),
                    "copy_mode": entry.copy_mode,
                    "decision": entry.decision,
                }
                for entry in plan.entries
            ],
        },
    )
    result.staging_manifest = str(manifest_path)
    return result
