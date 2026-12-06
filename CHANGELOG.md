# Changelog

Source-only history for Total Overhaul Mobile. No tag, package upload, or public release accompanies these entries.

## 0.2.0-beta (planned, not implemented)

### Documentation (draft)

- Added [docs/user/gui.md](docs/user/gui.md), covering the planned Windows wizard steps, prerequisites, build-only and manual transfer, equal USB and wireless deployment, progress, cancel and resume, blockers, recovery, and static limitations.
- Added a README beta section and this changelog entry. This is the beta GUI documentation draft; the final screen wording pass follows GUI integration and screenshot acceptance.

Nothing in this entry claims a completed GUI, backend hooks, portable package, or release. The beta specification is [docs/release-beta.md](docs/release-beta.md); its integration gate has not run, and owner decision D5 (license) remains open.

## 0.1.0-alpha (package 0.1.0a1) - 2026-12-05

Source baseline: `3338808dae97beb6013d84379da5e11d81d4f0f9`.

### Added

- One `tom` entry point with `build`, `stage`, `verify`, `deploy`, and `clean`.
- Reproducible pipeline from the effective OpenMW configuration through inventory, mobile config, texture plan, pinned atlas, texture staging, assembly, and bundle.
- Conservative 1024 long-side texture tier that drops whole mip levels without pixel resampling; semantic maps, UI, fonts, lookups, unknown formats, and archives are protected.
- Oversized-atlas path with a pinned texconv identity, independent BC1 decoded-pixel validation, and an assembly gate on that evidence.
- Manifest-backed USB and wireless deployment through one implementation, with bounded batches, a persistent journal, resume, and `sizes` or opt-in `full` verification.
- Tool-owned config directory `<target_root>-config` with `.tom-config.json` ownership, coupled to the scoped `.tom-install.json` target marker.
- Opt-in, test-only `--wsa-test-identity` for a verified Windows Subsystem for Android guest at `127.0.0.1:58526`; the normal identity gate still refuses an unreadable `ro.serialno`.

### Fixed

- Deploy no longer writes generated config into the launcher's user config directory; overlapping and unowned config directories fail closed.
- Repeated apply preserves identical config bytes; changed or runtime-written config is backed up before an explicitly confirmed replacement.
- Reference layout and documented paths use the scoped `/storage/emulated/0/TOM/OpenMW` target and its sibling config directory.
- Atlas override evidence and the assembly gate reject missing or inconsistent provenance.
- Transport failures report JSON errors without a traceback, cancelled deploys exit nonzero, and a configured transport is enforced against the selected route.
- Marker readback uses `adb exec-out` so Windows adb does not rewrite LF to CRLF and break exact marker comparison.
- An interrupted first install or config marker write now resumes from a validated `<marker>.tom-part` plus the durable local journal claim. Malformed, foreign, unjournalled or extra-entry temp markers fail closed instead of being adopted by filename.
- A confirmed replacement persists its intent in the journal and keeps the ownership marker in a `replacing` state until the new payload is complete, so a drop during deletion or finalization can be resumed by rerunning the same command. The marker, payload, target and device identity are revalidated before deletion.
- Config backups from different replacement events no longer overwrite each other; each event has its own `<bundle>/backup/<event>/` directory.

### Verified

- The real ADB backend completed a WSA loopback session (test-only `--wsa-test-identity`) with a synthetic 5-file, 41,251-byte fixture: fresh apply, resume after a CRLF marker-readback failure, verify-only, disconnect/reconnect, no-write re-apply, and full SHA-256 readback.
- The reference full-overhaul runtime remains the user-reported Galaxy S24 Ultra run: Andiweli OpenMW 0.51.0-20, GL4ES, about two-minute startup, smooth gameplay afterward.

### Known limitations

- The reference 54.110 GiB payload transfer was only partially hash-verified; the full readback was cancelled.
- The WSA session did not launch OpenMW, so its runtime remains unverified.
- Interrupted marker writes and an interrupted confirmed replacement resume only while the bundle journal matches the payload, target and device identity. If that journal is missing or stale, those windows fail closed and require a new scoped target. See [deploy](docs/user/deploy.md#interrupted-marker-writes-and-replacement-recovery).
- Other devices, engine builds, USB performance, water/view tuning, broad quest/Lua/audio coverage, and visual quality remain unverified.

Full scope and evidence: [reference results and limitations](docs/user/limitations.md).
