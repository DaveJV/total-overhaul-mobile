# Windows GUI wizard (planned v0.2.0-beta)

Status: draft documentation for a planned release. This draft does not include or cite a GUI build, portable package, packaged smoke result, or accepted screenshot. The v0.2.0-beta integration gate in [release-beta.md](../release-beta.md) has not run, so this page describes specified behavior for review. It is not evidence that the wizard is implemented or usable. For the supported v0.1.0-alpha workflow, use the CLI pages linked at the end.

[release-beta.md](../release-beta.md) is the normative specification. This page restates it for users and does not add behavior. Where the two differ, the specification wins.

Labels in this draft follow the step names in the specification. Final on-screen wording will be confirmed after the GUI is integrated and its screens are inspected against the release acceptance criteria. Treat every quoted label as provisional until then.

## What the planned wizard adds

The planned v0.2.0-beta distribution is one portable Windows x64 folder containing:

- `TotalOverhaulMobile.exe`, the windowed wizard.
- `tom.exe`, the same command-line interface as the alpha, with the planned beta additions.
- A bundled Python runtime and the package sources needed by the frozen build.
- `README-FIRST.txt` and third-party notices.

A user without a Python installation is intended to extract the folder and run the wizard. The wizard is a front end over the existing conversion and deployment backend. It writes the same TOML configuration the CLI reads, so a GUI session is reproducible with `tom.exe` and that TOML. It does not rewrite the backend, change existing flags, outputs, exit codes, schemas, or stage keys, and it does not gate assembly or deployment beyond the display policy described under [Result, blockers and verification](#result-blockers-and-verification).

The distribution will not include Morrowind, the Total Overhaul, OpenMW, texconv, or Android platform-tools. It does not download or rehost them. There is no installer, auto-update, registry write, admin elevation, telemetry, or network access other than ADB.

## Prerequisites

### Host and package

- Windows 10 or 11, 64-bit. Other Windows editions are not part of the beta gate.
- No Python installation is required for the portable package. A source checkout still needs Python 3.13.x, the version the project metadata supports.
- Extract the portable zip before running. The wizard and `tom.exe` are one-dir executables; running directly from the zip is not supported.
- The beta binary is planned to be unsigned. Windows SmartScreen may show a warning. The release notes will state the exact prompt; do not disable SmartScreen for this tool.

### Game and overhaul inputs

You supply and install:

- A legitimate Morrowind installation.
- A Modding-OpenMW Total Overhaul profile installed by following the official overhaul instructions.
- The effective OpenMW configuration that describes that profile (`openmw.cfg` or its folder), the mod root containing the installed layers, and optionally a base config and the PC `settings.cfg`.
- Your own output and staging location outside this Git repository.

The tool reads these inputs and never writes the source game, the mod tree, or existing saves. It does not supply missing mods or repair the overhaul.

### Compatibility clearance

The build requires a compatibility clearance JSON. The planned wizard can produce one with a Run audit action on the Inputs step, or you can load an external clearance. The audit is a static scan. It records what it checked and what it could not check; it is never runtime verification. Details are under [Inputs](#step-2-inputs) and [Static limitations](#static-limitations-and-what-the-wizard-will-not-claim).

### Atlas encoder

The default `pinned-required` atlas policy needs a user-supplied texconv with this identity:

- Identity: `DirectXTex may2026`
- Required SHA-256: `dcfdec10244e02cf5037fba089c55fb7e1326b1c8181742d77d15fa5cb5eef06`

The wizard checks the SHA-256 before leaving the Inputs step. Any other hash is refused before execution. The `keep-original` policy is an explicit opt-in that needs no encoder, keeps the atlas byte-identical, and is not reference-equivalent. The two policies are equal-weight options with nothing preselected; each states its size and quality consequence.

### Android platform-tools

USB and wireless deployment both need a user-supplied `adb` from Android platform-tools:

- Minimum version 30.0.0, the first version with `adb pair`.
- Reference host version 37.0.3.

Build-only and manual transfer need no ADB. The wizard never enables debugging, never pairs for you, and never accepts, logs, or stores a pairing code.

### Workspace and disk space

Choose a workspace folder that can hold the generated TOML, `workspace.json`, logs, and (by default) staging. It must be writable and outside any Git repository, outside the source game tree, and outside the mod tree. The wizard suggests `<user profile>\TotalOverhaulMobile`, never a OneDrive-redirected Documents folder.

The reference payload is 54 GiB. An unomitted plan can exceed 100 GiB, so the workspace step states the expected size before you commit. The build also checks local free space against the configured budget plus `local_reserve_gib`; do not rely on the estimate alone.

### Phone storage and saves

Measure the phone's free space immediately before deployment. The hard deployment cap is freshly measured free space minus the configured reserve, which defaults to 1 GiB. The tool never deletes other data to make room.

PC saves are 0.52 format and the pinned Android target is 0.51. Existing PC saves are not copied, and no save migration is provided. Deployment writes to a new scoped installation directory and never deletes saves or unrelated files. Replacing a recognized installation requires explicit confirmation.

The static clearance does not read your saves. It reports the assumed 0.52/0.51 comparison as an informational, out-of-scope limitation (`save_format_assumed`), not as a compatibility failure, because the beta never transfers saves. A detected save-format downgrade would be a real finding, but this deployment path never detects one.

## Wizard steps

The wizard is a linear sequence with Back and Next. Next is enabled only when the current step validates. Every step states what is read-only and what will be written.

| Step | Purpose |
|---|---|
| 0. Workspace | Create or open the workspace folder. |
| 1. Sources | Select the OpenMW config, mod root, and optional settings. |
| 2. Inputs | Load or generate the clearance, choose the atlas policy, supply texconv. |
| 3. Output | Choose staging, target root, and preset. |
| 4. Workflow | Choose build-only, manual transfer, USB, or wireless. |
| 5. Review | Review every value and the generated TOML, then run. |
| 6. Build | Watch stages, warnings, and progress; cancel or resume. |
| 7. Result | Read the bundle result, limitations, and blockers. |
| 8. Device | Select a device and run preflight. |
| 9. Transfer | Choose verification and apply. |
| 10. Done | Read the final paths and launcher arguments. |

### Step 0. Workspace

Create or open a workspace folder. The workspace holds:

- The generated TOML.
- `workspace.json` and the stage records.
- The last build result JSON.
- Logs under `<workspace>/logs/`.
- Staging, by default.

The folder must be writable, outside any Git repository, outside the source game tree, and outside the mod tree. The suggested location is `<user profile>\TotalOverhaulMobile`; a OneDrive-redirected Documents folder is never suggested.

Opening an existing workspace offers Resume when stage records or a deploy journal exist. It never auto-starts a job. The step also states that you supply the game and the overhaul.

### Step 1. Sources

Select `openmw.cfg` or the folder that contains it. Optionally select a base config, a mod root, and the PC `settings.cfg`.

The per-user OpenMW config folder is offered as a candidate from the Windows known folder (`SHGetKnownFolderPath`) and is never preselected. The candidate list is not a decision: no candidate is used without explicit confirmation.

The wizard parses the selection with the existing inventory config parser and shows:

- Data-directory count.
- Content and groundcover counts.
- Missing data directories.
- Unsafe or overlong paths reported by `paths.check`.

These values describe the profile as read. The step does not modify the profile.

### Step 2. Inputs

Select or produce the compatibility clearance JSON, choose the atlas policy, and supply texconv when required.

**Clearance.** The panel shows:

- `basis` verbatim, plus the fixed label "static check, not runtime verification" for a file whose `generator` is `tom audit`.
- Counts per verdict.
- Every `unknowns` and `warnings` entry verbatim, in a scrollable list with copy.
- Staleness. The wizard recomputes `source_config_sha256` from the current resolved config. If it differs, Next is disabled with the reason and the action "Re-run audit".
- Provenance. A clearance without `generator` or `source_config_sha256` is accepted as in alpha and labeled "external clearance, provenance unknown; static or runtime status unknown". It is never described as verified.

The Run audit action runs an ordinary job with progress and cancel. It writes `<workspace>/compatibility-clearance.json` by default and sets `build.compatibility` to that path. A cancelled audit leaves the previous file intact and creates no partial file. The equivalent CLI call is shown on the Review step.

**Atlas policy.** `pinned-required` is the alpha default and needs the pinned texconv. `keep-original` is an explicit opt-in that is not reference-equivalent. Neither is preselected. Both state their size and quality consequence, and the pinned hash and the requirements documentation link are visible. Texconv SHA-256 is checked against the pinned value before Next.

**What this step does not do.** It does not turn a static clearance into a runtime result, does not inspect archive members, and does not resolve an unknown for you. Those limits are listed under [Static limitations](#static-limitations-and-what-the-wizard-will-not-claim).

### Step 3. Output

Choose the staging folder, the target root, and the preset. The default target root is:

```text
/storage/emulated/0/TOM/OpenMW
```

The wizard checks that staging is outside the repository and the source trees, compares free space against the budget plus `local_reserve_gib`, and reports Windows long-path status. The target root is the game folder the launcher will select, not the launcher's own user-files root. The generated config directory is the non-overlapping sibling `<target_root>-config`.

### Step 4. Workflow

Choose one workflow:

- Build only.
- Build + manual transfer.
- Build + USB ADB.
- Build + wireless ADB.

All four are equal-weight options and none is preselected. USB and wireless appear side by side with the same wording and the same later steps. The route changes the label and the instructions, not the build, the payload, or the deployment implementation.

### Step 5. Review

Review a summary of every value and its source, the path of the generated TOML, and the equivalent `tom.exe` commands. The summary covers the workspace, sources, clearance, atlas policy, encoder, staging, target root, preset, and the chosen workflow.

Writing the TOML is the only side effect of this step. The TOML round-trips through `load_config`, so `tom.exe` can resume the GUI's stages with the same keys. No build or device action starts until you continue.

### Step 6. Build

The build runs `run_build` and shows:

- The stage list with state: pending, resumed, running, done, or failed.
- Current-stage counters where the stage reports them.
- Overall elapsed time.
- Warnings and limitations verbatim.

Stage names and order are `inventory`, `mobile-config`, `texture-plan`, `atlas`, `textures`, `assemble`, and `bundle`. Only `textures` and `assemble` report item counters; the other stages show an indeterminate bar instead of an estimate.

Cancel requests a cooperative stop. See [Progress, cancel, close and resume](#progress-cancel-close-and-resume).

### Step 7. Result

The result shows:

- Bundle path.
- File and byte counts.
- Payload digest.
- Warnings.
- Limitations.
- `transfer performed: no`.
- `runtime verified: no`.

It also shows `BuildResult.deployment_blockers` verbatim, with code, detail, and samples, and states that the bundle is not deployable to a device until they are resolved.

For the manual workflow, this step opens the generated manual-transfer instructions and launcher settings. Build-only ends here. When blockers are present and are not all limitations the static audit always reports (see [Result, blockers and verification](#result-blockers-and-verification)), the wizard does not offer steps 8 to 10 for that result and offers a "return to inputs" action instead. This is a wizard display policy only; a direct `tom deploy` keeps the alpha behavior and its documented operator responsibility. Build-only and manual transfer are unaffected by a blocker display.

### Step 8. Device

This step is reached only for USB or wireless, and only when the last build result has no deployment blockers, or has only the fixed set of static-audit limitations described below. In the latter case, the step shows every such limitation in full and requires an explicit, unchecked-by-default acknowledgment before Next is enabled, in addition to the device identity confirmation below. The acknowledgment is tied to this exact build and device; selecting a different device, or producing a new build, clears it. If any blocker is outside that fixed set, the step states that no acknowledgment can override it, shows the blockers, and keeps Next disabled even after you select and confirm a device.

The wizard takes a user-supplied ADB path (platform-tools version 30.0.0 or newer), shows the parsed `adb version` result, and then shows transport instructions, the device list, and preflight.

The list comes from the existing `devices.discover`. Each row shows serial or `host:port`, route (USB or wireless), state, and model. Rows in `unauthorized`, `offline`, or ambiguous states are shown but not selectable, with the reason and the fix. Nothing is preselected, including when exactly one device is present. Refresh is manual.

After selection, the wizard reads the device identity with the existing `device_identity` and requires a confirmation checkbox naming the model and serial before preflight. Preflight is the existing `--dry-run` path: identity, target app, free bytes minus reserve, target ownership, and recognized installation. No write occurs during preflight.

USB instructions are:

1. Enable Developer options and USB debugging.
2. Connect a data-capable cable.
3. Accept the RSA prompt on the phone.
4. Select Refresh.

Wireless instructions are:

1. Enable Wireless debugging.
2. Run `adb pair <host:port>` in your own terminal. The wizard shows the command but never handles the pairing code.
3. Use the wizard's Connect field for `adb connect host:port` (no secret), or run it in the terminal.
4. Select Refresh.

The configured transport is enforced against the selected row, as in alpha. The wizard never switches route, never enables debugging, and never persists pairing data. The test-only `--wsa-test-identity` flag is not exposed in the GUI.

### Step 9. Transfer

Choose the verification level:

- `sizes` (default): transfer exit status, exact path coverage, and sizes.
- `full` (opt-in): device SHA-256 readback in bounded batches.

Then apply. Progress is shown in batches, with files and bytes.

If the target or config directory is a recognized installation with a different payload or changed owned files, the wizard shows the backend's exact replacement prompt in a modal dialog. The default button is Cancel. A replacement is explicit and is never inferred from a folder name.

### Step 10. Done

The done page shows:

- The route.
- The target and game root.
- The config root.
- The verification level achieved.
- `runtime verified: no` as a separate field.
- The launcher game folder and command line.

Copy buttons are provided for paths and arguments. Setting the launcher's Command line preference is a launcher-owned write. The wizard does not claim to have performed it.

## Build-only and manual transfer

Build-only and manual transfer are supported workflows, not reduced modes. They use the same build and the same payload as a deployment; only the transfer differs.

- **Build only.** Choose this on the Workflow step. The run ends at the Result step. No ADB path, serial, or device is needed. The payload, final manifest, generated config, and launcher instructions are written to the workspace.
- **Build + manual transfer.** Choose this on the Workflow step. The run ends at the Result step and opens the generated manual-transfer instructions plus launcher settings. You copy the payload and config yourself and check the result against `final-manifest.jsonl`.

Manual transfer has no journal, no on-device readback, and no automatic resume. A later automated deploy to the same unmarked target or config directory refuses to adopt it (`target_not_owned` or `config_not_owned`). Use a new target, or remove the manual copy with your own tools first. Full instructions: [manual transfer](manual-transfer.md).

## USB and wireless deployment

USB and wireless are one implementation with equal feature support. The wizard adds no transport-specific logic beyond instructions and the optional `adb connect` action. Both routes require the same explicit selection, identity confirmation, preflight, verification choice, and replacement confirmation. The route label changes in reports; the deployment behavior does not.

Neither route is preselected. A phone visible on both routes is reported as a duplicate and you must pick one row; the wizard does not merge rows or pick a route. If the selected route drops, the run stops and resume needs an explicit re-selection. The wizard never switches routes silently.

Deployment is unavailable while the last build result reports blockers. The bundle must first be made deployable by fixing the profile and running a new audit or build, as the blocker detail states.

For the full transport, journal, replacement, and verification rules, see [USB and wireless deployment](deploy.md). This page covers only the wizard layer.

## Progress, cancel, close and resume

### Build progress and cancel

Build callbacks run on the worker thread and are marshaled to the UI through a queue. The backend never imports `tkinter`, and a callback never raises into the build.

Cancellation is cooperative. `run_build` checks the cancel event before each stage, after each stage, and between files in `textures` and `assemble`. A cancelled build raises `BuildError("cancelled", "build cancelled")` with `.stage` set and returns no `BuildResult`. The interrupted stage has no complete record. Rerunning the same TOML with resume enabled continues from the last recorded work: texture batch records and `assembly-state.json`.

### Deploy progress and cancel

Deploy progress reports files and bytes done and total, plus batch position. Cancellation is not an exception: the deploy returns a `DeployReport` with:

- `cancelled=True`.
- Warning `cancelled_before_batch` or `cancelled_after_batch`.
- A journal that resumes from the same place.

The wizard treats `cancelled=True` as a stopped job, not as an error, so it does not route it through the error catalog.

### Closing the window during a job

Closing the window requests cancel, waits up to a bounded time for the worker to reach a checkpoint, then asks whether to keep waiting or exit. Exiting mid-file relies on the same interruption recovery as a killed CLI process. Nothing is claimed to be complete just because the window closed.

### Reopening a workspace

Reopening a workspace reads `workspace.json` and the stage records. Resume reruns the same TOML with resume enabled. Changed inputs invalidate stages exactly as in alpha. The wizard names the stages that reran and states that a changed input or code digest caused it. The workspace keeps the last build result JSON, so the Result and Device steps show the same blocker list after a restart without re-deriving it.

### Recovery table

| Situation | What to do |
|---|---|
| Build cancelled, or the window closed during a build | Reopen the workspace and resume. The same TOML continues from the last recorded stage work. |
| Build stage failed | Read the error and Details. Fix the reported input or environment, then rerun. A failed stage has no complete record and is not reused. |
| Clearance is stale | Re-run audit on the Inputs step. Next stays disabled until the current `source_config_sha256` matches. |
| Clearance audit was cancelled | The previous clearance file is intact and no partial file is written. Re-run audit when ready. |
| Result shows deployment blockers | If any entry is outside the fixed static-audit limitations, the bundle is not deployable in the wizard; fix the profile and rerun the audit or build. If every entry is one of those limitations, device steps are reachable after an explicit acknowledgment at step 8. |
| Deploy cancelled | Treat it as stopped, not failed. Rerun the same deploy; the journal resumes from the same batch. |
| Free space shrank since the last run | Preflight or the periodic check blocks before the next batch. Free space or choose a new scoped target. |
| Pre-existing non-empty target or config directory without a marker | The deploy refuses to adopt it. Choose a new scoped target, or move the unrelated data yourself. |
| Config directory contains changed or runtime-written files | The deploy refuses unless you confirm a recognized replacement. The existing files are backed up to the bundle first. |
| New build with a new payload digest | The old journal and marker do not match. Deploy to a new scoped target, or use the explicit recognized-replacement path. |
| USB cable unplugged or adb reports `offline` mid-batch | Reconnect, confirm the phone authorizes the host, select the device again, and rerun. The interrupted batch is unverified and is re-pushed. |
| Wireless route drops | Re-run `adb connect` for the current address, select the phone again, and rerun. The same identity resumes. |
| Wireless reconnect gives a new `ip:port` | Use the new address. The journal is keyed by identity, not the old serial. |
| A different phone appears at a reused `ip:port` | The identity digest does not match. The journal and selection are refused. Do not force it. |
| Replacement prompt is open | The default is Cancel. Cancel leaves the existing installation unchanged. Confirm only when you intend to replace it. |
| A confirmed replacement was interrupted | Rerun the same deploy. The journal's acknowledgement for that exact marker generation lets the run finish without a new prompt. If the journal no longer matches, the run fails closed. |
| An interrupted replacement refuses `replacement_incomplete` | The journal cannot prove the earlier acknowledgement for this marker generation. Pass `--replace-recognized` and confirm to finish it explicitly, or choose a new scoped target. |
| Interrupted marker temp file | Rerun the same deploy. A valid temp marker plus the matching journal claim is claimed automatically. A malformed, foreign, unjournalled, or extra-entry directory fails closed. See [deploy recovery](deploy.md#interrupted-marker-writes-and-replacement-recovery). |
| Manual copy interrupted | Rerun the copy or re-copy the remaining files, then repeat the coverage and size checks. Do not trust a same-size file. |
| The wizard shows "internal error" | Read the log path shown. Logs stay in `<workspace>/logs/` and contain local paths, not secrets. |

The recovery rules for markers, journals, and replacement come from the alpha backend and are unchanged by the GUI. Do not delete an unmarked directory or unrelated files to force ownership.

## Result, blockers and verification

The GUI keeps three result fields separate:

1. Transfer completion.
2. Verification level achieved (`sizes` or `full`).
3. Runtime verification, which is "no" unless a device runtime check was actually performed.

A successful build does not mean the game runs. A successful transfer, including a full SHA-256 readback, does not mean the game starts, loads every plugin in order, renders correctly, or remains stable.

### Blockers

If the build result contains any `deployment_blockers` entry, the bundle is not deployable to a device. The Result step shows each entry verbatim, with code, detail, and samples, and offers "return to inputs".

Steps 8 to 10 stay unreachable for that result unless every entry is one of these fixed, typed static-audit limitations, which the static audit can never resolve on its own and which Total Overhaul's ordinary profiles routinely report:

- `target_filesystem_unproven`: no device probe has run yet.
- A capability reported `needs_device_test` (for example `device_runtime`, `textures`, `media`, `postprocessing`, or `storage_launcher`): the static audit can only mark these as needing a runtime check, never prove them incompatible.
- `source_profile_assumed`: the audit always derives against a fixed PC profile rather than a detected one.
- `save_format_assumed`: the static clearance assumes the PC source is 0.52 and the target is 0.51, but it never reads your saves and the beta never transfers them. The comparison is informational and out of scope for a mod-only deployment, not a detected incompatibility. Save support can be revisited when Android OpenMW updates.
- `archive_members_not_scanned`: Total Overhaul's ordinary profiles use fallback archives, and their members are never scanned, so configuring one is not by itself proof of a broken profile. This only applies when no content or groundcover entry is also reported missing; a real missing-file finding stays a hard stop regardless of archives.

A capability reported `blocked` (for example a detected save-format mismatch) is a different, stronger finding than `needs_device_test` and always stays a hard stop, as does any entry that does not match one of the shapes above. A real missing plugin, a blocked Lua or engine capability, or any other non-baseline entry keeps Next disabled on the Device step even after you check the acknowledgment box. When only the fixed limitations above are present, step 8 requires an explicit acknowledgment of them, tied to the exact build and device, before continuing (see [Step 8. Device](#step-8-device)).

This is a display policy, not new enforcement. The alpha backend and the direct `tom deploy` path keep their existing behavior and operator responsibility. Build-only and manual transfer remain available.

The blocker codes are the packaging codes (`compatibility_unresolved`, `target_filesystem_unproven`, `shadow_omission_conditional_only`). The error catalog gives each a title, a next action taken from the blocker detail, and a Copy button.

### Verification levels

| Level | What is checked | Limit |
|---|---|---|
| `sizes` (default) | Transfer exit status, exact path coverage, and sizes | Same-size corruption cannot be excluded. |
| `full` (opt-in) | Device `sha256sum` in bounded batches, compared with the final manifest | Slower; still does not prove runtime success. |

Critical generated files and the installation marker are pulled back to the host and hashed at either level. Manual transfer has no automated journal or on-device readback; you perform your own checks.

## Error messages and logs

The error catalog maps each backend code to:

- A one-line title.
- What happened.
- What was not changed in the source and on the phone.
- The next action.

The raw code and detail are always available under Details with a Copy button. Unknown codes fall back to code plus detail and never show a traceback in the main view. Unexpected exceptions are written with a traceback to the workspace log and shown as "internal error" with the log path.

Codes introduced for the beta are listed in [release-beta.md section 6](../release-beta.md#6-error-messages). The catalog also covers `AdbError` instances as `adb_error`, `adb_argv_too_long`, and `adb_timeout`.

Logs stay in `<workspace>/logs/`. They contain local paths that belong to you and no secrets. Nothing is sent anywhere.

## Static limitations and what the wizard will not claim

These limits are part of the planned beta. They do not change the alpha evidence or the alpha limitations. The authoritative user-facing list remains [reference results and limitations](limitations.md).

### Clearance is static

The `tom audit` clearance records a static basis: plugin presence in a scan root plus the Lua API revision. It is not runtime verification. A `verified` item means the name was present as a loose file, `lua_api` was not blocked, and `engine_identity` was verified. Presence alone never produces `verified`.

The clearance shows:

- Every capability whose status is not `verified`, verbatim.
- Every blocker finding.
- `archive_members_not_scanned: <n>` when a fallback archive is configured.
- `source_profile_assumed: openmw-0.52.0` because the PC engine version is not detected.

BSA and BA2 members are not inspected. Archive compatibility is not claimed. A blocked item yields the existing `compatibility_not_verified` structural blocker, so assembly stops. Capability unknowns yield `compatibility_unresolved`, which is deployment-only and does not stop assembly.

A clearance without `generator` or `source_config_sha256` is external, with unknown provenance and unknown runtime status. It is accepted as in alpha and is never described as verified. A stale `source_config_sha256` disables Next until you re-run audit.

### Deployment can be unavailable

A build result whose `deployment_blockers` include anything beyond the fixed, typed static-audit limitations (see [Result, blockers and verification](#result-blockers-and-verification)) is not deployable in the wizard. The wizard shows the local bundle and returns you to inputs. It does not silently deploy around the blockers, and it does not reclassify them. When only those fixed limitations are present, deployment is reachable only after you explicitly acknowledge them for the exact build and device.

### Runtime, devices and Windows editions

The beta gate does not claim:

- Device runtime on any phone.
- Real-device USB or wireless transfer beyond the existing alpha evidence.
- Behavior on other Windows editions than the build host and the sandbox.
- Runtime compatibility of any plugin.
- Compatibility of archive members.
- Any deployment while a blocker outside the fixed static-audit limitations is present.
- That a clearance is runtime verification.

The existing alpha evidence and its gaps are unchanged: the reference payload transfer is only partially verified, the WSA loopback session used a synthetic fixture, and the reference runtime result is one user report on one device.

### Atlas and visual limits

`keep-original` keeps the atlas byte-identical, records that it exceeds the assumed 16384 px limit, and is not reference-equivalent. The pinned encoder path is validated with decoded BC1 normal-map metrics in synthetic tests; it was not run against the real game assets or the device in the alpha evidence, and there is no human visual review. The maximum texture size of 16384 is assumed, not probed.

### Scope limits

The beta does not add:

- New texture tiers.
- Media transforms.
- BSA repacking.
- Save migration.
- Pairing-code handling.
- Auto-enabling Android debugging.
- Auto-update, telemetry, or any network access other than ADB.
- Other devices as tested targets.

## Equivalent CLI commands and reproducibility

The review step will show the exact commands for the current session. The representative forms are:

```text
tom.exe audit --config <workspace>\total-overhaul-mobile.toml --out <workspace>\compatibility-clearance.json
tom.exe build --config <workspace>\total-overhaul-mobile.toml
tom.exe deploy --bundle <bundle> --config <workspace>\total-overhaul-mobile.toml --serial <serial> --dry-run
tom.exe deploy --bundle <bundle> --config <workspace>\total-overhaul-mobile.toml --serial <serial> --apply
```

The generated TOML round-trips through `load_config`. Running `tom.exe build` with it resumes the GUI's stages with the same stage keys. A GUI session is therefore reproducible without the GUI, and the GUI adds no hidden state that the CLI cannot read.

## Documentation status and acceptance

This page is the draft user guide for the planned beta:

- Every wizard step is covered.
- USB and wireless are covered equally.
- Build-only and manual transfer are covered.
- Recovery, blockers, verification, and static limitations are covered.
- The alpha limitations page is linked and unchanged in substance.

The final wording pass depends on GUI integration and inspection of the required GUI states. The planned acceptance evidence is a source-run inspection of every required state, then packaged screenshots from the exact candidate zip. Until those exist:

- Do not cite this page as proof that the GUI is implemented.
- Do not quote a label here as final shipped wording.
- Do not treat any static clearance or successful transfer as runtime verification.

For the supported alpha workflow, start at the [user documentation index](index.md). Related pages: [prerequisites](prerequisites.md), [build-only workflow](build.md), [manual transfer](manual-transfer.md), [USB and wireless deployment](deploy.md), [launcher setup](launcher.md), and [limitations](limitations.md).
