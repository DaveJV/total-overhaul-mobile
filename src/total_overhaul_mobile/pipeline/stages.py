"""Versioned stage records, keys and content-addressed stage directories.

Contract (alpha review C2):

* every stage writes ``stage-record.json``;
* ``key = sha256(canonical_json({stage, contract_version, code_digest,
  inputs, params, tools, upstream}))``;
* outputs live in ``<out>/stages/<stage>/<key[:16]>/``;
* a changed key creates a new directory, so a tier or encoder change can never
  reuse an older output;
* record-level resume only applies when the record is complete and its key
  matches.

A stage directory is never deleted here.  ``clean`` lists the directories that
are not recorded as current in ``build-state.json`` and only removes them after
an explicit confirmation.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .util import (
    atomic_write_json,
    canonical_json,
    now_iso,
    read_json,
    sha256_file,
)

STAGE_SCHEMA = "stage-record-1"
STATE_SCHEMA = "build-state-1"
CONTRACT_VERSION = "1"


class StageError(RuntimeError):
    """Raised when a stage cannot be prepared or recorded."""


def _python_sources(src_root: Path) -> list[Path]:
    files: list[Path] = []
    for path in src_root.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        files.append(path)
    return sorted(files, key=lambda item: item.as_posix())


def python_sources(src_root: str | Path) -> tuple[Path, ...]:
    """Every package ``.py`` file in deterministic order.

    ``run_build`` uses this to fail closed when a frozen layout did not ship
    the package sources as data: hashing zero files would otherwise yield a
    constant digest that cannot invalidate anything.
    """

    return tuple(_python_sources(Path(src_root)))


def code_digest(src_root: str | Path) -> str:
    """SHA-256 over one installed package source tree."""

    root = Path(src_root)
    digest = hashlib.sha256()
    for path in _python_sources(root):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256_file(path).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def code_digest_many(src_roots: Any) -> str:
    """SHA-256 over every installed module tree the pipeline calls.

    Git is deliberately not used: users may run from a wheel or a copied tree.
    Every Python module in every root participates so an upstream workstream
    change invalidates the stages that consume it.
    """

    if isinstance(src_roots, (str, Path)):
        return code_digest(src_roots)
    roots = sorted({Path(root).resolve() for root in src_roots})
    digest = hashlib.sha256()
    for root in roots:
        digest.update(root.name.encode("utf-8"))
        digest.update(b"\0")
        for path in _python_sources(root):
            relative = path.relative_to(root).as_posix()
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            digest.update(sha256_file(path).encode("ascii"))
            digest.update(b"\n")
        digest.update(b"\x01")
    return digest.hexdigest()


def stage_key(
    *,
    stage: str,
    contract_version: str,
    code_digest: str,
    inputs: dict[str, Any],
    params: dict[str, Any],
    tools: dict[str, Any],
    upstream: dict[str, Any],
) -> str:
    payload = {
        "stage": stage,
        "contract_version": contract_version,
        "code_digest": code_digest,
        "inputs": inputs,
        "params": params,
        "tools": tools,
        "upstream": upstream,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass
class StageContext:
    engine: "StageEngine"
    stage: str
    key: str
    directory: Path
    inputs: dict[str, Any]
    params: dict[str, Any]
    tools: dict[str, Any]
    upstream: dict[str, Any]
    resumed: bool
    record: dict[str, Any] = field(default_factory=dict)

    @property
    def record_path(self) -> Path:
        return self.directory / "stage-record.json"

    def output(self, name: str) -> Path:
        return self.directory / name

    def complete(
        self,
        outputs: dict[str, str | Path],
        *,
        warnings: list[str] | None = None,
        limitations: list[str] | None = None,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        recorded = {}
        for name, value in outputs.items():
            path = Path(value)
            if not path.is_file():
                raise StageError(f"{self.stage}: output {name} is missing: {path}")
            recorded[name] = {
                "path": str(path),
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        record = {
            "schema": STAGE_SCHEMA,
            "stage": self.stage,
            "contract_version": CONTRACT_VERSION,
            "code_digest": self.engine.code_digest,
            "key": self.key,
            "inputs": self.inputs,
            "params": self.params,
            "tools": self.tools,
            "upstream": self.upstream,
            "status": "complete",
            "started_at": self.record.get("started_at") or now_iso(),
            "completed_at": now_iso(),
            "outputs": recorded,
            "warnings": list(warnings or []),
            "limitations": list(limitations or []),
            "summary": summary or {},
        }
        atomic_write_json(self.record_path, record)
        self.record = record
        self.engine.mark_current(self.stage, self.key, self.directory)
        return record

    def fail(self, message: str) -> None:
        record = {
            "schema": STAGE_SCHEMA,
            "stage": self.stage,
            "contract_version": CONTRACT_VERSION,
            "code_digest": self.engine.code_digest,
            "key": self.key,
            "inputs": self.inputs,
            "params": self.params,
            "tools": self.tools,
            "upstream": self.upstream,
            "status": "partial",
            "started_at": self.record.get("started_at") or now_iso(),
            "completed_at": None,
            "outputs": {},
            "error": message,
            "warnings": [],
            "limitations": [],
        }
        atomic_write_json(self.record_path, record)
        self.record = record


class StageEngine:
    def __init__(
        self,
        out_root: str | Path,
        *,
        src_root: str | Path | None = None,
        src_roots: Any = None,
        resume: bool = True,
        progress: Callable[[dict[str, Any]], None] | None = None,
        stage_order: Any = None,
        stage_count: int | None = None,
        code_digest_override: str | None = None,
    ) -> None:
        self.out_root = Path(out_root).expanduser().resolve()
        self.stages_root = self.out_root / "stages"
        managed = []
        if src_root is not None:
            managed.append(Path(src_root))
        if src_roots is not None:
            managed.extend(Path(root) for root in src_roots)
        self.src_roots = managed
        self.resume = resume
        if code_digest_override is not None:
            self.code_digest = str(code_digest_override)
        else:
            self.code_digest = code_digest_many(managed) if managed else ""
        self.progress = progress
        self.stage_order = tuple(stage_order) if stage_order is not None else ()
        self.stage_count = (
            int(stage_count)
            if stage_count is not None
            else len(self.stage_order)
        )
        self.state_path = self.out_root / "build-state.json"
        self.state = self._load_state()

    def _report(self, event: dict[str, Any]) -> None:
        """Callbacks are advisory: a GUI bug must never fail a build."""

        if self.progress is None:
            return
        try:
            self.progress(event)
        except Exception:
            pass

    # -- state -----------------------------------------------------------
    def _load_state(self) -> dict[str, Any]:
        if self.state_path.is_file():
            try:
                data = read_json(self.state_path)
            except (OSError, json.JSONDecodeError):
                data = {}
            if isinstance(data, dict):
                data.setdefault("stages", {})
                return data
        return {"schema": STATE_SCHEMA, "stages": {}}

    def _save_state(self) -> None:
        self.state["schema"] = STATE_SCHEMA
        self.state["updated_at"] = now_iso()
        self.state["code_digest"] = self.code_digest
        atomic_write_json(self.state_path, self.state)

    def mark_current(self, stage: str, key: str, directory: Path) -> None:
        self.state.setdefault("stages", {})[stage] = {
            "key": key,
            "directory": str(directory),
            "updated_at": now_iso(),
        }
        self._save_state()

    def current_keys(self) -> dict[str, str]:
        return {
            stage: str(value.get("key"))
            for stage, value in (self.state.get("stages") or {}).items()
            if isinstance(value, dict) and value.get("key")
        }

    @staticmethod
    def _outputs_present(record: dict[str, Any]) -> bool:
        outputs = record.get("outputs")
        if not isinstance(outputs, dict):
            return False
        for item in outputs.values():
            if not isinstance(item, dict):
                return False
            path = item.get("path")
            size = item.get("bytes")
            if not isinstance(path, str) or not Path(path).is_file():
                return False
            if size is not None and Path(path).stat().st_size != int(size):
                return False
        return True

    # -- stages ----------------------------------------------------------
    def start(
        self,
        stage: str,
        *,
        inputs: dict[str, Any],
        params: dict[str, Any],
        tools: dict[str, Any] | None = None,
        upstream: dict[str, Any] | None = None,
    ) -> StageContext:
        tools = tools or {}
        upstream = upstream or {}
        key = stage_key(
            stage=stage,
            contract_version=CONTRACT_VERSION,
            code_digest=self.code_digest,
            inputs=inputs,
            params=params,
            tools=tools,
            upstream=upstream,
        )
        directory = self.stages_root / stage / key[:16]
        directory.mkdir(parents=True, exist_ok=True)
        record_path = directory / "stage-record.json"
        existing: dict[str, Any] = {}
        if record_path.is_file():
            try:
                loaded = read_json(record_path)
                if isinstance(loaded, dict):
                    existing = loaded
            except (OSError, json.JSONDecodeError):
                existing = {}
        resumed = bool(
            self.resume
            and existing.get("status") == "complete"
            and existing.get("key") == key
            and existing.get("schema") == STAGE_SCHEMA
            and self._outputs_present(existing)
        )
        ctx = StageContext(
            engine=self,
            stage=stage,
            key=key,
            directory=directory,
            inputs=inputs,
            params=params,
            tools=tools,
            upstream=upstream,
            resumed=resumed,
            record=existing,
        )
        if not resumed:
            ctx.fail("stage started but not completed")
        if stage in self.stage_order:
            self._report(
                {
                    "event": "stage_started",
                    "stage": stage,
                    "index": self.stage_order.index(stage),
                    "stage_count": self.stage_count,
                    "resumed": resumed,
                }
            )
        return ctx

    def clean_candidates(self) -> list[Path]:
        """Stage directories that are not the recorded current directory."""

        current = {
            str(Path(value["directory"]).resolve())
            for value in (self.state.get("stages") or {}).values()
            if isinstance(value, dict) and value.get("directory")
        }
        candidates: list[Path] = []
        if not self.stages_root.is_dir():
            return candidates
        for stage_dir in sorted(self.stages_root.iterdir()):
            if not stage_dir.is_dir():
                continue
            for key_dir in sorted(stage_dir.iterdir()):
                if not key_dir.is_dir():
                    continue
                if str(key_dir.resolve()) not in current:
                    candidates.append(key_dir)
        return candidates

    def remove(self, path: Path) -> None:
        resolved = path.resolve()
        root = self.stages_root.resolve()
        if resolved == root or root not in resolved.parents:
            raise StageError(f"refusing to remove outside the staging tree: {path}")
        shutil.rmtree(resolved)
