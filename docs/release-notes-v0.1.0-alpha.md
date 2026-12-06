# v0.1.0-alpha release notes (source-only)

Package version: `0.1.0a1`. Source baseline: `3338808dae97beb6013d84379da5e11d81d4f0f9`.

These notes describe the source tree only. There is no public release, tag, package upload, or announced support window. No game, mod, engine, or platform-tools asset is distributed.

## What this alpha does

`tom` converts an installed Morrowind and Modding-OpenMW Total Overhaul profile into a native OpenMW 0.51 Android profile. It inventories the effective profile, applies the conservative 1024 texture tier, validates the single oversized atlas with a pinned encoder, assembles a manifest-backed payload, and writes a generated config bundle for the scoped target.

Build-only needs no device. USB and wireless deployment share one backend with explicit device selection, ownership markers, bounded batches, a journal, and resume. Manual transfer uses the same bundle.

## Evidence in this source

- **Real ADB transport, WSA loopback.** Using the test-only `--wsa-test-identity` path, a Windows Subsystem for Android guest (Android 13, x86_64) at `127.0.0.1:58526` completed a synthetic 5-file, 41,251-byte deployment. The session covered dry run, fresh apply, a resumed apply after an `adb shell` CRLF marker-readback failure, verify-only, `adb disconnect`/`adb connect` with the scoped identity digest and journal preserved, a no-write re-apply, and a full SHA-256 readback (`verification_achieved=full`). The guest was restored without a reset or app-data removal.
- **Reference full-overhaul runtime, user report.** Galaxy S24 Ultra with Andiweli OpenMW 0.51.0-20 and GL4ES: a 54.110 GiB, 192,806-file payload ran the full overhaul, with about two-minute startup and smooth gameplay afterward.
- **Synthetic acceptance.** The focused suites cover source immutability, stage invalidation and resume, assembly exactness, config ownership and precedence, atlas validation and evidence rejection, USB/wireless parity, device-selection failures, reconnect, stale journals, same-size partial files, capacity, and Unicode argv limits.

## What is not claimed

- The reference payload transfer was only partially hash-verified. Its full SHA-256 readback was cancelled and is not described as complete.
- The WSA session did not launch OpenMW; runtime there is unverified. Transfer completion and full readback are not runtime evidence.
- Other phones, other engine builds, USB performance, water and view-distance tuning, broad quest/Lua/audio coverage, and visual quality remain unverified.
- The reference result is one profile on one device, not a universal guarantee.

## Recovery notes

Interrupted ownership-marker writes and a confirmed replacement now resume from the bundle journal when the temp marker or `replacing` marker matches the recorded payload, target and device identity. A plain rerun finishes an interrupted replacement that was already confirmed. Malformed, foreign, unjournalled or extra-entry temp markers still fail closed, as does a replacement whose journal no longer matches; then choose a new scoped target. Earlier config backups are kept. Details and safe target choice are in [deploy recovery](user/deploy.md#interrupted-marker-writes-and-replacement-recovery).

## Read next

- [User documentation](user/index.md)
- [Prerequisites](user/prerequisites.md)
- [Build-only workflow](user/build.md)
- [Deployment](user/deploy.md)
- [Reference results and limitations](user/limitations.md)
