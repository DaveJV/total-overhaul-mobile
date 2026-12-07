# Windows portable package build (W3)

Build tooling for the v0.2.0-beta one-dir package. Nothing here runs at
application runtime. The package ships `TotalOverhaulMobile.exe`,
`tom.exe`, and one `_internal/` runtime.

## Preconditions

- CPython 3.13 x64 from python.org. The exact patch version is recorded in the
  build record.
- Network access to PyPI for the pinned, hashed build wheel set. This includes
  `sv-ttk` 2.6.1, the GUI's one runtime dependency (the Sun Valley theme);
  everything else installed is build-time tooling only.
- An output directory outside the repository. `build.ps1` refuses an output
  path inside it.
- Owner decision D5: a project `LICENSE` file at the repository root. A full
  build refuses to run with `license_missing` until it exists. The skeleton
  and check-only mode do not require it.

## Check the skeleton without building

```powershell
powershell -NoProfile -ExecutionPolicy Bypass `
    -File tools\windows\build.ps1 -Out C:\out\tom-beta -CheckOnly
python tools\windows\selfcheck.py
```

`-CheckOnly` validates the pinned requirements, spec shape, source-data
selection, external output path, and every release gate. It prints final gates
that are still pending and exits 0 when the skeleton itself is valid. A full
build always requires all final gates.

## Build

```powershell
powershell -NoProfile -ExecutionPolicy Bypass `
    -File tools\windows\build.ps1 -Out C:\out\tom-beta
```

The script:

1. Verifies `project.version`, `__version__`, and `tom --version` agree, the GUI
   entry point exists, and `LICENSE` exists.
2. Creates a throwaway virtual environment under `%TEMP%` outside the repo and
   installs `requirements-build.txt` with `--require-hashes`.
3. Generates the two version resources from the package version.
4. Builds both executables into one COLLECT folder with no UPX, excluding tests
   and build-only packages, and adds every package `.py` source as data under
   `_internal/total_overhaul_mobile/`.
5. Copies `README-FIRST.txt`, `LICENSE.txt`, and the third-party notices
   collected from the build interpreter and PyInstaller distribution.
6. Runs the layout, notices, distribution-policy, and source-digest smoke checks.
7. Creates the zip, writes `build-record.json` and `SHA256SUMS.txt` next to the
   package, and checks the zip contents again.

Outputs are never committed. The build is unsigned; no signing or publication
is performed.

## Output layout

```text
C:\out\tom-beta\
  TotalOverhaulMobile-0.2.0b1-win-x64\
    TotalOverhaulMobile.exe
    tom.exe
    README-FIRST.txt
    LICENSE.txt
    notices\
      THIRD-PARTY-NOTICES.txt
      Python-LICENSE.txt
      Tcl-Tk-license.terms
      PyInstaller-COPYING.txt
      sv_ttk-LICENSE.txt
    _internal\
      total_overhaul_mobile\...  (package .py sources for the code digest)
      ...                         (Python runtime, Tcl/Tk, extension modules)
  TotalOverhaulMobile-0.2.0b1-win-x64.zip
  build-record.json
  SHA256SUMS.txt
```

## Notices and licensing

The notices are copied from the actual build inputs, not retyped:

- `LICENSE.txt` from the CPython installation.
- `license.terms` from the Tcl/Tk files under its `tcl/` directory.
- `COPYING.txt` from the installed PyInstaller distribution. It contains the
  GPLv2-or-later terms and the PyInstaller bootloader exception.
- `LICENSE` from the installed `sv_ttk` distribution (MIT).

If any source is missing, `notices` fails closed with `notice_missing`; the
build never ships a package with an empty notices folder. Project-code license
text is not invented. D5 supplies it before the final zip.

## Version fields

W1a owns `src/total_overhaul_mobile/__init__.py` (`__version__`). W3 owns
`pyproject.toml` (`project.version`). Both are `0.2.0b1` in the integrated
candidate; `build.ps1` fails with `version_mismatch` until they agree with
`tom --version`. The version resource and zip folder name use that same value.

## Focused checks

```powershell
python tools/windows/selfcheck.py
```

Covers version tuples and the version resource, requirement pinning, spec
shape, source-data layout, preflight, notice collection, build records, and the
frozen smoke checker against synthetic packages. It does not install
PyInstaller or build an executable.

## Not in scope

- A full packaged build before integration.
- Publishing, tagging, uploading, signing, auto-update, or an installer.
- Bundling Morrowind, the overhaul, OpenMW, texconv, or platform-tools.
- Real device transfer or runtime certification.
