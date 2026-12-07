# v0.2.0-beta release specification (planning)

Status: plan only. Nothing in this document is implemented. Baseline is the published tag `v0.1.0-alpha` (`cbbefb5`). Package version for the beta is `0.2.0b1`.

[release-alpha.md](release-alpha.md), [design.md](design.md) and [contract.md](contract.md) remain normative. This document adds a Windows GUI and a portable package on top of them. Where this document is silent, the alpha rules apply unchanged.

## 1. Objective and scope

Ship a portable Windows x64 setup wizard that drives the existing conversion and deployment backend, so a user without a Python installation can go from an installed Total Overhaul profile to a build-only bundle, a manual-transfer bundle, or a USB or wireless ADB deployment.

In scope:

- A GUI wizard (`TotalOverhaulMobile.exe`) and a frozen CLI (`tom.exe`) in one portable one-dir folder, with a bundled Python runtime.
- Additive backend hooks the GUI needs: build progress and cooperative cancellation, input preflight, `adb connect`, frozen-build code digests, and clearance generation (`tom audit`, section 7.5).
- Folder and input validation, explicit device selection, progress, cancel and resume, and an error message catalog.
- Packaging scripts, smoke checks and user documentation for the GUI.

Out of scope (unchanged from alpha, or deferred):

- Any rewrite or behavior change of the backend or the existing `tom` commands. Existing flags, outputs, exit codes, schemas and stage keys stay compatible.
- New backend enforcement on assembly or deploy blockers; the beta surfaces them, it does not gate them (section 3.1).
- Bundling, downloading or rehosting Morrowind, the overhaul, OpenMW, texconv or Android platform-tools.
- An installer, auto-update, registry writes, admin elevation, telemetry or network access other than ADB.
- New texture tiers, media transforms, BSA repacking, save migration, other devices as tested targets.
- Handling wireless pairing codes (see decision D3).
- Publishing, tagging or uploading anything (see decision D2).

## 2. Assumptions

- A1. "No rewrite" allows additive, backward-compatible parameters and helpers in the backend. Every such change has a default that preserves alpha behavior and is covered by a focused test.
- A2. The runtime stays standard-library only, with one declared exception: the GUI's Sun Valley theme (`sv-ttk` 2.6.1, MIT, approved checkpoint) in `gui/style.py`. It is pinned with a hash in `pyproject.toml` and `tools/windows/requirements-build.txt`, and its theme data is collected into the frozen package alongside the `tkinter`/`ttk` runtime that ships with the python.org Windows build. The backend and CLI remain standard-library only. PyInstaller is a build-time tool only and is never imported at runtime.
- A3. "Source-only distribution policy" means the project distributes only its own code plus the Python runtime and the PyInstaller bootloader needed to run it. No third-party game, mod, engine or tool binary is ever included. Generated outputs, logs and local paths never enter Git. Whether the portable zip is published is decision D2.
- A4. The GUI is a front end that writes the same TOML configuration the CLI reads (C1 precedence unchanged). A GUI session is always reproducible with `tom.exe` and that TOML.
- A5. Target engine, reference device and the 1024 tier are unchanged from alpha.

## 3. UX flow

The wizard is a linear sequence of steps with Back/Next. Next is enabled only when the current step validates. Every step shows what is read-only and what will be written.

| Step | Purpose | Key validation and behavior |
|---|---|---|
| 0. Workspace | Create or open a workspace folder that holds the generated TOML, `workspace.json`, logs and (by default) staging. | Must be writable, outside any Git repository, outside the source game and mod trees. Suggests `<user profile>\TotalOverhaulMobile`, never a OneDrive-redirected Documents folder, and states the expected size before the user commits (reference payload 54 GiB; an unomitted plan can exceed 100 GiB). Opening an existing workspace offers Resume when stage records or a deploy journal exist; it never auto-starts. States that the user supplies the game and the overhaul. |
| 1. Sources | Select `openmw.cfg` (or its folder); optional base config, mod root, PC `settings.cfg`. | The per-user OpenMW config folder is offered as a candidate from the Windows known folder (`SHGetKnownFolderPath`) and is never preselected. Parsed with the existing inventory config parser. Shows data-dir count, content and groundcover counts, missing data dirs, unsafe or overlong paths (C4 `paths.check`). No candidate is used without explicit confirmation. |
| 2. Inputs | Compatibility clearance JSON; atlas policy (`pinned-required` or `keep-original`); texconv path when required. | Clearance loads via `CompatibilityClearance.load`. Shows `basis`, item counts by verdict, every unknown and warning verbatim, and whether the clearance is stale (section 3.1). A Run audit action produces the file with `generate_clearance` and fills `build.compatibility`. Both atlas policies are equal-weight options with their consequences, nothing preselected, and the pinned texconv SHA-256 and docs link are shown. Texconv SHA-256 is checked against the pinned value before Next. |
| 3. Output | Staging folder, target root (default `/storage/emulated/0/TOM/OpenMW`), preset. | Staging outside repo and source trees; free space against budget plus `local_reserve_gib`; Windows long-path status reported. |
| 4. Workflow | Choose one: Build only, Build + manual transfer, Build + USB ADB, Build + wireless ADB. | Four equal-weight options, none preselected. USB and wireless appear side by side with the same wording and the same later steps. |
| 5. Review | Summary of every value and its source; path of the generated TOML; the equivalent `tom.exe` commands. | Writing the TOML is the only side effect. |
| 6. Build | Runs `run_build`. Stage list with state (pending, resumed, running, done, failed), current-stage counters where the stage reports them, overall elapsed time. | Cancel requests cooperative stop; see section 5. Warnings and limitations are shown verbatim. |
| 7. Result | Bundle path, file and byte counts, payload digest, warnings, limitations, `transfer performed: no`, `runtime verified: no`. | Shows `BuildResult.deployment_blockers` verbatim with code, detail and samples, and states that the bundle is not deployable to a device until they are resolved. Manual workflow opens the generated manual-transfer instructions and launcher settings. Build-only ends here. |
| 8. Device | ADB path (user-supplied platform-tools, version 30.0.0 or newer), the parsed `adb version` result, transport instructions, device list, explicit selection, preflight. | Not reachable while the last build result reports blockers (section 3.1). See section 4. |
| 9. Transfer | Verification choice (`sizes` default, `full` opt-in), then apply. Progress in batches, files and bytes. | Recognized-installation replacement shows the backend's exact prompt in a modal dialog; default button is Cancel. |
| 10. Done | Route, target, game root, config root, verification achieved, `runtime verified: no`, launcher game folder and arguments. | Copy buttons for paths and arguments. |

### 3.1 Step detail

Step 2, clearance display. The panel shows:

- `basis` verbatim, plus the fixed label "static check, not runtime verification" for a file whose `generator` is `tom audit`.
- Counts per verdict and every `unknowns` and `warnings` entry verbatim, in a scrollable list with copy.
- Staleness: recompute `source_config_sha256` from the current resolved config. If it differs, Next is disabled with the reason and the action "Re-run audit".
- A clearance without `generator` or `source_config_sha256` is accepted as in alpha and labeled "external clearance, provenance unknown; static or runtime status unknown". It is never described as verified.
- The audit runs as an ordinary job with progress and cancel, writes `<workspace>/compatibility-clearance.json` by default, and sets `build.compatibility` to that path. The equivalent CLI call is shown on step 5.
- Catalog entries for `compatibility_missing` and `compatibility_not_verified` say: fix the profile, then re-run audit.

Step 2, atlas policy. `pinned-required` is the alpha default and needs the pinned texconv; `keep-original` is an explicit opt-in that is not reference-equivalent. Neither is preselected, both state their size and quality consequence, and the pinned hash and docs link are visible.

Deployment policy (amended per INT-B1; decision recorded in section 12). A build result with any `deployment_blockers` entry must not be deployed to a device, with one narrow exception: steps 8 to 10 become reachable when every entry is one of the fixed, typed static-audit limitations below, and only after the user explicitly acknowledges them for the exact build and device. Any other entry -- an unrecognized sample, an actual missing file, a blocked Lua/engine capability, an unresolved target-filesystem finding -- keeps steps 8 to 10 unreachable exactly as before this amendment; step 7 shows the blockers, the local bundle and the "return to inputs" action. This is wizard display policy only: `packaging/deploy.py`, `packaging/finalize.py`, the existing CLI flags and the alpha gate are unchanged, so a direct `tom deploy` keeps alpha behavior and its documented operator responsibility. Build-only and manual-transfer workflows are unaffected.

The baseline (`gui.model.baseline_deployment_blockers`) is matched by type, not by a free-text allowlist, against these shapes only:

- `target_filesystem_unproven` (the code alone; no device probe has run yet).
- A `compatibility_unresolved` entry whose sample is `<capability>: needs_device_test - <summary>` for any capability (textures, media, postprocessing, storage_launcher, device_runtime, saves, ...): the static audit can only ever mark these as needing a runtime probe, never as proof of incompatibility.
- A `compatibility_unresolved` entry whose sample is `source_profile_assumed: <value>`: the audit always derives against a fixed PC profile, never a detected one.
- A `compatibility_unresolved` entry whose sample is `save_format_assumed: source 0.52 (fixed PC profile assumption, not detected); target 0.51; save transfer is out of scope for this beta mod-only deployment, so this is not a detected incompatibility`: the static clearance never detects a PC save format and the beta never transfers saves (D7), so the assumed comparison is informational. `generate_clearance` emits this shape instead of a `blocked` save capability; a detected mismatch is still a `<capability>: blocked` finding and stays a hard stop.
- A `compatibility_unresolved` entry whose sample is `archive_members_not_scanned: <n> configured archive(s)`, **only when no other entry in the same result reports content or groundcover with no loose file**. Total Overhaul's ordinary profiles use fallback archives; their members are never scanned (`compatibility.audit.check_content_paths`), so this entry alone is not proof of a broken profile. If a content/groundcover item is also reported missing, that finding is real evidence, independent of the archive, and both stay hard stops.

A `compatibility_unresolved` entry whose sample is `<capability>: blocked - <summary>` (for example a detected save-format mismatch) is a different capability status and never matches the baseline; it is a blocked, not merely untested, finding and stays a hard stop under the existing policy. The generated static clearance does not use that shape for the assumed source save format; it emits `save_format_assumed` above. Any other entry, including a required plugin with no verdict, a `blocked` Lua/engine capability, or a hand-written `blocked` sample, refuses device steps even after the acknowledgment. Step 8 shows an additional explicit confirmation, unchecked by default, naming each baseline entry's code and detail in full, before Next is enabled -- on top of, not instead of, the existing per-device identity confirmation in section 4. The acknowledgment is keyed to the exact build (payload digest) and device (serial); selecting a different device or producing a new build result clears it, and it must be given again.

Layout criteria: usable at 1024x640 and at 150% scaling without clipped controls; fonts are named Tk fonts in points, and padding and minimum sizes derive from font metrics; long paths elide in the middle with the full value in a tooltip and a copy action; non-ASCII paths render correctly; keyboard navigation with a visible focus ring on every control; text contrast at least 4.5:1, focus and border contrast at least 3:1; disabled controls remain readable; high contrast follows the theme switch in section 7.1.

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

Every callback runs on the caller's thread, which for the GUI is its worker thread. Callbacks return quickly and must not raise; the GUI marshals events to the UI through its queue and catches its own errors. The backend never imports `tkinter`.

### 5.1 Build events

`run_build(config, *, through=None, resume=True, fail_after=None, src_root=None, progress=None, cancel=None) -> BuildResult`. The existing parameters keep their meaning and defaults; `progress` and `cancel` are keyword-only and default to `None`, which preserves alpha behavior.

`progress` receives one dict per event with exactly these keys:

| `event` | Keys | Emitted |
|---|---|---|
| `stage_started` | `stage` (str), `index` (int, 0-based), `stage_count` (int), `resumed` (bool) | Once per stage that the run enters |
| `stage_finished` | `stage`, `index`, `stage_count`, `resumed` | Once per stage that returns |
| `items` | `stage`, `done` (int), `total` (int) | Only from `textures` and `assemble`, coalesced to about 20 events per second per stage |

Stage names and order are fixed: `inventory`, `mobile-config`, `texture-plan`, `atlas`, `textures`, `assemble`, `bundle`. `stage_count` is 7, or fewer when `through` stops the run early. Other stages report started and finished only, and the GUI shows an indeterminate bar for them instead of an estimate. A failing stage emits no `stage_finished`; the failure surfaces as `BuildError` with `.stage` set to the running stage and the stage record in state `failed`.

### 5.2 Build cancel

`cancel` is a `threading.Event`. `run_build` checks it before each stage, after each stage, and between files in `textures` and `assemble`. When set it raises `BuildError("cancelled", "build cancelled")` with `.stage` set, and no `BuildResult` is returned. The interrupted stage has no complete record, so rerunning the same TOML with `resume=True` continues from the last recorded work: texture batch records and `assembly-state.json`. No new resume mechanism is introduced.

### 5.3 Deploy

`plan_deploy` and `deploy_bundle` keep `progress: Callable[[packaging.deploy.Progress], None]`, `cancel: threading.Event` and `confirm`. `Progress` carries `files_done`, `files_total`, `bytes_done`, `bytes_total`, `batch_index`, `batch_total` and `batch_id`; the GUI shows the same file and byte counters and the batch position.

Deploy cancellation is not an exception. It returns a `DeployReport` with `cancelled=True` and warning `cancelled_before_batch` or `cancelled_after_batch`, and the journal resumes from the same place. The GUI treats `cancelled=True` as a stopped job, not as an error, so it does not route it through the error catalog.

### 5.4 Clearance audit

`generate_clearance` emits the same three event types with `stage` in `config`, `lua`, `dds`, `media`, `plugins` and `stage_count` 5. Section 7.5 owns the signature, derivation and errors.

### 5.5 Window close

Closing the window during a job requests cancel, waits up to a bounded time for the worker to reach a checkpoint, then asks the user whether to keep waiting or exit. Exiting mid-file relies on the same interruption recovery as a killed CLI process.

### 5.6 Resume

Reopening a workspace reads `workspace.json` and the stage records. Resume reruns the same TOML with `resume=True`. Changed inputs invalidate stages exactly as in alpha; the GUI names the stages that reran and states that a changed input or code digest caused it. The workspace also keeps the last build result JSON, so steps 7 and 8 show the same blocker list after a restart without re-deriving it.

## 6. Error messages

- A catalog maps each `BuildError`, `DeployError`, `ConfigError`, `ManifestError`, `DeviceError`, `ClearanceError`, `PlanRefused`, `TransferRefused` and `TransportError` code to: a one-line title, what happened, what was not changed (source and phone state), and the next action. Raw code and detail are always available under Details with a Copy button.
- `AdbError` carries a message only (`ArgvTooLong` and `AdbTimeout` are subclasses with no code). The catalog presents those as `adb_error`, `adb_argv_too_long` and `adb_timeout` with the message as detail.
- Codes added by the beta, which are the catalog checklist for W2 (N3): `cancelled`, `code_digest_unavailable` (W1a); `audit_source_missing`, `audit_source_invalid`, `audit_engine_unknown`, `audit_items_empty`, `audit_scan_failed`, `audit_cancelled`, `audit_output_inside_repository`, `audit_output_unwritable` (W1b). Preflight adds no codes and reports the existing strings, for example `source_config_missing`, `compatibility_clearance_missing`, `output_inside_repository`, `atlas_encoder_missing`, `atlas_encoder_mismatch` and `insufficient_free_space`.
- Assembly blockers are not exceptions. The `deployment_blockers` entries shown on steps 7 and 8 use the packaging blocker codes (`compatibility_unresolved`, `target_filesystem_unproven`, `shadow_omission_conditional_only`), and the catalog gives each one a title, the next action taken from the blocker detail, and the same Copy button.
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
   compatibility.clearance.generate_clearance
```

### 7.1 GUI modules

- `gui/model.py`: wizard state and step validity, no tkinter import.
- `gui/validate.py`: input checks built on existing parsers, `pipeline.preflight` and `paths.check`, no tkinter import.
- `gui/style.py`: all ttk styles. Base theme `clam` with a custom palette; switch to `vista` when Windows high contrast is on, queried with `SystemParametersInfoW(SPI_GETHIGHCONTRAST)` through ctypes. No third-party theme package.
- Fonts are the named Tk fonts in points (`TkDefaultFont`, `TkTextFont`, `TkFixedFont`), never pixel sizes. Padding, row heights and minimum window size derive from font metrics (`font.measure`, `winfo_fpixels('1i')`).
- Contrast at least 4.5:1 for text and 3:1 for focus indicators and control borders, in normal and disabled states; every focusable widget shows a visible focus ring through `focuscolor`, `focusthickness` or a mapped border.
- `gui/workspace.py`: `workspace.json` and a minimal TOML writer for the documented key set; round-trip tested through `load_config`. It also keeps the last `BuildResult.to_json()` for steps 7 and 8.
- `gui/runner.py`: one job at a time on a worker thread; events to the UI through a queue drained by `after()`. No tkinter calls off the main thread. The deploy `confirm` callback blocks the worker until the main thread answers the modal.
- `gui/messages.py`: error catalog.
- `gui/views/`: one frame per step, built from shared widgets (path picker with validation state, step header, progress panel, details pane).
- `gui/app.py`: entry point. Sets per-monitor v2 DPI awareness before creating `Tk()`: `SetProcessDpiAwarenessContext(-4)` with fallback `SetProcessDpiAwareness(1)` through ctypes, logging the outcome; source and frozen runs behave the same. `--self-test` builds every view offscreen, exercises state transitions with fake data and exits 0 (packaged smoke only).

### 7.2 Process launch

Subprocesses launched from the windowed exe use `CREATE_NO_WINDOW` in addition to the existing process-group flag and never inherit a null stdin handle. There are two launch sites: `packaging/adb.py` (`AdbRunner.run`, with `_kill_tree` used to stop a tree) and `pipeline/atlas.py` (`run_encoder`'s default `subprocess.run`). The injected `runner` path in `run_encoder` returns before the default branch and is unchanged. W3's spec adds no `dpiAware` manifest entry; the runtime call in 7.1 is the only DPI declaration.

### 7.3 Backend additions

All additive, defaults preserve alpha behavior:

1. `run_build(..., progress=None, cancel=None)` and the stage plumbing in section 5.1. Stage order, stage keys, outputs and exit behavior are unchanged. `BuildError` gains an optional `.stage` attribute naming the running stage, set on failure and cancellation.
2. `devices.connect(runner, host_port) -> None` runs `adb connect <host:port>` through the existing bounded `AdbRunner`. It requires an explicit `host:port` with no whitespace, control character or shell metacharacter and stores nothing. It raises the existing `DeviceError` or `AdbError`; the GUI refreshes the list afterwards and selects nothing.
3. `pipeline/preflight.py` (new): `preflight(config, *, progress=None, cancel=None) -> PreflightResult`, where `PreflightResult` has `ok: bool`, `checks: tuple[PreflightCheck, ...]` and `warnings: tuple[str, ...]`, and `PreflightCheck` carries `check`, `ok`, `code` and `detail`. Checks: source config readable and parseable, clearance loadable and its `source_config_sha256` current, staging writable and outside the repository and source trees, free space against budget plus reserve, encoder present and matching the pinned hash. No stage runs and nothing is written. The CLI reuses it only where its output does not change.
4. Frozen code digest: `run_build` hashes package `.py` sources with `pipeline.stages.code_digest`. In a PyInstaller build those files are not on disk, so the digest would be empty and constant. The package must ship its `.py` sources as data under `_internal/total_overhaul_mobile/`, keeping the directory name, and the build must fail closed with `code_digest_unavailable` when zero sources are found. A source run and a frozen run of the same commit must produce the same code digest. This holds because `run_build` passes `Path(__file__).resolve().parents[1]` to `StageEngine`, and that directory is named `total_overhaul_mobile` in both layouts.

### 7.4 Shared artifacts and values

- `BuildResult.deployment_blockers: list[dict[str, Any]] = []` is the GUI's blocker interface. It is filled from `assembly-summary.json` on a fresh run and on a reused assemble stage, and appears in `BuildResult.to_json()` as an additive key under the existing `tom-build-result-1` schema. Steps 7 and 8 render each entry verbatim (`code`, `detail`, `samples`). CLI users read the same data from `assembly-blockers.json` in the assemble stage directory recorded by `build-state.json`.
- The clearance file is an assembly input digest (`pipeline/build.py` hashes `build.compatibility`), so `tom audit` output must be byte-identical for identical inputs. The file carries no timestamp; the audit time goes to the workspace log.
- Version fields: W1a sets `src/total_overhaul_mobile/__init__.py` (`__version__`) and W3 sets `pyproject.toml` (`project.version`), both `0.2.0b1`; neither worker edits the other's field. `tools/windows/build.ps1` fails before building with `version_mismatch` unless `tom --version`, `__version__` and `project.version` agree. The version resource and the zip folder name use the same value.
- Section 6 is the catalog checklist W2 codes against, so no worker waits on another worker's message text.

### 7.5 Clearance generation (`tom audit`, decision D1 adopted)

Purpose: produce a clearance that states its basis, so nothing in it is read as runtime verification.

```python
@dataclass(frozen=True)
class ClearanceResult:
    path: Path
    item_count: int
    verified_count: int
    blocked_count: int
    unknown_count: int
    warning_count: int
    sha256: str

def generate_clearance(
    config: ResolvedConfig,
    out_path: str | Path,
    *,
    progress: Callable[[dict[str, Any]], None] | None = None,
    cancel: threading.Event | None = None,
) -> ClearanceResult
```

Module `compatibility/clearance.py`. CLI: `tom audit --config <toml> --out <path> [--json]`, which leaves a valid file or raises without touching an existing one. Import direction is one way: `pipeline/preflight.py` imports `resolve_source_model` from this module, and this module imports `pipeline.config` and `pipeline.stages` for typing and the digest, never `pipeline.preflight`.

Inputs:

- Profile from `inventory.config.load_profile`, never from `compatibility.audit.read_openmw_cfg`. `config_dir` is `source.config` when it is a directory, otherwise its parent when the file is named `openmw.cfg`; `source.base_config` is passed as `base_config`. This is the same rule `pipeline/build.py:_source_parameters` applies, so content, groundcover, data dirs and archives match the build. The function is published from this module as `resolve_source_model(config)` so preflight uses one derivation.
- Engine profile resolved from `build.engine` against `compatibility/profiles.py` by `EngineProfile.key`. An unknown key fails closed with `audit_engine_unknown`.
- Scan roots: every existing dir in `model.data_dirs`, plus `data_local` when set. Missing data dirs are reported in `warnings`, never skipped silently.
- `model.fallback_archives` are counted, never opened. BSA and BA2 members are not inspected and that limitation is written into `unknowns`.

Items:

- One entry per `content` name and per `groundcover` name, spelled exactly as in the resolved config, deduplicated, first occurrence order. `compatibility_blockers` checks exactly this set, because `packaging.order` builds `required_plugin_names` from the same two lists.
- Value `verified` only when the name is present as a loose file in a scan root, `lua_api` is not `blocked`, and `engine_identity` is `verified`. Otherwise `blocked`; a missing name is `blocked`, and a blocked `lua_api` makes every `.omwscripts` and `.omwaddon` item `blocked`. No third value exists, and presence alone never produces `verified`.
- Consequence, stated not changed: a `blocked` item yields the existing `compatibility_not_verified` structural blocker in `packaging/finalize.py`, so assembly stops. Capability unknowns yield `compatibility_unresolved`, which is deployment-only and does not stop assembly. No blocker is reclassified and no new enforcement is added.

Unknowns, in this fixed order:

1. Every capability whose status is not `verified`, verbatim in the alpha format `"<key>: <status> - <summary>"`.
2. Every finding with severity `blocker`, as its message.
3. `archive_members_not_scanned: <n> configured archive(s)` when any fallback archive is configured.
4. `source_profile_assumed: openmw-0.52.0`, because the PC engine version is not detected and the clearance compares against a fixed PC profile rather than a probed one.
5. When the assumed PC source save format is newer than the target's (`PC_052.save_format > profile.save_format`), `save_format_assumed: source 0.52 (fixed PC profile assumption, not detected); target 0.51; save transfer is out of scope for this beta mod-only deployment, so this is not a detected incompatibility`. `assess` is called with no detected source profile, so it never turns that assumption into a `save_format` blocker; a real detected source save format still produces the blocker and `saves: blocked` capability unchanged.

Additive fields, ignored by `CompatibilityClearance.load` so existing readers keep working:

- `generator`: `"tom audit"`.
- `tool_version`: `total_overhaul_mobile.__version__`.
- `code_digest`: `pipeline.stages.code_digest(<package root>)`, identical for source and frozen runs of one commit.
- `engine_profile`: the `build.engine` key.
- `source_config_sha256`: sha256 over the ordered config chain the build reads, base config first, computed from the file digests only so moving the profile does not invalidate it.
- `basis`: `"static: present + Lua API revision; not runtime verified"`.
- `warnings`: ordered strings, for example `lua_feature_gates: <n> script(s)` or `data_dir_missing: <path>`.

Top-level required keys: `gate` = `"G0.5-static"`, `source` = `"tom audit (static scan of the resolved profile)"`, `items`, `unknowns`.

Determinism and writes: `json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"` written to a same-directory temporary file and moved into place with `os.replace`, so a cancel or a crash leaves the previous file intact. Two runs on unchanged inputs are byte-identical; no clock value or process id enters the file.

Cancel: checked between scan files and between scans. A cancelled audit raises `ClearanceError("audit_cancelled", ...)` and leaves no partial file.

Errors: `ClearanceError(code, detail, samples=())` with `audit_source_missing`, `audit_source_invalid`, `audit_engine_unknown`, `audit_items_empty`, `audit_scan_failed`, `audit_cancelled`, `audit_output_inside_repository`, `audit_output_unwritable`.

## 8. Packaging

One-dir versus one-file:

| Concern | one-dir | one-file |
|---|---|---|
| Start-up | Immediate | Extracts the whole runtime to `%TEMP%\_MEI*` on every start |
| Cancel, crash or kill | Nothing left behind | Can leave extracted temp folders; fails when temp is full or restricted |
| Antivirus heuristics | Fewer false positives | Self-extracting bootloader is flagged more often |
| Code digest (section 7.3 item 4) | Sources present on disk, stable path | Sources in a new temp path per run |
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
| AC6 | Error catalog coverage | Test: every raised error code has an entry; `AdbError` instances are keyed by class as in section 6; no traceback in the main view. Checked at integration against the section 6 code list (N3). |
| AC7 | Reproducibility | GUI-written TOML round-trips through `load_config`; `tom.exe build --config` with it resumes the GUI's stages (same keys) |
| AC8 | No Python required | Packaged smoke on a Windows profile without Python on PATH (Windows Sandbox preferred): `tom.exe --version` reports `0.2.0b1`, `TotalOverhaulMobile.exe --self-test`, synthetic build, fake-adb deploy dry run and apply |
| AC9 | Frozen code digest | Source and frozen runs of the same commit report the same non-empty code digest; zero-source case fails closed |
| AC10 | UI states | Inspected screenshots at 100% and 150% (`tk scaling` emulation is acceptable for clipping checks), plus one capture at real 150% Windows scaling and one with high contrast enabled: empty workspace, validation errors, long and Unicode paths, running build, cancelled build, resume offer, clearance with unknowns and with a stale config, device list with an unauthorized row, replacement confirmation, result with blockers and the device steps unavailable, done pages. Text, focus and border contrast and the visible focus ring recorded with the captures |
| AC11 | Distribution policy | Zip file listing contains no game, mod, engine, texconv or platform-tools file; no generated output or local path in Git; notices present |
| AC12 | Docs | `docs/user/gui.md` covers every step, both transports equally, manual and build-only, recovery; README links it; limitations unchanged in substance |
| AC13 | Clearance derivation and determinism | Focused `tests/compatibility` fixtures: (1) a missing plugin is `blocked`; (2) every non-verified capability appears in `unknowns` in the alpha format; (3) a configured fallback archive yields `archive_members_not_scanned`; (4) items equal the resolved config content plus groundcover names, and on a fixture run through `packaging.order.resolve_order` equal `required_plugin_names`; (5) two runs on unchanged inputs are byte-identical; (6) the file loads through `CompatibilityClearance.load` and a synthetic build reaches assembly with its unknowns in `deployment_blockers`; (7) `basis` is present and a blocked Lua API yields `blocked` items, never `verified` from presence alone; (8) an ordinary profile with one configured fallback archive reports the assumed 0.52/0.51 save comparison as a `save_format_assumed` unknown, never as a `saves: blocked` capability, and its `compatibility_blockers` feed a wizard state whose device step is reachable only after the explicit acknowledgment while a real missing plugin still refuses it |

Not claimed by the beta gate: device runtime on any phone, real-device USB or wireless transfer beyond the existing alpha evidence, behavior on other Windows editions than the build host and the sandbox, runtime compatibility of any plugin (the clearance is a static verdict), compatibility of archive members (BSAs are not inspected), and any deployment while blockers are present.

## 10. Workstreams

Material risk applies to W1a (build, cancel, resume, launch flags), W1b (clearance gate artifact) and W3 (packaging and release). Each needs independent acceptance by a different worker and model than the implementer.

| Branch | Owned paths | Deliverable | Suggested lane | Depends on |
|---|---|---|---|---|
| `beta-backend` (W1a) | `src/total_overhaul_mobile/pipeline/build.py`, `pipeline/stages.py`, new `pipeline/preflight.py`, `packaging/devices.py`, `packaging/adb.py` (launch flags only), `pipeline/atlas.py` (launch flags only), `src/total_overhaul_mobile/__init__.py` (version), `tests/pipeline/`, `tests/packaging/` | Section 7.3 items 1 to 4, `BuildResult.deployment_blockers` (7.4), AC1, AC2, AC9 source side | Implementation; independent acceptance | Section 5.1 and 7.3; `resolve_source_model` from W1b for preflight |
| `beta-audit` (W1b) | new `src/total_overhaul_mobile/compatibility/clearance.py`, `compatibility/audit.py` (additive progress and cancel hooks only; `assess` verdicts unchanged), `cli.py` (`audit` subcommand only), `tests/compatibility/` | Section 7.5 and AC13, including `resolve_source_model` | Implementation; acceptance by a separate reviewer | This document |
| `beta-gui` (W2) | `src/total_overhaul_mobile/gui/`, `tests/gui/` | Wizard, runner, validation, catalog; AC3, AC4, AC6, AC7, AC10 (source run) | Implementation | Section 5, 6 and 7.1 signatures; uses fakes until W1a and W1b merge |
| `beta-packaging` (W3) | `tools/windows/`, `tests/frozen/` (smoke scripts only), `pyproject.toml` version field | Spec, build script, notices, packaged smoke; AC5, AC8, AC9 frozen side, AC11 | Implementation; independent acceptance | Starts with the existing CLI; final run after W1a, W1b, W2 merge and D5 |
| `beta-docs` (W4) | `docs/user/gui.md`, README beta section, CHANGELOG entry | AC12 | Implementation | Drafts in parallel; final pass after W2 screens settle |

W1b publishes `resolve_source_model(config)` in its first commit so W1a's preflight can use one derivation of the source profile. W1a starts on the paths that do not depend on it and wires preflight when it lands. Version fields are split as section 7.4 states: `__init__.py` in W1a, `pyproject.toml` in W3, neither worker edits the other's field, and the build script fails closed on a mismatch.

The integrator owns this document, `docs/contract.md`, `docs/workstreams.md` and merges. Contract changes (event shapes, new error codes, CLI additions) go through the integrator. Section 6 already fixes the beta code list, so W2 can finish `gui/messages.py` without waiting on another worker. No worker touches another workstream's paths; reading another area's test fixtures is allowed, editing them is not.

Worker tests: only the focused tests for the owned paths, per AGENTS.md. No worker runs the whole suite, a real device transfer, or a build against real game data.

## 11. Integration gate (single, final)

1. Merge W1a and W1b, then W2, then W3 and W4 into `beta-integration`.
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
| D1 | The build requires a compatibility clearance JSON, but no user-facing command produces one. | Adopted: `tom audit` in W1b with the section 7.5 derivation, and a Run audit action on step 2. The audit basis is static, and the GUI never presents it as runtime verification. |
| D2 | Whether the portable zip is published, and where. | Build locally for the beta gate; publishing is a separate approval after acceptance. |
| D3 | Whether the GUI handles wireless pairing codes. | No. Keep the alpha rule; the GUI offers `adb connect` only. |
| D4 | Code signing. | Unsigned beta; document the SmartScreen prompt. |
| D5 | Project license and copyright holder. | Owner approved GNU GPL version 3 only (GPL-3.0-only), copyright (c) 2026 DaveJV. Include the unmodified license and third-party notices. Public binaries must be accompanied by corresponding source including build scripts under GPLv3; publication remains separately gated by D2. |
| D6 (INT-B1) | Every build result unconditionally carries `target_filesystem_unproven` and every tom-audit clearance unconditionally carries `device_runtime`/`source_profile_assumed` (and, in practice, several more `needs_device_test` capabilities); as written, section 3.1 made steps 8-10 permanently unreachable for any wizard-driven build. | Adopted: narrow the gate per the typed baseline in section 3.1 instead of removing it. Owner approved resolving INT-B1 on this basis: expected, typed static-audit limitations get an explicit unchecked acknowledgment gate; unknown, unrecognized, or confirmed-incompatible findings (including a `<capability>: blocked - ...` entry, e.g. a save-format mismatch) remain hard stops with no bypass. |
| D7 (INT-B1-R1) | `generate_clearance` always passed the assumed `PC_052` source profile to `assess`, so every tom-audit clearance carried a `saves: blocked` finding for the 0.52/0.51 comparison even though the source save format was never detected and the beta never transfers saves. That made the ordinary archive-containing profile unable to reach device steps (INT-B1-R1). | Owner confirmed save-format support can be addressed when Android OpenMW updates; the current beta does not migrate or transfer saves. Adopted: derive the static clearance without a detected source save profile and record the assumed comparison as the informational, out-of-scope `save_format_assumed` entry in section 7.5. `compatibility.audit.assess` keeps its detected-only save-format verdict, and any detected downgrade or other concrete blocker remains a hard stop. No save transfer is added. |
