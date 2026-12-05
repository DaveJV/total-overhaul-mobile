"""Parser for OpenMW ``openmw.cfg`` and ``settings.cfg`` files.

Syntax follows the pinned engine parser (``components/files/configfileparser.cpp``,
identical in 0.51.0 and 0.52 RC2):

* ``#`` starts a comment only when it is the first non-blank character of a
  line; a ``#`` later in the line is part of the value.
* ``name = value`` with surrounding whitespace trimmed.  Values keep inner
  whitespace and are not quote-stripped by the parser; ``openmw.cfg`` quotes
  Windows paths and the engine's ``MaybeQuotedPath`` validator removes one pair
  of surrounding double quotes.
* ``[section]`` sets a prefix for settings files; repeated keys accumulate for
  multi-valued options such as ``data`` and ``content``.
* Blank lines and lines without ``=`` outside a recognised structure are
  ignored only when blank; anything else is a syntax error.

Unknown keys are retained so nothing is silently dropped.  The parser is
read-only and never rewrites a file.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


class ConfigError(ValueError):
    """Raised for a line the engine parser would reject."""


@dataclass
class ConfigFile:
    path: Path
    sha256: str
    byte_size: int
    encoding: str
    entries: list[tuple[str, str]] = field(default_factory=list)
    settings: dict[tuple[str, str], str] = field(default_factory=dict)


@dataclass
class ConfigModel:
    """Effective configuration assembled from one or more config files."""

    files: list[ConfigFile] = field(default_factory=list)
    data_dirs: list[str] = field(default_factory=list)
    fallback_archives: list[str] = field(default_factory=list)
    content: list[str] = field(default_factory=list)
    groundcover: list[str] = field(default_factory=list)
    data_local: str = ""
    resources: str = ""
    engine_vfs_dir: str = ""
    encoding: str = ""
    unknown: list[tuple[str, str]] = field(default_factory=list)

    def sha256_of(self, name: str) -> str | None:
        for file in self.files:
            if file.path.name.lower() == name.lower():
                return file.sha256
        return None

    def as_dict(self) -> dict:
        return {
            "files": [
                {
                    "path": str(file.path),
                    "sha256": file.sha256,
                    "byte_size": file.byte_size,
                    "encoding": file.encoding,
                }
                for file in self.files
            ],
            "data_dirs": list(self.data_dirs),
            "fallback_archives": list(self.fallback_archives),
            "content": list(self.content),
            "groundcover": list(self.groundcover),
            "data_local": self.data_local,
            "resources": self.resources,
            "engine_vfs_dir": self.engine_vfs_dir,
            "encoding": self.encoding,
            "unknown": [list(item) for item in self.unknown],
        }


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def read_config_text(path: Path) -> tuple[str, bytes, str]:
    """Read a config file, honouring a UTF-8 BOM and the declared encoding.

    Returns ``(text, raw_bytes, encoding)``.  Undecodable bytes raise
    ``ConfigError`` rather than being replaced, because a lossy decode would
    corrupt paths.
    """
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8"), raw, "utf-8-sig"
    try:
        return raw.decode("utf-8"), raw, "utf-8"
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path}: not valid UTF-8: {exc}") from exc


def iter_config_entries(text: str, *, allow_sections: bool = True) -> Iterable[tuple[str, str]]:
    """Yield ``(key, value)`` pairs with engine section-prefix semantics."""
    prefix = ""
    for number, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            if not allow_sections:
                raise ConfigError(f"line {number}: unexpected section {stripped!r}")
            prefix = stripped[1:-1]
            if prefix and not prefix.endswith("."):
                prefix += "."
            continue
        if "=" not in stripped:
            raise ConfigError(f"line {number}: unrecognised line {stripped!r}")
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ConfigError(f"line {number}: empty key")
        yield (prefix + key, value)


def parse_config_file(
    path: Path,
    *,
    allow_sections: bool = True,
    split_sections: bool = False,
) -> ConfigFile:
    """Parse one config file.

    ``split_sections`` additionally indexes entries as
    ``(section, setting) -> value`` (the ``settings.cfg`` view).  Values are
    kept verbatim apart from surrounding whitespace; quote stripping for paths
    happens when the option is consumed.
    """
    text, raw, encoding = read_config_text(path)
    file = ConfigFile(
        path=path,
        sha256=hashlib.sha256(raw).hexdigest(),
        byte_size=len(raw),
        encoding=encoding,
    )
    for key, value in iter_config_entries(text, allow_sections=allow_sections):
        file.entries.append((key, value))
        if split_sections:
            section, _, setting = key.partition(".")
            if setting:
                file.settings[(section, setting)] = value
    return file


def parse_openmw_cfg(path: Path) -> ConfigModel:
    """Parse ``openmw.cfg`` into the effective ordered lists."""
    file = parse_config_file(path, allow_sections=False)
    return _model_from_files([file])


def _resolve_relative(value: str, base: Path) -> str:
    if not value or value.startswith("?"):
        return value
    candidate = Path(value)
    if candidate.is_absolute():
        return value
    return str(base / candidate)


def _model_from_files(files: list[ConfigFile]) -> ConfigModel:
    model = ConfigModel(files=files)
    for file in files:
        for key, value in file.entries:
            if key == "data":
                model.data_dirs.append(_resolve_relative(_strip_quotes(value), file.path.parent))
            elif key == "data-local":
                model.data_local = _strip_quotes(value)
            elif key == "fallback-archive":
                model.fallback_archives.append(_strip_quotes(value))
            elif key == "content":
                model.content.append(_strip_quotes(value))
            elif key == "groundcover":
                model.groundcover.append(_strip_quotes(value))
            elif key == "resources":
                model.resources = _strip_quotes(value)
            elif key == "encoding":
                model.encoding = value
            else:
                model.unknown.append((key, value))
    return model


def _resolve_token(value: str, tokens: dict[str, str]) -> str:
    """Resolve an OpenMW ``?token?`` path prefix (``?userdata?data``)."""
    if not value.startswith("?"):
        return value
    end = value.find("?", 1)
    if end <= 0:
        return value
    name = value[: end + 1]
    if name not in tokens:
        return value
    base = tokens[name]
    suffix = value[end + 1 :]
    if not suffix:
        return base
    return str(Path(base) / suffix)


def load_profile(
    config_dir: Path,
    *,
    base_config: Path | None = None,
    userdata_dir: Path | None = None,
    include_settings: bool = True,
) -> ConfigModel:
    """Load the effective profile from an optional base config and the user config.

    The engine loads the installation ``openmw.cfg`` first and the user
    ``openmw.cfg`` second, appending list values; the command line then appends
    ``data-local`` and the engine prepends ``<resources>/vfs``.  Token paths
    (``?userdata?``, ``?userconfig?``, ``?local?``, ``?global?``) are resolved
    the same way.
    """
    user_config = config_dir / "openmw.cfg"
    if not user_config.is_file():
        raise FileNotFoundError(user_config)
    files: list[ConfigFile] = []
    if base_config is not None and base_config.is_file():
        files.append(parse_config_file(base_config, allow_sections=False))
    files.append(parse_config_file(user_config, allow_sections=False))
    model = _model_from_files(files)

    tokens = {
        "?userdata?": str(userdata_dir or config_dir),
        "?userconfig?": str(config_dir),
        "?local?": str(base_config.parent if base_config else config_dir),
        "?global?": str(base_config.parent if base_config else config_dir),
    }
    model.data_dirs = [_resolve_token(item, tokens) for item in model.data_dirs]
    if model.data_local:
        model.data_local = _resolve_token(model.data_local, tokens)

    resources_base = config_dir
    if base_config is not None:
        resources_base = base_config.parent
    if not model.resources:
        model.resources = "resources"
    resources_path = Path(model.resources)
    if not resources_path.is_absolute():
        resources_path = resources_base / resources_path
    model.engine_vfs_dir = str(resources_path / "vfs")

    settings = config_dir / "settings.cfg"
    if include_settings and settings.is_file():
        files.append(parse_config_file(settings, split_sections=True))
    return model
