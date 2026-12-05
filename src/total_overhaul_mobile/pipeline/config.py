"""Tool configuration precedence for the build pipeline.

Contract (alpha review C1):

* CLI flag > TOML file passed with ``--config`` > built-in default.
* No environment variables and no implicit discovery.
* Relative TOML paths resolve against the TOML file's directory; CLI paths
  resolve against the process working directory.
* Unknown or secret-looking keys are refused.
* Every resolved value records its source in ``resolved-config.json``.
* Build keys and deploy keys are separated so device-only values never enter a
  build stage key.

The module deliberately stays in the pipeline package for now; the integrator
owns the shared contract file and can move it when the namespace migration
lands.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

GIB = 1024**3


class ConfigError(ValueError):
    """Raised when a configuration file or override is invalid."""


# marker: default | type | path_root
_DEFAULTS: dict[str, Any] = {
    # source
    "source.config": None,
    "source.base_config": None,
    "source.mod_root": None,
    "source.settings": None,
    # generated layout / target game root (needed to build the config bundle)
    "layout.target_root": None,
    "layout.prefix": "mod-",
    # build policy
    "build.preset": "balanced",
    "build.engine": "andiweli-0.51.0-20",
    "build.texture_tier": 1024,
    "build.resolution": "native",
    "build.package": "com.ast.openmw",
    "build.budget_gib": 50.0,
    "build.reserve_gib": 10.0,
    "build.local_reserve_gib": 2.0,
    "build.atlas_policy": "pinned-required",
    "build.encoder": None,
    "build.verify_resume_hashes": False,
    "build.compatibility": None,
    "build.extra_files": [],
    # output
    "output.staging": None,
    # deploy-only
    "deploy.adb": None,
    "deploy.transport": None,
    "deploy.serial": None,
    "deploy.device_reserve_gib": 1.0,
    "deploy.verification": "sizes",
}

DEPLOY_KEYS = frozenset(
    key for key in _DEFAULTS if key.startswith("deploy.")
)

BUILD_KEYS = frozenset(_DEFAULTS) - DEPLOY_KEYS

_PATH_KEYS = frozenset(
    {
        "source.config",
        "source.base_config",
        "source.mod_root",
        "source.settings",
        "build.encoder",
        "build.compatibility",
        "output.staging",
        "deploy.adb",
    }
)

_FLOAT_KEYS = frozenset(
    {
        "build.budget_gib",
        "build.reserve_gib",
        "build.local_reserve_gib",
        "deploy.device_reserve_gib",
    }
)

_INT_KEYS = frozenset({"build.texture_tier"})
_BOOL_KEYS = frozenset({"build.verify_resume_hashes"})
_LIST_KEYS = frozenset({"build.extra_files"})

_ENUMS = {
    "build.preset": {"battery", "balanced", "quality"},
    "build.atlas_policy": {"pinned-required", "keep-original"},
    "deploy.transport": {"usb", "wireless"},
    "deploy.verification": {"sizes", "full"},
}

_SECRET_TOKENS = (
    "password",
    "secret",
    "token",
    "pairing_code",
    "pairing-code",
    "private_key",
    "private-key",
)

# Keys that are intentionally accepted but only meaningful when a deploy is
# requested.  A build must never read them.
REQUIRED_BUILD_KEYS = ("source.config", "layout.target_root", "output.staging")


def _secret_like(key: str) -> bool:
    lowered = key.lower()
    return any(token in lowered for token in _SECRET_TOKENS)


def _flatten(document: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in document.items():
        path = f"{prefix}{key}" if not prefix else f"{prefix}.{key}"
        if isinstance(value, dict):
            result.update(_flatten(value, path))
        else:
            result[path] = value
    return result


def _coerce(key: str, value: Any, *, label: str) -> Any:
    if key in _PATH_KEYS:
        if not isinstance(value, (str, os.PathLike)):
            raise ConfigError(f"{label}: {key} must be a non-empty path string")
        value = str(value)
        if not value.strip():
            raise ConfigError(f"{label}: {key} must be a non-empty path string")
        return value
    if key in _FLOAT_KEYS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{label}: {key} must be a number")
        number = float(value)
        if number < 0:
            raise ConfigError(f"{label}: {key} must not be negative")
        return number
    if key in _INT_KEYS:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{label}: {key} must be an integer")
        return value
    if key in _BOOL_KEYS:
        if not isinstance(value, bool):
            raise ConfigError(f"{label}: {key} must be a boolean")
        return value
    if key in _LIST_KEYS:
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ConfigError(f"{label}: {key} must be a list of strings")
        return list(value)
    if key in _ENUMS:
        if not isinstance(value, str) or value not in _ENUMS[key]:
            raise ConfigError(
                f"{label}: {key} must be one of {sorted(_ENUMS[key])}"
            )
        return value
    if not isinstance(value, str):
        raise ConfigError(f"{label}: {key} must be a string")
    return value


def _resolve_path(value: str, base: Path) -> str:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path
    return str(path.resolve())


def _resolve_extra_files(items: list[str], base: Path) -> list[str]:
    resolved: list[str] = []
    for item in items:
        if "=" not in item:
            raise ConfigError(
                f"build.extra_files entries must be TARGET_RELATIVE=SOURCE_PATH: {item!r}"
            )
        target, source = item.split("=", 1)
        resolved.append(f"{target}={_resolve_path(source, base)}")
    return resolved


@dataclass
class ResolvedConfig:
    values: dict[str, Any]
    sources: dict[str, str]
    config_path: str | None = None
    warnings: list[str] = field(default_factory=list)

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def path(self, key: str) -> Path | None:
        value = self.values.get(key)
        return Path(value) if isinstance(value, str) and value else None

    def require(self, key: str) -> Any:
        value = self.values.get(key)
        if value is None or value == "":
            raise ConfigError(
                f"missing required configuration key {key!r} "
                f"(pass it in --config or as a CLI option)"
            )
        return value

    def build_key_values(self) -> dict[str, Any]:
        return {key: self.values.get(key) for key in sorted(BUILD_KEYS)}

    def deploy_key_values(self) -> dict[str, Any]:
        return {key: self.values.get(key) for key in sorted(DEPLOY_KEYS)}

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "resolved-config-1",
            "config_path": self.config_path,
            "values": {key: self.values.get(key) for key in sorted(self.values)},
            "sources": {key: self.sources.get(key) for key in sorted(self.values)},
            "build_keys": sorted(BUILD_KEYS),
            "deploy_keys": sorted(DEPLOY_KEYS),
            "warnings": list(self.warnings),
        }


def load_config(
    config_path: str | Path | None,
    overrides: dict[str, Any] | None = None,
    *,
    cwd: str | Path | None = None,
) -> ResolvedConfig:
    """Resolve defaults, one TOML file and CLI overrides.

    ``overrides`` uses the same dotted keys as the flattened TOML document.
    Values are already relative to the caller's working directory.
    """

    working = Path(cwd) if cwd is not None else Path.cwd()
    values: dict[str, Any] = dict(_DEFAULTS)
    sources: dict[str, str] = {key: "default" for key in _DEFAULTS}
    warnings: list[str] = []
    file_dir = working
    resolved_config_path: str | None = None

    if config_path is not None:
        path = Path(config_path).expanduser()
        if not path.is_absolute():
            path = working / path
        path = path.resolve()
        if not path.is_file():
            raise ConfigError(f"configuration file does not exist: {path}")
        resolved_config_path = str(path)
        file_dir = path.parent
        try:
            document = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"cannot read {path}: {exc}") from exc
        if not isinstance(document, dict):
            raise ConfigError(f"{path}: top level must be a TOML table")
        flattened = _flatten(document)
        for key, value in flattened.items():
            if _secret_like(key):
                raise ConfigError(
                    f"{path}: key {key!r} looks like a secret; the tool never "
                    "stores pairing codes, passwords or tokens"
                )
            if key not in _DEFAULTS:
                raise ConfigError(f"{path}: unknown configuration key {key!r}")
            coerced = _coerce(key, value, label=str(path))
            if key in _PATH_KEYS and isinstance(coerced, str):
                coerced = _resolve_path(coerced, file_dir)
            if key == "build.extra_files":
                coerced = _resolve_extra_files(coerced, file_dir)
            values[key] = coerced
            sources[key] = "file"

    if overrides:
        for key, value in overrides.items():
            if value is None:
                continue
            if _secret_like(key):
                raise ConfigError(f"CLI key {key!r} looks like a secret")
            if key not in _DEFAULTS:
                raise ConfigError(f"unknown CLI configuration key {key!r}")
            coerced = _coerce(key, value, label="CLI")
            if key in _PATH_KEYS and isinstance(coerced, str):
                coerced = _resolve_path(coerced, working)
            if key == "build.extra_files":
                coerced = _resolve_extra_files(coerced, working)
            values[key] = coerced
            sources[key] = "cli"

    for key in ("source.config", "layout.target_root", "output.staging"):
        if values.get(key) in (None, ""):
            warnings.append(f"{key} is not configured")

    return ResolvedConfig(
        values=values,
        sources=sources,
        config_path=resolved_config_path,
        warnings=warnings,
    )
