# Frozen package smoke checks

`smoke.py` checks a built one-dir package or zip against the source tree. It is
build evidence, not a unit test area. It never contacts a device and never
touches game or mod data.

## Focused check now (no packaged build)

```powershell
python tools/windows/selfcheck.py
python tests/frozen/smoke.py --package <synthetic-folder> --source . --version 0.2.0b1 --layout-only
```

`tools/windows/selfcheck.py` creates its own synthetic package folder, so the
second command is only needed when inspecting a folder by hand.

## Post-build checks (after W1a, W1b, W2 and D5)

Extracted folder:

```powershell
python tests/frozen/smoke.py --package C:\out\TotalOverhaulMobile-0.2.0b1-win-x64 `
    --source . --version 0.2.0b1
```

Zip:

```powershell
python tests/frozen/smoke.py --zip C:\out\TotalOverhaulMobile-0.2.0b1-win-x64.zip `
    --source . --version 0.2.0b1
```

Optional packaged build-only check with disposable fixtures:

```powershell
python tests/frozen/smoke.py --package C:\out\TotalOverhaulMobile-0.2.0b1-win-x64 `
    --source . --version 0.2.0b1 `
    --build-config <disposable-synthetic.toml> --build-staging <disposable-staging>
```

## What is checked

- One top-level `TotalOverhaulMobile-<version>-win-x64` folder in the zip.
- `tom.exe` and `TotalOverhaulMobile.exe`, `README-FIRST.txt`, `LICENSE.txt`,
  and the three copied third-party license files plus the notices index.
- Package `.py` sources under `_internal/total_overhaul_mobile/` and no
  `tests` path inside `_internal`.
- Source and frozen `code_digest` values are non-empty and identical.
- No game, mod, engine, texconv, platform-tools, or extra `.exe` file.
- `tom.exe --version` equals the expected version and
  `TotalOverhaulMobile.exe --self-test` exits 0 (unless `--layout-only`).
- Optional packaged `tom.exe build` returns the `tom-build-result-1` schema with
  `transfer_performed: false` and `runtime_verified: false`.

Executables are started with `PYTHONPATH`, `PYTHONHOME`, and Python directories
removed from `PATH`, so a successful run does not depend on Python being on the
child path. The checking script itself still runs on the build host.

## Acceptance mapping

| Criterion | Evidence from this area |
|---|---|
| AC5 | Optional `--build-config` build-only run with no ADB; manual flow uses the same frozen `tom.exe`. |
| AC8 | `tom.exe --version`, GUI `--self-test`, and the optional build run with Python removed from the child path. |
| AC9 frozen side | `code_digest_match` between `src/total_overhaul_mobile` and `_internal/total_overhaul_mobile`. |
| AC11 | `distribution_policy`, required notices, and zip top-level folder checks. |

## Not covered here

- Device selection, ADB dry run, apply, or verification. Those need the
  integration fake-adb fixture and are run outside this script.
- Real game data, real devices, or runtime verification.
- The full regression suite. The integrator runs that once on the merged
  candidate.
- A Windows profile with no Python at all. The child processes prove no Python
  dependency, but the checker needs Python; run the executables directly in a
  Windows Sandbox profile and record the result separately.
