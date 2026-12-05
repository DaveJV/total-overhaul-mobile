"""Final manifest, exact payload comparison and manual-transfer bundle.

Contract (alpha review C3):

* ``final-manifest.jsonl`` rows carry ``target_relative``, ``bytes``,
  ``sha256``, ``asset_id``, ``decision``, ``layer`` and ``override``;
* its SHA-256 is the payload digest;
* after assembly the payload root must equal the plan exactly: no missing
  files, no extras, no size mismatch.

Only exact coverage and sizes are checked here.  Full hash readback is an
on-device transfer option, never part of the default build.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .util import (
    atomic_write_json,
    atomic_write_text,
    now_iso,
    sha256_file,
)

FINAL_MANIFEST_SCHEMA = "final-manifest-1"
MANUAL_SCHEMA = "manual-transfer-1"


class ManifestError(RuntimeError):
    def __init__(self, code: str, detail: str, samples: Iterable[str] = ()) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.samples = list(samples)


@dataclass
class FinalRow:
    target_relative: str
    bytes: int
    sha256: str
    asset_id: str
    decision: str
    layer: str
    override: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "target_relative": self.target_relative,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "asset_id": self.asset_id,
            "decision": self.decision,
            "layer": self.layer,
            "override": self.override,
        }


def verify_payload(root: str | Path, rows: Iterable[FinalRow]) -> dict[str, Any]:
    """Compare a payload tree against the final manifest exactly."""

    payload = Path(root)
    if not payload.is_dir():
        raise ManifestError("payload_missing", f"payload root is missing: {payload}")
    planned = {row.target_relative: row for row in rows}
    if not planned:
        raise ManifestError("payload_empty", "final manifest has no rows")
    actual: dict[str, int] = {}
    for path in payload.rglob("*"):
        if path.is_symlink():
            raise ManifestError(
                "payload_symlink", f"payload contains a symlink: {path}", [str(path)]
            )
        if not path.is_file():
            continue
        relative = path.relative_to(payload).as_posix()
        actual[relative] = path.stat().st_size
    missing = sorted(set(planned) - set(actual))
    extra = sorted(set(actual) - set(planned))
    mismatched = sorted(
        relative
        for relative in set(planned) & set(actual)
        if actual[relative] != planned[relative].bytes
    )
    problems: list[dict[str, Any]] = []
    if missing:
        problems.append(
            {"code": "payload_missing_files", "samples": missing[:20], "count": len(missing)}
        )
    if extra:
        problems.append(
            {"code": "payload_extra_files", "samples": extra[:20], "count": len(extra)}
        )
    if mismatched:
        problems.append(
            {
                "code": "payload_size_mismatch",
                "samples": mismatched[:20],
                "count": len(mismatched),
            }
        )
    if problems:
        first = problems[0]
        raise ManifestError(
            str(first["code"]),
            (
                f"payload listing differs from the final manifest: "
                f"{len(missing)} missing, {len(extra)} extra, "
                f"{len(mismatched)} size mismatch"
            ),
            [str(item) for problem in problems for item in problem.get("samples", [])],
        )
    return {
        "files": len(actual),
        "bytes": sum(actual.values()),
        "exact": True,
    }


def build_final_manifest(
    assembly_manifest: str | Path,
    out_path: str | Path,
) -> dict[str, Any]:
    """Write the stable C3 manifest from the assembly report."""

    source = Path(assembly_manifest)
    rows: list[FinalRow] = []
    seen: set[str] = set()
    with source.open("r", encoding="utf-8") as stream:
        for number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            raw = json.loads(line)
            if not isinstance(raw, dict):
                raise ManifestError(
                    "assembly_manifest_invalid", f"{source}:{number}: row is not an object"
                )
            target_relative = raw.get("target_relative")
            digest = raw.get("final_sha256") or raw.get("sha256")
            if not isinstance(target_relative, str) or not target_relative:
                raise ManifestError(
                    "assembly_manifest_invalid",
                    f"{source}:{number}: missing target_relative",
                )
            if target_relative in seen:
                raise ManifestError(
                    "final_manifest_duplicate",
                    f"target path appears twice: {target_relative}",
                    [target_relative],
                )
            seen.add(target_relative)
            if not isinstance(digest, str) or len(digest) != 64:
                raise ManifestError(
                    "final_manifest_hash_missing",
                    (
                        f"{target_relative}: no sha256 is available; assembly must "
                        "hash every copied file and every staged texture"
                    ),
                    [target_relative],
                )
            layer = target_relative.split("/", 1)[0] if "/" in target_relative else ""
            rows.append(
                FinalRow(
                    target_relative=target_relative,
                    bytes=int(raw.get("bytes", 0)),
                    sha256=digest.lower(),
                    asset_id=str(raw.get("asset_id", "") or ""),
                    decision=str(raw.get("decision", "") or ""),
                    layer=layer,
                    override=bool(raw.get("override")),
                )
            )
    rows.sort(key=lambda row: row.target_relative)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row.to_json(), ensure_ascii=False) + "\n")
        stream.flush()
    temporary.replace(target)
    return {
        "path": str(target),
        "files": len(rows),
        "bytes": sum(row.bytes for row in rows),
        "override_files": sum(1 for row in rows if row.override),
        "sha256": sha256_file(target),
    }


@dataclass
class ManualBundle:
    bundle_dir: Path
    payload_root: Path
    target_root: str
    final_manifest: Path
    payload_digest: str
    files: int
    bytes: int
    config_files: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": MANUAL_SCHEMA,
            "generated_at": now_iso(),
            "payload_root": str(self.payload_root),
            "target_root": self.target_root,
            "final_manifest": str(self.final_manifest),
            "payload_digest": self.payload_digest,
            "files": self.files,
            "bytes": self.bytes,
            "config_files": dict(self.config_files),
            "verification": {
                "level": "sizes",
                "exact_paths": True,
                "hash_readback": False,
                "runtime_verified": False,
            },
            "transfer": {
                "performed": False,
                "verified": False,
                "note": "build-only; no ADB transport was contacted",
            },
            "warnings": list(self.warnings),
            "limitations": list(self.limitations),
        }


_CONFIG_FILES = (
    "openmw.cfg",
    "openmw-user-override.cfg",
    "settings.cfg",
    "launcher-recommendations.json",
    "packaging-notes.json",
    "config-plan.json",
)


def write_manual_bundle(
    bundle_dir: str | Path,
    *,
    payload_root: str | Path,
    target_root: str,
    assembly_manifest: str | Path,
    config_dir: str | Path,
    game_root_instructions: Iterable[str] = (),
    warnings: Iterable[str] = (),
    limitations: Iterable[str] = (),
) -> ManualBundle:
    bundle = Path(bundle_dir)
    bundle.mkdir(parents=True, exist_ok=True)
    manifest_info = build_final_manifest(
        assembly_manifest, bundle / "final-manifest.jsonl"
    )
    rows: list[FinalRow] = []
    with (bundle / "final-manifest.jsonl").open("r", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                data = json.loads(line)
                rows.append(FinalRow(**data))
    payload = Path(payload_root)
    verify_payload(payload, rows)

    config_source = Path(config_dir)
    copied: dict[str, str] = {}
    config_target = bundle / "config"
    for name in _CONFIG_FILES:
        source = config_source / name
        if not source.is_file():
            continue
        config_target.mkdir(parents=True, exist_ok=True)
        destination = config_target / name
        shutil.copyfile(source, destination)
        copied[name] = sha256_file(destination)

    manual = ManualBundle(
        bundle_dir=bundle,
        payload_root=payload,
        target_root=target_root,
        final_manifest=bundle / "final-manifest.jsonl",
        payload_digest=manifest_info["sha256"],
        files=int(manifest_info["files"]),
        bytes=int(manifest_info["bytes"]),
        config_files=copied,
        warnings=list(warnings),
        limitations=list(limitations),
    )
    atomic_write_json(bundle / "manual-transfer.json", manual.to_json())
    atomic_write_text(bundle / "README.md", _instructions(manual, game_root_instructions))
    return manual


def _instructions(bundle: ManualBundle, game_root_instructions: Iterable[str]) -> str:
    lines = [
        "# Manual transfer bundle",
        "",
        "This bundle was produced by a build-only run. No ADB transport was",
        "contacted and no runtime result is claimed.",
        "",
        f"- Payload root: `{bundle.payload_root}`",
        f"- Target game root: `{bundle.target_root}`",
        f"- Files: {bundle.files}",
        f"- Bytes: {bundle.bytes}",
        f"- Payload digest (final manifest sha256): `{bundle.payload_digest}`",
        "",
        "## Copy",
        "",
        "1. Copy every file listed in `final-manifest.jsonl` from the payload",
        "   root into the target game root, preserving relative paths exactly.",
        "2. Copy the files under `config/` to the locations the generated",
        "   `config-plan.json` records. Never replace the launcher's own config",
        "   layer with `replace=config`.",
        "3. Verify that the copied tree matches the manifest exactly: same",
        "   relative paths, same file sizes, no extra files.",
        "",
        "## Launcher",
        "",
        "Use the generated `openmw.cfg`/`openmw-user-override.cfg` and",
        "`launcher-recommendations.json`. The launcher command line and the",
        "exact game folder come from `config-plan.json`.",
        "",
    ]
    for item in game_root_instructions:
        lines.append(f"- {item}")
    if bundle.warnings:
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {item}" for item in bundle.warnings)
    if bundle.limitations:
        lines.extend(["", "## Limitations", ""])
        lines.extend(f"- {item}" for item in bundle.limitations)
    lines.extend(
        [
            "",
            "## Not verified",
            "",
            "- Transfer exit status and device-side sizes are not verified.",
            "- Full SHA-256 readback is not performed.",
            "- Android startup, rendering, audio and saves are not verified.",
            "",
        ]
    )
    return "\n".join(lines)
