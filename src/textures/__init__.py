"""Read-only texture planning for the texture workstream.

The module classifies effective DDS winners by semantics, projects conservative
1024/2048 dimension tiers with mip preservation, and estimates both on-disk and
RGBA8-expanded runtime footprint.  It never transforms or writes source assets;
only the explicit results and staging directories named by the caller are
written.
"""

from .planner import PlanResult, PlanRow, build_plan, write_outputs
from .semantics import SemanticConfig, classify_semantic
from .sizing import projection_for_tier

__all__ = [
    "PlanResult",
    "PlanRow",
    "SemanticConfig",
    "build_plan",
    "classify_semantic",
    "projection_for_tier",
    "write_outputs",
]
