# USB and wireless deployment

USB and wireless are first-class, equally supported routes through the same implementation. Features are not disabled or ranked by route. The route label changes in reports; the deployment behavior does not.

The two routes share one implementation and pass the same synthetic parity suite. The real ADB backend has additionally completed a loopback session, using the test-only `--wsa-test-identity` path, against a Windows Subsystem for Android guest: a fresh synthetic transfer of 5 files and 41,251 bytes, a resumed apply after a Windows `adb shell` CRLF marker-readback failure (readback now uses `adb exec-out`), verify-only, a disconnect/reconnect that kept the same identity digest and journal, a no-write re-apply, and a full SHA-256 readback. That session did not launch OpenMW, so runtime was not verified. The reference full-overhaul run predates the new backend, and its transfer route is not recorded in the repository evidence. See [limitations](limitations.md).

## What is the same on both routes

- Explicit device selection. There is no default device.
- Device identity grouping and stale-journal rejection.
- Fresh free-space checks before the first batch, periodically during transfer, and on resume.
- Manifest-backed batches bounded by file count, bytes, and encoded command-line length.
- A persistent journal with `planned`, `pushed`, and `verified` states.
- The same target ownership marker and replacement rules.
- The same default and opt-in verification levels.
- The same progress, cancellation, and finalization behavior.
- No silent route switching.

## Before you deploy

1. Complete a build-only run and keep its output directory unchanged. See [build](build.md).
2. Install or update user-supplied platform-tools. Check `adb version`; the minimum is 30.0.0 because `adb pair` is required for wireless pairing. The reference host uses 37.0.3.
3. Choose the target game folder. The tool writes to a new scoped installation directory and claims it with `<target>/.tom-install.json`. The generated config is written to a separate tool-owned sibling directory, `<target>-config`, claimed with `<config>/.tom-config.json`; the launcher's own user config directory is never written.
4. Measure the phone's free space immediately before deployment. The hard cap is that value minus the configured reserve; the deploy default is 1 GiB (`deploy.device_reserve_gib`), and you can raise it with `--reserve-gib`.
5. Decide whether you need the default `sizes` verification or the opt-in `full` SHA-256 readback. Use `deploy.verification` in `[deploy]` or `--verification`.
6. Close anything that writes to the same target. Do not point the deploy at your saves or at unrelated phone data.

The deploy command is:

```text
tom deploy --bundle <bundle-dir>
tom deploy --bundle <bundle-dir> --config <total-overhaul-mobile.toml> --serial <adb-serial-or-host:port> --dry-run
tom deploy --bundle <bundle-dir> --config <total-overhaul-mobile.toml> --serial <adb-serial-or-host:port> --apply
```

Without `--apply`, `--dry-run`, or `--verify-only`, only the local bundle is checked and no device is contacted. `--dry-run` discovers and selects the device, reads identity and free space, and performs the rest of preflight, but writes nothing. `--apply` transfers. `--verify-only` re-checks an existing journal without pushing. `--serial` is always explicit; there is no default device. `--adb` accepts the adb command tokens, defaulting to `adb`.

The deploy options are:

```text
--bundle PATH             assembled bundle directory
--config PATH             TOML configuration file
--serial SERIAL           explicit adb serial or ip:port
--adb COMMAND [COMMAND…]  adb command tokens (default: adb)
--verification LEVEL      sizes (default) or full
--reserve-gib N           device free-space reserve
--replace-recognized      allow replacing a recognized installation after confirmation
--game-root PATH          absolute device game root containing the scoped target
--apply                   transfer files
--dry-run                 device preflight only; write nothing
--verify-only             verify an existing journal; push nothing
--wsa-test-identity       test-only: scoped identity for a verified WSA guest
--json                    machine-readable output
```

`deploy.adb`, `deploy.serial`, `deploy.transport`, `deploy.verification` and `deploy.device_reserve_gib` in `[deploy]` supply defaults. Command-line values win. A configured `deploy.transport` is enforced against the selected row: if you configured `wireless` but selected a USB serial, the deploy refuses with `transport_mismatch` before any file is written. None of these values enter a build stage key. The target itself always comes from the bundle's `manual-transfer.json`; `--game-root` only widens or narrows the safety scope and defaults to the target's parent.

## Game folder and config layout

The deploy uses one non-overlapping layout. The scoped game folder holds `Data Files` and the ordered `mod-NNNN` siblings, and the tool-owned config directory is a sibling of the game folder, never a child:

```text
game folder (payload target):  /storage/emulated/0/TOM/OpenMW
tool-owned config directory:   /storage/emulated/0/TOM/OpenMW-config
launcher user-files root:      /storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW
```

In this layout the launcher user-files root, including `resources/vfs-mw`, is read by the generated override but is never written, and the launcher's own user config directory (`.../files/OpenMW/config`) is never written. The config directory defaults to `<target_root>-config`; if you use a different target root, the generated instructions JSON and deploy report give the exact paths. The build refuses a generated config directory inside the launcher user-files root, and deployment refuses the known launcher user config location (`config_root_launcher_owned`).

Planning refuses a config directory that is nested in, equal to, or a parent of the payload target (`config_target_overlap`). A pre-existing config directory is refused unless it contains this tool's `.tom-config.json` marker (`config_not_owned`). A directory with the marker for another payload or device is refused unless you pass `--replace-recognized` and confirm; changed owned files, such as a runtime-written `settings.cfg`, are also refused until you confirm replacement. On confirmation the existing config files are pulled to `<bundle>/backup/<event>/<role>/` on the host before they are overwritten. Each replacement event gets its own directory, so an earlier backup is never overwritten. A repeated attempt reuses an existing backup only when its bytes still hash to exactly what is on the device now; a newer runtime write gets its own backup directory and the earlier one is kept.

A repeated apply against a completed installation with the same payload is safe: identical files are left untouched with their exact bytes, and the report counts them as skipped. `--verify-only` re-checks the payload and the complete config marker and hashes without pushing anything.

## Authorize USB debugging

1. On the phone, open Settings, About phone, and tap the build number seven times to enable Developer options if it is not already enabled.
2. Open Developer options and turn on USB debugging.
3. Connect a data-capable USB cable. A charge-only cable will not enumerate.
4. On the phone, accept the RSA fingerprint prompt for this computer. If you do not see it, unplug and reconnect the cable and check the notification shade.
5. Run `adb devices -l`. The row must be in the `device` state, not `unauthorized` or `offline`.

The tool does not enable debugging for you and does not bypass the authorization prompt. If the row is `unauthorized`, accept the prompt on the phone and check again. If it is `offline`, reconnect the cable or restart the local adb server, then check again.

## Pair and connect wireless debugging

Wireless debugging is an Android 11 or newer feature. The phone and the host must be able to reach each other on the same network for the session.

1. On the phone, open Developer options and turn on Wireless debugging.
2. Choose "Pair device with pairing code". The phone shows an IP address, a pairing port, and a six-digit code.
3. On the host, run:

   ```text
   adb pair <ip>:<pairing-port>
   ```

   Enter the six-digit code at the adb prompt. The code goes to adb, not to this tool.
4. Return to the Wireless debugging screen and note the connect IP address and port. The connect port is usually different from the pairing port.
5. Run:

   ```text
   adb connect <ip>:<connect-port>
   ```

6. Run `adb devices -l` and confirm the wireless row is in the `device` state.

The pairing code and the ports change. A new pairing or a reconnect can assign a new `ip:port` for the same phone. The tool deliberately does not accept, log, or persist a pairing code. It expects you to run `adb pair` and `adb connect` yourself so no secret enters the tool, its logs, or its journal.

If pairing fails, confirm that both devices are on the same network, that the pairing dialog has not expired, and that the host firewall allows the local adb connection.

## Select one device

Discovery reads `adb devices -l` and groups rows by device identity, not by the adb serial. A phone attached by USB while wireless debugging is on appears as two rows. The tool reports the duplication and requires you to pick one row. It does not merge them and does not pick the first row.

Selection refuses, with a distinct result for each case:

- missing device
- unauthorized device
- offline device
- ambiguous serial
- unknown route
- the same identity visible on two routes

The adb serial and `transport_id` are routing values. Within a session the tool passes an explicit transport, and it strips `ANDROID_SERIAL` from the child environment so an inherited value cannot choose a different phone.

If the selected route drops, the tool stops. Resume needs an explicit re-selection. Any route to the same identity is acceptable, but the tool never switches routes silently.

Device identity is read through the shell from `ro.serialno`, `ro.build.fingerprint`, and `ro.product.model`, then reduced to a digest. If `ro.serialno` is unreadable, the tool refuses with `identity_serialno_unreadable` rather than guessing; there is no general fallback. The only exception is the explicit, test-only WSA path described below.

## WSA test identity (test-only, opt-in)

A Windows Subsystem for Android image may report an empty `ro.serialno`, so the normal identity gate refuses it. The `--wsa-test-identity` flag exists only for local test deployments against the WSA emulator. It is not a general fallback and must not be used for a physical phone.

When the flag is present, all of the following must hold, or deployment fails closed with a `wsa_` code and writes nothing:

- The explicitly selected serial is exactly `127.0.0.1:58526`. `localhost`, another port, USB, a physical-device serial, or any other wireless endpoint is refused before identity properties are read.
- The guest reports the verified WSA product `windows_x86_64`, brand `Windows`, and model `Subsystem for Android(TM)`.
- `ro.build.fingerprint` matches the WSA `Windows/windows_x86_64/windows_x86_64:<release>/<build>/<incremental>:user/release-keys` form.
- `uname -r` reports a `windows-subsystem-for-android` kernel.
- `settings get secure android_id` returns a non-empty 16-hex-digit value that is not a known placeholder.

The raw `android_id` is never written to a report, journal, marker, or error. It is hashed with a fixed tool domain and the local host name, then joined with the verified fingerprint and model into the identity digest. A different guest id, host, or build produces a different digest, so an earlier journal and install marker cannot be resumed or replaced silently. Reconnect the same guest at the same endpoint with the same id and the same journal resumes.

This remains a test-only path. Do not use it to make an unknown device look supported, and do not relax the normal identity gate for physical devices.

## Preflight

Before pushing, the deploy rechecks:

- The selected device identity.
- The target ownership marker.
- Fresh free space on the target parent, read with the device's own filesystem reporting because `/storage/emulated` is FUSE.
- That the recorded journal, if any, belongs to this payload digest, target, and identity digest.

Target app and build compatibility is established by the build's compatibility stage and carried in the plan. A missing or mismatched payload digest, a stale journal, a different identity, or insufficient space blocks the deploy before any batch is pushed.

## Target ownership and replacement

The tool creates a new scoped installation directory under the game root you choose and writes the marker first:

```text
<target>/.tom-install.json
```

The marker schema is `tom-install-1` and records:

- install id
- payload digest
- identity digest
- state: `incomplete`, `replacing`, or `complete`

Rules:

- A pre-existing non-empty directory without this marker is refused.
- A directory with a marker for a different payload is a recognized installation. It is refused unless you pass `--replace-recognized` and confirm the replacement.
- A confirmed replacement records the acknowledgement in the bundle journal and rewrites the marker to state `replacing` before deleting anything. The marker stays on the device until the new installation is complete, so an interrupted replacement is still clearly owned.
- A plain rerun finishes the one interrupted replacement that the journal proves was already confirmed for that exact marker generation. A different, later replacement, including one after you reverted the target to another payload, still needs `--replace-recognized` and a new confirmation.
- A `replacing` marker is never adopted on its install id alone; it must carry the payload and identity of the selected bundle and the rewrite the journal recorded.
- Before deleting anything, the tool re-reads the marker and the target listing and verifies the full marker generation, then writes, reads back and re-lists the `replacing` marker. It deletes only the freshly listed entries except the marker itself, and never when a `saves` directory is present.
- The tool never deletes outside the selected scoped target. A confirmed replacement touches only that target's contents; it never deletes saves or unrelated data.
- A recognized replacement is explicit. It is not inferred from a matching folder name.

The config directory has the same ownership model with a separate marker:

```text
<config>/.tom-config.json
```

- A pre-existing non-empty config directory without the marker is refused before any target or config write.
- A marker for another payload or device is a recognized config directory. It is refused unless you pass `--replace-recognized` and confirm.
- Changed owned config files, including a `settings.cfg` rewritten by OpenMW, are refused unless you pass `--replace-recognized` and confirm; the existing files are backed up on the host first.
- Identical files are not rewritten, so a repeated apply preserves their exact bytes.

`--replace-recognized` is part of the reviewed alpha interface. The confirmation prompt is required; do not automate around it. The prompt is written to stderr so `--json` stays machine-readable.

## Batches, journal, and resume

Batches are bounded by file count, bytes, and the encoded length of the command on both the host and the device. Host command lines stay under the Windows limit of 32,767 UTF-16 units, with a reviewed default host budget of 30,000 characters. The device shell command budget defaults to 4096 bytes and is configurable. Device file lists go through stdin rather than a giant argv. Listing is NUL-safe, uses bounded records, caps the record count at the expected count plus a margin, and applies per-command timeouts scaled by bytes. Spaces and Unicode paths round-trip.

The journal lives at:

```text
<bundle>/transfer/<sha256(payload_digest|target|identity_digest)[:16]>/journal.json
```

Each batch moves through `planned`, then `pushed` (adb exited 0), then `verified` (the listed sizes match). On resume:

- The identity, target marker, and fresh free space are checked again.
- Every file in a batch that is not `verified` is deleted from the owned target and pushed again.
- A same-size file is never trusted without a `verified` journal entry.
- A journal for a different payload digest or target is not used.
- Previously verified batches are not re-pushed.

Cancellation with Ctrl+C leaves the current batch un-verified and the journal consistent. Rerun the same command to resume.

### Interrupted marker writes and replacement recovery

Both markers are written as `<marker>.tom-part` and then renamed. If the connection drops between those steps, the directory is left holding only the temp file. The next run may claim that directory only when all of these hold:

- the temp file is a valid marker with this tool's schema;
- its payload digest and device identity digest match the selected bundle and device;
- its install id and creation time match the durable claim in the bundle journal (the config marker uses the recorded config claim);
- it is the only entry in the directory.

A malformed, empty, foreign, unjournalled or extra-entry temp marker fails closed (`target_marker_invalid`, `config_marker_invalid`, `target_not_owned` or `config_not_owned`) and nothing is changed. A file named like this tool's marker is never treated as ownership evidence by itself.

A confirmed replacement records the intent in the journal before any mutation and rewrites the target marker to `replacing` before deleting old entries. The marker remains until the new payload is complete. If the connection drops during deletion or any later step, rerun the same command; the recorded acknowledgement lets the rerun finish without a new prompt. The acknowledgement names one exact marker generation (install id, creation and update times, payload, identity and state), so it only finishes that replacement. A later run that rewrites the same install id, for example after you revert to an earlier payload, is a different generation and needs `--replace-recognized` and a new confirmation. A `replacing` marker is resumed only when it still carries that run's payload and identity and the exact rewrite the journal recorded; a stale or unrelated `replacing` marker fails closed as `replacement_incomplete`.

Before deleting anything, the tool re-reads the marker and requires the complete inspected generation to be unchanged. It then writes the `replacing` marker, reads it back, and lists the target again. Deletion acts only on that fresh listing, removes every entry except the marker itself, and never runs if a `saves` directory is present. Nothing outside the selected scoped target is ever removed.

If a temp marker is empty or malformed, for example because the connection dropped after the temp file was opened but before its contents arrived, recovery fails closed by design (`target_marker_invalid` or `config_marker_invalid`). No directory is adopted and nothing is deleted. To recover deliberately, first make sure no deploy is running and the device is still connected. Inspect the directory. If it contains only the exact temp marker (`<marker>.tom-part`), you may remove that one temp file with your own file manager, which leaves an empty directory that the next run treats as fresh; otherwise choose a new scoped target (or a new sibling config directory) and leave the unknown files alone. Never rename a temp marker to the real marker name to force ownership, and never delete unrelated files.

Recovery fails closed when the journal is missing or no longer matches the payload, target or identity, or when a `replacing` marker has no matching journal claim. In that case choose a new scoped target directory. Do not delete an unmarked directory or unrelated files to force ownership.

## Verification levels

| Level | What is checked | Limits |
|---|---|---|
| `sizes` (default) | Transfer exit status, exact path coverage against the final manifest, and sizes. Missing, extra, and size-mismatched files block finalization. No duplicate full hashing. | Same-size corruption cannot be excluded. |
| `full` (opt-in) | Device `sha256sum` in bounded batches, compared with the final-manifest hashes. No local re-hash. | Slower; still does not prove runtime success. |

Always, regardless of level: the generated config files and the installation marker are pulled back to the host and hashed.

A successful transfer result has three separate fields:

1. Transfer completion.
2. Verification level achieved.
3. Runtime verification: "not verified" unless a device runtime check was actually performed.

Do not collapse these into a single "verified" claim.

## Progress and cancellation

Progress reports files and bytes, done and total, per batch. Cancellation stops at a batch boundary and leaves the journal consistent. The tool does not use long sleep polling and does not run an unbounded `find -exec`.

## Finalization

After all batches verify, the tool writes the marker with state `complete` using a temporary file and a rename, then emits the generated config and the exact launcher instructions. The deploy report prints:

- The selected route and identity.
- The scoped target folder and the tool-owned config directory.
- The payload digest.
- The verification level achieved.
- The exact game folder and command line for the launcher.
- `runtime_verified: false` as a separate field.

The launcher setup is in [launcher](launcher.md).

## Recovery

| Situation | What to do |
|---|---|
| USB cable unplugged or adb reports `offline` mid-batch | Reconnect, confirm the phone authorizes the host, select the device again, and rerun the same deploy. The interrupted batch is un-verified and is deleted and re-pushed. |
| Wireless route drops | The tool stops. Re-run `adb connect` for the current address, select the phone again, and rerun. The same identity resumes. |
| Wireless reconnect gives a new `ip:port` | Use the new address. The journal is keyed by identity, not by the old serial, so the same phone resumes. |
| A different phone appears at a reused `ip:port` | The identity digest does not match. The tool refuses the journal and the selection. Do not force it. |
| Same-size file after an interruption | It is re-pushed unless it has a `verified` journal entry. |
| Free space shrank since the last run | Preflight or the periodic check blocks before the next batch. Free space or choose a new target. |
| Deploy cancelled with Ctrl+C | Rerun the same command. The current batch is redone; verified batches are kept. |
| Pre-existing non-empty target without a marker | Refused. Choose a new target or move the unrelated data yourself. |
| Pre-existing non-empty config directory without `.tom-config.json` | Refused before any write. Choose a new target (and therefore a new sibling config directory) or move the unrelated data yourself. |
| Config directory contains changed or runtime-written files | Refused unless you pass `--replace-recognized` and confirm. The existing files are pulled to that replacement event's `<bundle>/backup/<event>/` directory first; earlier backups are kept. |
| Recognized installation with a different payload | Refused unless you pass `--replace-recognized` and confirm. |
| New build with a new payload digest | The old journal and marker do not match. Deploy the new build to a new scoped target, or use the explicit recognized-replacement path for both the target and config directory. |
| Rerun refuses `config_not_owned` and the config directory contains only `.tom-config.json.tom-part` | Rerun the same command. If the temp marker is valid and the bundle journal claim matches, the run claims it and continues. An empty or malformed temp marker fails closed (`config_marker_invalid`); recover deliberately as described under interrupted marker writes. |
| Rerun refuses `target_not_owned` and the target contains only `.tom-install.json.tom-part` | Rerun the same command. A matching valid temp marker and journal claim are claimed automatically; a malformed, empty, foreign or extra-entry directory is refused (`target_marker_invalid` or `target_not_owned`). |
| A confirmed replacement was interrupted | Rerun the same command, with or without `--replace-recognized`. The `replacing` marker and the journal's recorded acknowledgement for that exact marker generation let the run finish without a new prompt. If the journal no longer matches, or the installation was rewritten, reverted or replaced since the acknowledgement, it fails closed; use `--replace-recognized` with fresh confirmation or choose a new scoped target. |
| An interrupted replacement refuses `replacement_incomplete` | The journal cannot prove the earlier acknowledgement for this marker generation. Do not force ownership. Pass `--replace-recognized` and confirm to finish it explicitly, or choose a new scoped target. |
| Phone identity cannot be read | Refused with `identity_serialno_unreadable`. Do not proceed on a guessed identity. |

## Safety boundaries

- ADB is a transport, not permission to bypass Android storage controls.
- The tool never deletes saves, unrelated folders, or data outside the selected scoped target. A confirmed replacement is the only path that removes a previous target's contents, and it requires explicit consent.
- The tool never persists a pairing secret and never logs one.
- The tool never auto-enables debugging, guesses a device, or switches routes silently.
- Replacement of a recognized installation always needs explicit consent.
- Do not run deployment tests against a real payload or unrelated device data. Use fixtures and dispose of them.

## After deployment

Set up the launcher with the exact game folder and command line in [launcher](launcher.md). Then read [limitations](limitations.md). A completed transfer, even a full SHA-256 readback, is not evidence that the game runs correctly.
