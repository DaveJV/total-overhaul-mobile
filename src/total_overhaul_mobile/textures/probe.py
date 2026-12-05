"""Probe locally installed texture tools without installing anything.

The planner does not require an encoder.  This probe exists so the report can
state whether a later, explicitly approved sample transform could use a local
tool, and so missing tools are never silently assumed.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess

_TOOLS = (
    ("texconv", ("texconv", "texconv.exe")),
    ("compressonator", ("CompressonatorCLI", "compressonatorcli", "CompressonatorCLI.exe")),
    ("basisu", ("basisu", "basisu.exe")),
    ("nvcompress", ("nvcompress", "nvcompress.exe")),
    ("nvtt_export", ("nvtt_export", "nvtt_export.exe")),
    ("magick", ("magick", "magick.exe")),
    ("ffmpeg", ("ffmpeg", "ffmpeg.exe")),
    ("crunch", ("crunch", "crunch.exe")),
)

_PYTHON_MODULES = ("PIL", "imageio", "numpy", "texture2ddecoder", "wand")


def _version(command: str) -> str | None:
    for argument in ("--version", "-version"):
        try:
            result = subprocess.run(
                [command, argument],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        output = (result.stdout or result.stderr or "").strip().splitlines()
        if output:
            return output[0][:200]
    return None


def probe_tools() -> dict:
    tools = {}
    for name, candidates in _TOOLS:
        resolved = None
        for candidate in candidates:
            resolved = shutil.which(candidate)
            if resolved:
                break
        tools[name] = {
            "available": bool(resolved),
            "path": resolved,
            "version": _version(resolved) if resolved else None,
        }
    modules = {
        name: bool(importlib.util.find_spec(name))
        for name in _PYTHON_MODULES
    }
    return {
        "tools": tools,
        "python_modules": modules,
        "note": "Probe only; nothing was installed or executed against source assets.",
    }
