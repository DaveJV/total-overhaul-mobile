# v0.2.0-beta release specification (planning)

Status: plan only. Nothing in this document is implemented. Baseline is the published tag `v0.1.0-alpha` (`cbbefb5`). Package version for the beta is `0.2.0b1`.

[release-alpha.md](release-alpha.md), [design.md](design.md) and [contract.md](contract.md) remain normative. This document adds a Windows GUI and a portable package on top of them. Where this document is silent, the alpha rules apply unchanged.

## 1. Objective and scope

Ship a portable Windows x64 setup wizard that drives the existing conversion and deployment backend, so a user without a Python installation can go from an installed Total Overhaul profile to a build-only bundle, a manual-transfer bundle, or a USB or wireless ADB deployment.

In scope:

- A GUI wizard (`TotalOverhaulMobile.exe`) and a frozen CLI (`tom.exe`) in one portable one-dir folder, with a bundled Python runtime.
- Additive backend hooks the GUI needs: build progress and cooperative cancellation, input preflight, `adb connect`, and frozen-build code digests.
- Folder and input validation, explicit device selection, progress, cancel and resume, and an error message catalog.
- Packaging scripts, smoke checks and user documentation for the GUI.

Out of scope (unchanged from alpha, or deferred):

- Any rewrite or behavior change of the backend or the existing `tom` commands. Existing flags, outputs, exit codes, schemas and stage keys stay compatible.
- Bundling, downloading or rehosting Morrowind, the overhaul, OpenMW, texconv or Android platform-tools.
- An installer, auto-update, registry writes, admin elevation, telemetry or network access other than ADB.
- New texture tiers, media transforms, BSA repacking, save migration, other devices as tested targets.
- Handling wireless pairing codes (see decision D3).
- Publishing, tagging or uploading anything (see decision D2).

## 2. Assumptions

- A1. "No rewrite" allows additive, backward-compatible parameters and helpers in the backend. Every such change has a default that preserves alpha behavior and is covered by a focused test.
- A2. The runtime stays standard-library only. The GUI uses `tkinter`/`ttk`, which ships with the python.org Windows build. PyInstaller is a build-time tool only and is never imported at runtime.
- A3. "Source-only distribution policy" means the project distributes only its own code plus the Python runtime and the PyInstaller bootloader needed to run it. No third-party game, mod, engine or tool binary is ever included. Generated outputs, logs and local paths never enter Git. Whether the portable zip is published is decision D2.
- A4. The GUI is a front end that writes the same TOML configuration the CLI reads (C1 precedence unchanged). A GUI session is always reproducible with `tom.exe` and that TOML.
- A5. Target engine, reference device and the 1024 tier are unchanged from alpha.

## 3. UX flow

The wizard is a linear sequence of steps with Back/Next. Next is enabled only when the current step validates. Every step shows what is read-only and what will be written.

| Step | Purpose | Key validation and behavior |
|---|---|---|
| 0. Workspace | Create or open a workspace folder that holds the generated TOML, `workspace.json`, logs and (by default) staging. | Must be writable, outside any Git repository, outside the source game and mod trees. Opening an existing workspace offers Resume when stage records or a deploy journal exist; it never auto-starts. States that the user supplies the game and the overhaul. |
| 1. Sources | Select `openmw.cfg` (or its folder); optional base config, mod root, PC `settings.cfg`. | Parsed with the existing inventory config parser. Shows data-dir count, content and groundcover counts, missing data dirs, unsafe or overlong paths (C4 `paths.check`). No candidate is used without explicit confirmation. |
| 2. Inputs | Compatibility clearance JSON; atlas policy (`pinned-required` or `keep-original`); texconv path when required. | Clearance loads via `CompatibilityClearance.load`; unresolved items are listed. texconv SHA-256 is checked against the pinned value before Next. |
| 3. Output | Staging folder, target root (default `/storage/emulated/0/TOM/OpenMW`), preset. | Staging outside repo and source trees; free space against budget plus `local_reserve_gib`; Windows long-path status reported. |
| 4. Workflow | Choose one: Build only, Build + manual transfer, Build + USB ADB, Build + wireless ADB. | Four equal-weight options, none preselected. USB and wireless appear side by side with the same wording and the same later steps. |
| 5. Review | Summary of every value and its source; path of the generated TOML; the equivalent `tom.exe` commands. | Writing the TOML is the only side effect. |
| 6. Build | Runs `run_build`. Stage list with state (pending, resumed, running, done, failed), current-stage counters where the stage reports them, overall elapsed time. | Cancel requests cooperative stop; see section 5. Warnings and limitations are shown verbatim. |
| 7. Result | Bundle path, file and byte counts, payload digest, warnings, limitations, `transfer performed: no`, `runtime verified: no`. | Manual workflow opens the generated manual-transfer instructions and launcher settings. Build-only ends here. |
| 8. Device | ADB path (user-supplied platform-tools, version 30.0.0 or newer), transport instructions, device list, explicit selection, preflight. | See section 4. |
| 9. Transfer | Verification choice (`sizes` default, `full` opt-in), then apply. Progress in batches, files and bytes. | Recognized-installation replacement shows the backend's exact prompt in a modal dialog; default button is Cancel. |
| 10. Done | Route, target, game root, config root, verification achieved, `runtime verified: no`, launcher game folder and arguments. | Copy buttons for paths and arguments. |

Layout criteria: usable at 1024x640 and at 150% scaling without clipped controls; long paths elide in the middle with the full value in a tooltip and copy action; non-ASCII paths render correctly; keyboard navigation and visible focus on every control.

## 4. Device selection and transports

USB and wireless are one implementation (alpha C5). The GUI adds no transport-specific logic beyond instructions and an optional connect action.

- The list comes from the existing `devices.discover`. Each row shows serial or `host:port`, route (usb or wireless), state, model. Rows in `unauthorized`, `offline` or ambiguous states are shown but not selectable, with the reason and the fix.
- Nothing is preselected, including when exactly one device is present. Refresh is manual.
- After selection the GUI reads the device identity with the existing `device_identity` and requires a confirmation checkbox naming the model and serial before preflight.
- Preflight is the existing `--dry-run` path: identity, target app, free bytes minus reserve, target ownership, recognized installation. No write occurs.
- USB instructions: enable developer options and USB debugging, connect, accept the RSA prompt, Refresh.
- Wireless instructions: enable Wireless debugging, run `adb pair <host:port>` in the user's own terminal (the GUI shows the command without any code), then use the GUI Connect field (`adb connect host:port`, no secret) or connect from the terminal, then Refresh.
- The configured transport is enforced against the selected row, as in alpha. The GUI never switches route, never enables debugging, never persists any pairing data.
- `--wsa-test-identity` is not exposed in the GUI.

## 5. Progress, cancel and resume

- Build progress: `run_build` gains optional `progress` and `cancel` parameters. Events are `stage_started`, `stage_finished` (with `resumed`), and `items` (done and total) from stages that already iterate over files (textures, assembly). Other stages report started/finished only; the GUI shows an indeterminate bar for them rather than an estimate.
- Build cancel: checked at stage boundaries and between files in textures and assembly. Cancellation raises `BuildError("cancelled", ...)`; the interrupted stage stays `partial` and the existing stage keys and assembly state make the rerun resume. No new resume mechanism is introduced.
- Deploy progress and cancel use the existing `Progress` callback and `cancel` event. A cancelled deploy reports `cancelled` and resumes from the existing journal.
- Closing the window during a job requests cancel, waits up to a bounded time for the worker to reach a checkpoint, then asks the user whether to keep waiting or exit. Exiting mid-file relies on the same interruption recovery as a killed CLI process.
- Resume: reopening a workspace reads `workspace.json` and the stage records. Resume reruns the same TOML with `resume=True`. Changed inputs invalidate stages exactly as in alpha and the GUI says which stage reran and why.

## 6. Error messages

- A catalog maps each `BuildError`, `DeployError`, `ConfigError`, `ManifestError`, `DeviceError`, `AdbError`, `PlanRefused`, `TransferRefused` and `TransportError` code to: a one-line title, what happened, what was not changed (source and phone state), and the next action. Raw code and detail are always available under Details with a Copy button.
- Unknown codes fall back to code plus detail; they never show a traceback in the main view. Unexpected exceptions are written with traceback to the workspace log and shown as "internal error" with the log path.
- An automated test asserts that every error code string raised in `src/` has a catalog entry.
- Logs stay in `<workspace>/logs/`. They contain local paths (the user's own) and no secrets. Nothing is sent anywhere.

## 7. Architecture

```
TotalOverhaulMobile.exe (windowed)   tom.exe (console)
        |                                  |
 total_overhaul_mobile.gui.app       total_overhaul_mobile.cli.main  (unchanged)
        |
   views (ttk frames) <-> model.WizardState (pure)
        |                       |
   runner.Job (worker thread, queue.Queue events, threading.Event cancel)
        |
   existing backend: pipeline.config.load_config, pipeline.build.run_build,
   pipeline.deploy.plan_deploy / deploy_bundle, packaging.devices.discover / device_identity
```

- `gui/model.py`: wizard state and step validity, no tkinter import.
- `gui/validate.py`: input checks built on existing parsers and `paths.check`, no tkinter import.
- `gui/workspace.py`: `workspace.json` and a minimal TOML writer for the documented key set; round-trip tested through `load_config`.
- `gui/runner.py`: one job at a time on a worker thread; events to the UI through a queue drained by `after()`. No tkinter calls off the main thread. The deploy `confirm` callback blocks the worker until the main thread answers the modal.
- `gui/messages.py`: error catalog.
- `gui/views/`: one frame per step, built from shared widgets (path picker with validation state, step header, progress panel, details pane).
- `gui/app.py`: entry point; `--self-test` builds every view offscreen, exercises state transitions with fake data and exits 0 (packaged smoke only).
- Subprocesses (adb, texconv) launched from the windowed exe use `CREATE_NO_WINDOW` in addition to the existing process-group flag and never inherit a null stdin handle.

Backend additions (all additive, defaults preserve alpha behavior):

1. `run_build(..., progress=None, cancel=None)` and the stage-level plumbing described in section 5.
2. `devices.connect(runner, host_port)` running `adb connect` with the existing bounded runner and serial validation.
3. A preflight helper that validates a resolved config without running a stage, reused by the CLI only if it does not change existing output.
4. Frozen code digest: `run_build` hashes package `.py` sources. In a PyInstaller build those files are not on disk, so the digest would be empty and constant. The package must ship its `.py` sources as data under `_internal/total_overhaul_mobile/`, and the build must fail closed with `code_digest_unavailable` when zero sources are found. A source run and a frozen run of the same commit must produce the same code digest.
5. Decision D1: `tom audit` producing the compatibility clearance from the existing audit module.

## 8. Packaging

One-dir versus one-file:

| Concern | one-dir | one-file |
|---|---|---|
| Start-up | Immediate | Extracts the whole runtime to `%TEMP%\_MEI*` on every start |
| Cancel, crash or kill | Nothing left behind | Can leave extracted temp folders; fails when temp is full or restricted |
| Antivirus heuristics | Fewer false positives | Self-extracting bootloader is flagged more often |
| Code digest (section 7.4) | Sources present on disk, stable path | Sources in a new temp path per run |
| Child processes and logs | Stable install path | Temp path changes per run |
| Inspectability | Files visible and hashable | Opaque |
| User handling | Must extract the zip first | Single file |

Decision: one-dir. The zip contains one top-level folder `TotalOverhaulMobile-0.2.0b1-win-x64/` with both executables, `_internal/`, `README-FIRST.txt` (extract before running; you supply the game, overhaul, platform-tools and texconv), and third-party notices (Python, Tcl/Tk, PyInstaller bootloader license and its exception).

Build rules:

- Python 3.13 x64 from python.org; exact patch version recorded in the build record. PyInstaller version pinned with hashes in `tools/windows/requirements-build.txt`, installed into a throwaway venv outside the repo.
- `tools/windows/tom.spec` defines both executables in one COLLECT; no UPX; version resource 0.2.0b1; tests excluded; package `.py` sources included as data.
- `tools/windows/build.ps1 -Out <dir outside repo>` writes the folder, the zip, and `SHA256SUMS.txt`. It refuses an output path inside the repo.
- Build output, zip and hashes are never committed. The binary is unsigned unless decision D4 changes that.

## 9. Acceptance criteria

| ID | Criterion | Evidence |
|---|---|---|
| AC1 | Existing CLI and backend behavior preserved | Existing focused suites pass on the integrated candidate; `tom` help output and exit codes unchanged; a synthetic fixture build yields the same final manifest digest before and after the change |
| AC2 | Build progress and cancel | Focused test: cancel at a stage boundary and mid-assembly, rerun resumes and produces the same payload digest as an uninterrupted run |
| AC3 | Validation | Unit tests for missing cfg, unparseable cfg, missing data dir, staging inside repo or source, insufficient space, wrong texconv hash, Unicode and spaces in paths, overlong paths |
| AC4 | Equal transports and explicit selection | GUI flow test with fake adb: USB and wireless produce the same step sequence and backend calls; single device is not preselected; unauthorized and offline rows not selectable; transport mismatch refused |
| AC5 | Build-only and manual work without ADB | Packaged smoke: build-only and manual flows complete with no adb on PATH and no ADB path configured |
| AC6 | Error catalog coverage | Test: every raised error code has an entry; no traceback in the main view |
| AC7 | Reproducibility | GUI-written TOML round-trips through `load_config`; `tom.exe build --config` with it resumes the GUI's stages (same keys) |
| AC8 | No Python required | Packaged smoke on a Windows profile without Python on PATH (Windows Sandbox preferred): `tom.exe --version`, `TotalOverhaulMobile.exe --self-test`, synthetic build, fake-adb deploy dry run and apply |
| AC9 | Frozen code digest | Source and frozen runs of the same commit report the same non-empty code digest; zero-source case fails closed |
| AC10 | UI states | Inspected screenshots at 1024x640 and 150% scaling: empty workspace, validation errors, long and Unicode paths, running build, cancelled build, resume offer, device list with unauthorized row, replacement confirmation, result and done pages |
| AC11 | Distribution policy | Zip file listing contains no game, mod, engine, texconv or platform-tools file; no generated output or local path in Git; notices present |
| AC12 | Docs | `docs/user/gui.md` covers every step, both transports equally, manual and build-only, recovery; README links it; limitations unchanged in substance |

Not claimed by the beta gate: device runtime on any phone, real-device USB or wireless transfer beyond the existing alpha evidence, behavior on other Windows editions than the build host and the sandbox.

## 10. Workstreams

Material risk applies to W1 (build and resume logic) and W3 (packaging and release). Both need independent acceptance by a different worker and model than the implementer.

| Branch | Owned paths | Deliverable | Suggested lane | Depends on |
|---|---|---|---|---|
| `beta-backend` (W1) | `src/total_overhaul_mobile/pipeline/build.py`, `src/total_overhaul_mobile/pipeline/stages.py`, `src/total_overhaul_mobile/packaging/devices.py`, new `src/total_overhaul_mobile/pipeline/preflight.py`, `cli.py` only if D1 approved, matching tests under `tests/pipeline/` and `tests/packaging/` | Section 7 backend additions 1 to 4 (and 5 if approved), AC1, AC2, AC9 (source side) | Implementation; independent acceptance | Contract in this document |
| `beta-gui` (W2) | `src/total_overhaul_mobile/gui/`, `tests/gui/` | Wizard, runner, validation, catalog; AC3, AC4, AC6, AC7, AC10 (source run) | Implementation | W1 signatures from section 5 and 7; uses fakes until W1 merges |
| `beta-packaging` (W3) | `tools/windows/`, `tests/frozen/` (smoke scripts only), `pyproject.toml` version field | Spec, build script, notices, packaged smoke; AC5, AC8, AC9 (frozen side), AC11 | Implementation; independent acceptance | Starts with the existing CLI; final run after W1 and W2 merge |
| `beta-docs` (W4) | `docs/user/gui.md`, README beta section, CHANGELOG entry | AC12 | Implementation | Drafts in parallel; final pass after W2 screens settle |

The integrator owns this document, `docs/contract.md`, `docs/workstreams.md` and merges. Contract changes (event shapes, new error codes, CLI additions) go through the integrator. No worker touches another workstream's paths.

Worker tests: only the focused tests for the owned paths, per AGENTS.md. No worker runs the whole suite, a real device transfer, or a build against real game data.

## 11. Integration gate (single, final)

1. Merge W1, then W2, then W3 and W4 into `beta-integration`.
2. Integrator runs the full regression suite once on the merged candidate (all `tests/` areas, including `tests/gui`).
3. Integrator builds the portable zip once with `tools/windows/build.ps1` and records the zip SHA-256.
4. Packaged smoke (AC5, AC8, AC9, AC11) on that exact zip.
5. Screenshots for AC10 from the packaged GUI with disposable synthetic data.
6. Independent final acceptance against this table, reading the reports and evidence. Reviewers follow the AGENTS.md budget: reuse evidence for the exact commit, one focused reproduction per concrete finding, stop at the first reproduced blocker.
7. One repair cycle per blocker with a regression test and a delta review; unchanged evidence is reused.
8. Record candidate commit, zip hash, checks and open items in the handoff file outside the repo. No tag, push or upload without owner approval.

Optional, owner-run after the gate: a real-device GUI deployment to the reference phone. It is not a beta gate criterion and its result is reported separately.

## 12. Owner decisions

| ID | Decision | Recommendation |
|---|---|---|
| D1 | The build requires a compatibility clearance JSON, but no user-facing command produces one. | Add `tom audit` in W1 as a thin wrapper over the existing compatibility audit, and a GUI action on step 2. Without it, the wizard only accepts an existing clearance file and is not end-to-end for new users. |
| D2 | Whether the portable zip is published, and where. | Build locally for the beta gate; publishing is a separate approval after acceptance. |
| D3 | Whether the GUI handles wireless pairing codes. | No. Keep the alpha rule; the GUI offers `adb connect` only. |
| D4 | Code signing. | Unsigned beta; document the SmartScreen prompt. |
| D5 | The repository has no LICENSE file; a binary distribution needs one for the project code alongside third-party notices. | Owner chooses the license before D2. |
