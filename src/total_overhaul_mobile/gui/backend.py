"""Bridges the wizard's ``WizardState`` to the real pipeline configuration.

No parallel config contract: every override key here is one
``pipeline.config`` already defines, and ``load_config`` runs the same
validation and precedence rules the CLI uses (docs/contract.md). This module
only maps GUI fields to those dotted keys and never bypasses a check;
``write_workspace_config`` writes exactly that same mapping to
``<workspace>/config.toml`` through ``gui.workspace.write_toml`` (A4, AC7),
the one GUI-session side effect that makes it reproducible with
``tom.exe build --config``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..pipeline.config import ResolvedConfig, load_config
from . import model as model_mod
from . import workspace as workspace_mod


def state_to_overrides(state: model_mod.WizardState) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    if state.sources_config is not None:
        overrides["source.config"] = str(state.sources_config)
    if state.sources_base_config is not None:
        overrides["source.base_config"] = str(state.sources_base_config)
    if state.sources_mod_root is not None:
        overrides["source.mod_root"] = str(state.sources_mod_root)
    if state.sources_settings is not None:
        overrides["source.settings"] = str(state.sources_settings)
    if state.output_staging is not None:
        overrides["output.staging"] = str(state.output_staging)
    if state.output_target_root:
        overrides["layout.target_root"] = state.output_target_root
    if state.output_preset:
        overrides["build.preset"] = state.output_preset
    if state.clearance_path is not None:
        overrides["build.compatibility"] = str(state.clearance_path)
    if state.atlas_policy is not None:
        overrides["build.atlas_policy"] = state.atlas_policy
    if state.texconv_path is not None:
        overrides["build.encoder"] = str(state.texconv_path)
    if state.adb_path is not None:
        overrides["deploy.adb"] = str(state.adb_path)
    if state.device_transport is not None:
        overrides["deploy.transport"] = state.device_transport
    if state.device_serial is not None:
        overrides["deploy.serial"] = state.device_serial
    if state.transfer_verification:
        overrides["deploy.verification"] = state.transfer_verification
    return overrides


def resolve_config(state: model_mod.WizardState) -> ResolvedConfig:
    return load_config(None, state_to_overrides(state))


def clearance_output_path(state: model_mod.WizardState) -> Path:
    if state.workspace is None:
        raise ValueError("workspace is required before an audit can run")
    return state.workspace / "clearance.json"


def workspace_config_path(state: model_mod.WizardState) -> Path:
    if state.workspace is None:
        raise ValueError("workspace is required before a config can be written")
    return state.workspace / "config.toml"


def write_workspace_config(state: model_mod.WizardState) -> Path:
    """Writes the same dotted keys ``resolve_config`` resolves in memory to
    ``<workspace>/config.toml`` (A4, AC7): the GUI session must stay
    reproducible with ``tom.exe build --config`` and that file."""

    path = workspace_config_path(state)
    workspace_mod.write_toml(path, state_to_overrides(state))
    return path
