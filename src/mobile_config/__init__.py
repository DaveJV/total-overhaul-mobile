"""Mobile config generation for the Total Overhaul Android target.

Owned paths: ``src/mobile_config`` and ``tests/mobile_config``.  The module
reads inventory/compatibility evidence, preserves plugin and archive order,
and writes a validated plan to an explicit staging directory outside Git.  It
never modifies the source profile or the phone and never transforms assets.
"""

from .content import ContentPlan, build_content_plan
from .generate import (
    GenerateOptions,
    PlanBundle,
    PlanError,
    build_plan,
    write_outputs,
)
from .override import OverridePlan, build_override
from .paths import (
    PathMapping,
    TargetLayout,
    TargetPathError,
    build_layout,
    validate_relative_path,
    validate_target_root,
)
from .presets import (
    BALANCED,
    BATTERY,
    LIBGL_SHRINK_ENV,
    LIBGL_SHRINK_PREF,
    PRESETS,
    QUALITY,
    Preset,
    resolve_preset,
)
from .profile import SourceProfile
from .protocol import PerformanceProtocol, render_protocol_markdown
from .settings import BASELINE, SettingSpec, SettingsError, render_settings

__all__ = [
    "BASELINE",
    "BALANCED",
    "BATTERY",
    "ContentPlan",
    "GenerateOptions",
    "LIBGL_SHRINK_ENV",
    "LIBGL_SHRINK_PREF",
    "PRESETS",
    "OverridePlan",
    "PathMapping",
    "PerformanceProtocol",
    "PlanBundle",
    "PlanError",
    "Preset",
    "QUALITY",
    "SettingSpec",
    "SettingsError",
    "SourceProfile",
    "TargetLayout",
    "TargetPathError",
    "build_content_plan",
    "build_layout",
    "build_override",
    "build_plan",
    "render_protocol_markdown",
    "render_settings",
    "resolve_preset",
    "validate_relative_path",
    "validate_target_root",
    "write_outputs",
]
