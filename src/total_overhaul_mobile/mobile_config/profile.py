"""Typed access to the measured source profile.

The real run consumes ``summary.json`` produced by the inventory workstream.
Tests build the same structure directly.  No source file is modified; a config
directory can be read directly for small synthetic fixtures.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

GIB = 1024**3


class ProfileError(ValueError):
    """Raised when a source profile is incomplete or contradictory."""


def _string_list(value: object, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ProfileError(f"{name} must be a list of strings")
    return list(value)


@dataclass
class SourceProfile:
    data_dirs: list[str]
    fallback_archives: list[str]
    content: list[str]
    groundcover: list[str]
    encoding: str
    engine_vfs_dir: str = ""
    resources: str = ""
    data_local: str = ""
    config_files: list[dict] = field(default_factory=list)
    content_report: dict = field(default_factory=dict)
    budget: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_summary(cls, summary: dict) -> "SourceProfile":
        profile = summary.get("profile")
        if not isinstance(profile, dict):
            raise ProfileError("summary has no profile object")
        required = ("data_dirs", "fallback_archives", "content", "groundcover")
        missing = [key for key in required if key not in profile]
        if missing:
            raise ProfileError(f"profile is missing {missing}")
        content_report = summary.get("content") or {}
        if not isinstance(content_report, dict):
            raise ProfileError("summary.content must be an object")
        budget = summary.get("budget") or {}
        if not isinstance(budget, dict):
            raise ProfileError("summary.budget must be an object")
        warnings = _string_list(summary.get("warnings") or [], "summary.warnings")
        return cls(
            data_dirs=_string_list(profile["data_dirs"], "profile.data_dirs"),
            fallback_archives=_string_list(
                profile["fallback_archives"], "profile.fallback_archives"
            ),
            content=_string_list(profile["content"], "profile.content"),
            groundcover=_string_list(profile["groundcover"], "profile.groundcover"),
            encoding=str(profile.get("encoding") or ""),
            engine_vfs_dir=str(profile.get("engine_vfs_dir") or ""),
            resources=str(profile.get("resources") or ""),
            data_local=str(profile.get("data_local") or ""),
            config_files=list(profile.get("files") or []),
            content_report=dict(content_report),
            budget=dict(budget),
            warnings=warnings,
        )

    @classmethod
    def from_config(cls, config_dir: Path) -> "SourceProfile":
        from total_overhaul_mobile.inventory.config import load_profile

        model = load_profile(config_dir)
        files = [
            {
                "path": str(file.path),
                "sha256": file.sha256,
                "byte_size": file.byte_size,
                "encoding": file.encoding,
            }
            for file in model.files
        ]
        return cls(
            data_dirs=list(model.data_dirs),
            fallback_archives=list(model.fallback_archives),
            content=list(model.content),
            groundcover=list(model.groundcover),
            encoding=model.encoding,
            engine_vfs_dir=model.engine_vfs_dir,
            resources=model.resources,
            data_local=model.data_local,
            config_files=files,
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.data_dirs:
            errors.append("profile has no data directories")
        if not self.content:
            errors.append("profile has no content entries")
        if not self.encoding:
            errors.append("profile encoding is empty")
        for name in self.content + self.groundcover:
            if not name:
                errors.append("content/groundcover list contains an empty name")
        return errors

    def config_hashes(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for item in self.config_files:
            path = item.get("path")
            digest = item.get("sha256")
            if isinstance(path, str) and isinstance(digest, str):
                result[Path(path).name] = digest
        return result

    def effective_payload_bytes(self) -> int | None:
        value = self.budget.get("effective_payload_bytes")
        if isinstance(value, int) and value >= 0:
            return value
        return None

    def measurement_free_bytes(self) -> int | None:
        value = self.budget.get("free_space_bytes")
        if isinstance(value, int) and value >= 0:
            return value
        return None

    def digest(self) -> str:
        """Stable digest of the order-sensitive inputs used by the plan."""
        import json

        payload = json.dumps(
            {
                "data_dirs": self.data_dirs,
                "fallback_archives": self.fallback_archives,
                "content": self.content,
                "groundcover": self.groundcover,
                "encoding": self.encoding,
                "engine_vfs_dir": self.engine_vfs_dir,
                "data_local": self.data_local,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict:
        return {
            "data_dirs": list(self.data_dirs),
            "fallback_archives": list(self.fallback_archives),
            "content": list(self.content),
            "groundcover": list(self.groundcover),
            "encoding": self.encoding,
            "engine_vfs_dir": self.engine_vfs_dir,
            "resources": self.resources,
            "config_files": list(self.config_files),
            "budget": dict(self.budget),
            "warnings": list(self.warnings),
        }
