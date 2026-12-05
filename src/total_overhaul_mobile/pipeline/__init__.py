"""Resumable, versioned build pipeline for the alpha profile.

The pipeline never invokes ADB.  It reads user-supplied paths, runs the
inventory, mobile-config, texture and packaging modules through their public
entry points, and writes every stage to a content-addressed directory under the
explicit staging root.  Transfer is a separate, explicit interface.
"""

from .build import BuildError, BuildResult, run_build
from .config import ConfigError, ResolvedConfig, load_config
from .stages import (
    CONTRACT_VERSION,
    STAGE_SCHEMA,
    StageContext,
    StageEngine,
    code_digest,
    stage_key,
)

__all__ = [
    "BuildError",
    "BuildResult",
    "CONTRACT_VERSION",
    "ConfigError",
    "ResolvedConfig",
    "STAGE_SCHEMA",
    "StageContext",
    "StageEngine",
    "code_digest",
    "load_config",
    "run_build",
    "stage_key",
]
