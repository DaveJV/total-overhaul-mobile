"""Read-only texture planning for the texture workstream.

The module classifies effective DDS winners by semantics, computes conservative
and conditional 1024 projections using byte-preserving top-mip stripping, and
estimates both on-disk and RGBA8-expanded runtime footprint.  It never
resamples pixels and never writes source assets; only the explicit results and
staging directories named by the caller are written.
"""

from .batch import BatchWorker, LayerLayout, OutputOverride
from .planner import PlanResult, PlanRow, build_plan, write_outputs
from .semantics import SemanticConfig, classify_semantic
from .strip import StripPlan, analyze_top_mip_strip, strip_top_mips

__all__ = [
    "BatchWorker",
    "LayerLayout",
    "OutputOverride",
    "PlanResult",
    "PlanRow",
    "SemanticConfig",
    "StripPlan",
    "analyze_top_mip_strip",
    "build_plan",
    "classify_semantic",
    "strip_top_mips",
    "write_outputs",
]
