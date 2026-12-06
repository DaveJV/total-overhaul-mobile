# Total Overhaul Mobile

Convert your own installed Morrowind and Modding-OpenMW Total Overhaul profile into a native OpenMW 0.51 Android profile. Conversion is local and reproducible. Game and mod assets are never bundled, downloaded, or redistributed by this project.

This documentation targets the v0.1.0-alpha release specification in [docs/release-alpha.md](docs/release-alpha.md). Read [docs/design.md](docs/design.md) for the design and [docs/contract.md](docs/contract.md) for the current manifest contract.

## Status

This branch is the integrated v0.1.0-alpha interface. The single `tom` entry point, the shared stage and transport contracts, and the commands described here are implemented on this branch. This repository does not claim that a public release or tag exists.

The full-overhaul runtime result is the user-reported Galaxy S24 Ultra run described in [limitations](docs/user/limitations.md). The real ADB backend has also completed a loopback session, using the test-only `--wsa-test-identity` path, against a Windows Subsystem for Android guest with a synthetic fixture: a fresh transfer of 5 files and 41,251 bytes, a resumed apply after a CRLF marker-readback failure, verify-only, a disconnect/reconnect with the identity and journal preserved, a no-write re-apply, and a full SHA-256 readback. That session did not launch the game, so runtime remains unverified. The synthetic acceptance suite covers USB/wireless parity and failure paths that were not reproduced on the loopback guest.

## v0.2.0-beta (planned, not implemented)

[docs/release-beta.md](docs/release-beta.md) specifies a portable Windows x64 setup wizard and frozen CLI for package `0.2.0b1`. It is a plan. The repository does not yet record an accepted GUI build, portable bundle, or packaged smoke result, and the beta integration gate has not run. The supported workflow remains the v0.1.0-alpha CLI documented below.

When implemented, the beta is planned to let a user without a Python installation run `TotalOverhaulMobile.exe` and `tom.exe` from one extracted folder, write the same TOML the CLI reads, and choose build-only, manual transfer, USB ADB, or wireless ADB. The draft user guide is [docs/user/gui.md](docs/user/gui.md); it describes specified behavior only and does not claim a completed implementation.

## What the tool does

- Reads your existing effective OpenMW configuration, ordered data directories, content list, groundcover list, and fallback archives.
- Inventories the profile and produces a frozen input manifest plus a size report.
- Applies the conservative default texture policy: 1024 long-side tier by dropping whole top mip levels, with no pixel resampling. Semantic maps are kept out of the primary projection, and UI, font, lookup, special, and unknown formats are protected. Archives stay whole.
- Reproduces the one oversized normal atlas with a user-supplied, pinned texconv build and independent validation, or stops with a clear error.
- Generates an Android config bundle that preserves ordered content, groundcover, launcher layers, and the engine `resources/vfs-mw` layer.
- Assembles a device-independent payload, final manifest, user config, and manual-transfer instructions without ADB.
- Optionally deploys that payload over USB ADB or wireless ADB through one implementation, with deterministic selection, resumable batches, and explicit verification levels.

## What it does not do

- It does not supply Morrowind, the Total Overhaul, OpenMW, texconv, or Android platform-tools.
- It does not modify your PC installation or your existing saves.
- It does not copy PC saves, PC engine resources, navmesh cache, or the PC shader chain.
- It does not repack BSA archives, transform media, migrate saves, automate pairing, enable Android debugging, or support other devices as tested targets.
- It does not claim runtime success from a successful transfer.

## Requirements at a glance

- Windows 10 or 11 host, 64-bit.
- Python 3.13.x. The project metadata requires `>=3.13,<3.14`.
- Your own legitimate Morrowind installation and a Total Overhaul profile installed by following the official overhaul instructions.
- Free host space for the source tree plus staging. The measured reference source mod tree is 121.74 GiB, and the reference final payload is 54.110 GiB.
- For deployment: user-supplied Android platform-tools with a version that supports `adb pair` (30.0.0 or newer). The reference host uses 37.0.3.
- For the atlas: a user-supplied texconv `DirectXTex may2026` whose SHA-256 matches the pinned value. The tool never downloads it.
- A device with the pinned Android build. The reference target is Andiweli OpenMW Android 0.51.0-20 on arm64-v8a with GL4ES.
- Phone free space of at least the payload plus the configured deploy reserve (default 1 GiB), measured immediately before deployment.

Full details: [prerequisites](docs/user/prerequisites.md).

## Documentation

- [User documentation index](docs/user/index.md)
- [Prerequisites and supported versions](docs/user/prerequisites.md)
- [Build-only workflow](docs/user/build.md)
- [Manual transfer](docs/user/manual-transfer.md)
- [USB and wireless deployment](docs/user/deploy.md)
- [Launcher setup, game folder, and arguments](docs/user/launcher.md)
- [Reference results, limitations, and evidence](docs/user/limitations.md)
- [Windows GUI wizard, planned v0.2.0-beta (draft)](docs/user/gui.md)
- [v0.2.0-beta release plan](docs/release-beta.md)
- [Changelog](CHANGELOG.md) and [v0.1.0-alpha release notes](docs/release-notes-v0.1.0-alpha.md)

## Build-only quick start

Build-only needs no phone, no serial, and no ADB. Install the project into a fresh virtual environment and run:

```text
python -m venv .venv
.venv\Scripts\pip install .
.venv\Scripts\tom --version
.venv\Scripts\tom build --config <total-overhaul-mobile.toml>
```

`tom build` writes the payload, `final-manifest.jsonl`, the generated config bundle, `resolved-config.json`, stage records, and manual-transfer instructions to the configured staging directory outside the repository. `tom stage <name>` runs one stage for diagnostics or resume; the names are `inventory`, `mobile-config`, `texture-plan`, `atlas`, `textures`, `assemble`, and `bundle`. `tom clean --stale` lists and then removes non-current stage directories under the configured output root with `--yes`.

The installed package is namespaced under `total_overhaul_mobile`; it does not install or shadow the PyPI `packaging`, `inventory`, `textures`, `mobile_config` or `compatibility` packages. See [build](docs/user/build.md).

## Deploy quick start

USB and wireless are equally supported by the same code path. Selection and route are explicit; the tool never guesses a device, never switches routes silently, and never handles your pairing code.

```text
tom deploy --bundle <bundle-dir>
tom deploy --bundle <bundle-dir> --serial <adb-serial-or-host:port> --dry-run
tom deploy --bundle <bundle-dir> --serial <adb-serial-or-host:port> --apply
```

The first command is a local payload check and does not contact a device. `--dry-run` contacts the selected device for preflight only and writes nothing. `--apply` transfers. Add `--verification full` for the opt-in device SHA-256 readback. The deploy report prints the selected route, the scoped install directory, the verification level achieved, and a separate `runtime_verified` field. Setup and recovery: [deploy](docs/user/deploy.md).

## Source and asset policy

The tool accepts explicit source, game, and output paths and discovers candidates only with confirmation. Source installations and saves are read-only. Generated inventories, caches, logs, hashes, and local paths stay outside Git. Do not commit assets, local paths, credentials, personal data, generated manifests, or large binaries.

The v0.1.0-alpha reference result is not a universal guarantee. Read [limitations](docs/user/limitations.md) before relying on any claim about a device, a different engine build, or a different overhaul.

## License

Copyright (c) 2026 DaveJV. The project code is licensed under the GNU General Public License, version 3 only (GPL-3.0-only). See [LICENSE](LICENSE). Game, mod, engine and third-party tool assets are not included or relicensed. Third-party runtime components retain their own licenses.
