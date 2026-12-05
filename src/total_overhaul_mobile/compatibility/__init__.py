"""Android target compatibility audit (G0.5).

Read-only analysis of an installed OpenMW profile against a pinned Android
engine build. No device writes, installs or conversions happen here.
"""

from .audit import (
    AuditResult,
    ConfigScan,
    DdsScan,
    LuaScan,
    MediaScan,
    assess,
    check_content_paths,
    read_openmw_cfg,
    scan_dds,
    scan_lua,
    scan_media,
)
from .model import Capability, Evidence, Finding, Status
from .profiles import ANDIWELI_051_020, PC_052, EngineProfile
from .report import render_markdown

__all__ = [
    "ANDIWELI_051_020",
    "PC_052",
    "AuditResult",
    "Capability",
    "ConfigScan",
    "DdsScan",
    "EngineProfile",
    "Evidence",
    "Finding",
    "LuaScan",
    "MediaScan",
    "Status",
    "assess",
    "check_content_paths",
    "read_openmw_cfg",
    "render_markdown",
    "scan_dds",
    "scan_lua",
    "scan_media",
]
