"""``workspace.json`` and a minimal TOML writer for the documented key set.

No tkinter import here. Round-trip tested against the real
``pipeline.config.load_config`` in tests/gui/test_workspace.py (AC7).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

WORKSPACE_SCHEMA = "tom-gui-workspace-1"


@dataclass
class WorkspaceState:
    schema: str = WORKSPACE_SCHEMA
    config_path: str | None = None
    last_build_result: dict[str, Any] | None = None
    last_deploy_report: dict[str, Any] | None = None
    resume_offered: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "config_path": self.config_path,
            "last_build_result": self.last_build_result,
            "last_deploy_report": self.last_deploy_report,
            "resume_offered": self.resume_offered,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "WorkspaceState":
        return cls(
            schema=str(data.get("schema", WORKSPACE_SCHEMA)),
            config_path=data.get("config_path"),
            last_build_result=data.get("last_build_result"),
            last_deploy_report=data.get("last_deploy_report"),
            resume_offered=bool(data.get("resume_offered", False)),
        )


def load(path: str | Path) -> WorkspaceState | None:
    path = Path(path)
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return WorkspaceState.from_json(data)


def save(path: str | Path, state: WorkspaceState) -> None:
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(state.to_json(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def _quote_toml_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    if isinstance(value, str):
        return _quote_toml_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise TypeError(f"unsupported TOML value type: {type(value)!r}")


def write_toml(path: str | Path, values: dict[str, Any]) -> None:
    """Write dotted keys (``source.config``) as nested ``[source]`` tables.

    Keys with a ``None`` value are omitted, matching the CLI/file precedence
    rule that an absent key falls back to the built-in default
    (pipeline/config.py's ``_DEFAULTS``).
    """

    tables: dict[str, dict[str, Any]] = {}
    for dotted_key, value in values.items():
        if value is None:
            continue
        table, _, key = dotted_key.rpartition(".")
        tables.setdefault(table, {})[key] = value

    lines: list[str] = []
    for table in sorted(tables):
        if table:
            lines.append(f"[{table}]")
        for key in sorted(tables[table]):
            lines.append(f"{key} = {_toml_value(tables[table][key])}")
        lines.append("")

    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    temp.replace(path)
