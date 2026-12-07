# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the portable beta package.

Both executables share one COLLECT output and one _internal runtime directory.
The package .py sources are added as data so that a frozen run computes the same
pipeline code digest as a source run of the same commit.

Build with tools/windows/build.ps1.  Arguments after ``--`` are:
  --version <version>
  --dist-name <folder name>
  --tom-version-file <path>
  --gui-version-file <path>
"""

import argparse
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

sys.path.insert(0, os.path.dirname(SPEC))
from build_support import package_sources  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--version", required=True)
parser.add_argument("--dist-name", required=True)
parser.add_argument("--tom-version-file", required=True)
parser.add_argument("--gui-version-file", required=True)
args = parser.parse_args()

repo_root = Path(SPECPATH).resolve().parents[1]
src_root = repo_root / "src"
package_root = src_root / "total_overhaul_mobile"
cli_entry = Path(SPECPATH) / "cli_entry.py"
gui_entry = Path(SPECPATH) / "gui_entry.py"

for required in (cli_entry, gui_entry):
    if not required.is_file():
        raise SystemExit(f"missing frozen entry point: {required}")

for version_file in (args.tom_version_file, args.gui_version_file):
    if not Path(version_file).is_file():
        raise SystemExit(f"missing version resource: {version_file}")

datas = package_sources(package_root)
if not datas:
    raise SystemExit(f"no package sources found under {package_root}")

# The GUI theme (sv-ttk, pyproject.toml dependencies / docs/release-beta.md
# A2) ships its own Tcl scripts and spritesheet images as package data.
# PyInstaller's import analysis collects the pure-Python module automatically
# because gui/style.py imports it, but non-.py data is never collected
# implicitly, and no pyinstaller-hooks-contrib hook exists for it.
sv_ttk_datas = collect_data_files("sv_ttk")
if not sv_ttk_datas:
    raise SystemExit("sv_ttk is not installed in the build environment; see tools/windows/requirements-build.txt")
datas = datas + sv_ttk_datas

common = dict(
    pathex=[str(src_root)],
    binaries=[],
    datas=datas,
    hiddenimports=["sv_ttk"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tests", "pytest", "PyInstaller", "setuptools", "pip", "wheel"],
    noarchive=False,
    optimize=0,
)


def analyze(entry):
    options = dict(common)
    options["datas"] = list(datas)
    options["excludes"] = list(common["excludes"])
    return Analysis([str(entry)], **options)


cli_analysis = analyze(cli_entry)
gui_analysis = analyze(gui_entry)

cli_pyz = PYZ(cli_analysis.pure)
gui_pyz = PYZ(gui_analysis.pure)

cli_exe = EXE(
    cli_pyz,
    cli_analysis.scripts,
    [],
    exclude_binaries=True,
    name="tom",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory="_internal",
    version=args.tom_version_file,
)

gui_exe = EXE(
    gui_pyz,
    gui_analysis.scripts,
    [],
    exclude_binaries=True,
    name="TotalOverhaulMobile",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory="_internal",
    version=args.gui_version_file,
)

coll = COLLECT(
    cli_exe,
    cli_analysis.binaries,
    cli_analysis.datas,
    gui_exe,
    gui_analysis.binaries,
    gui_analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=args.dist_name,
)
