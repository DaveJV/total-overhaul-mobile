# Developer and command-line documentation

Total Overhaul Mobile ships a portable Windows GUI and CLI in v0.2.0-beta. The GUI and CLI share the same conversion and deployment backend. Users who just want to play should start with the [setup guide](user/gui.md).

## Architecture and specifications

- [Design](design.md)
- [Shared manifest and pipeline contract](contract.md)
- [Alpha release specification](release-alpha.md)
- [Beta design specification](release-beta.md)
- [Workstreams and integration policy](workstreams.md)
- [Windows packaging and build instructions](../tools/windows/README.md)
- [Frozen executable smoke checks](../tests/frozen/README.md)

The release specifications describe the original design and acceptance criteria, rather than being current end-user setup instructions.

## Source installation and CLI

The portable release includes `tom.exe`. To work from source instead, use Python 3.13 in a fresh virtual environment:

```powershell
python -m venv .venv
.venv\Scripts\pip install .
.venv\Scripts\tom --version
.venv\Scripts\tom --help
```

The GUI uses the Sun Valley ttk theme; the dependency is declared in the project metadata. Use `python -m total_overhaul_mobile.gui` from the installed environment to launch it.

The build-only workflow requires no phone, serial or ADB. Use the example configuration in [config.example.toml](../config.example.toml), supply the appropriate input and output paths, and keep generated artifacts outside the repository.

```text
tom audit --help
tom build --config <total-overhaul-mobile.toml>
tom stage <name> --config <total-overhaul-mobile.toml>
tom clean --stale --config <total-overhaul-mobile.toml>
tom verify --bundle <bundle-dir>
```

See [build-only workflow](user/build.md) for options, stage names, configuration precedence and resume behavior. The GUI also writes a reproducible workspace configuration.

## Deployment

```text
tom deploy --bundle <bundle-dir>
tom deploy --bundle <bundle-dir> --serial <adb-serial-or-host:port> --dry-run
tom deploy --bundle <bundle-dir> --serial <adb-serial-or-host:port> --apply
```

The first command checks the local payload without contacting a device. Dry run checks the selected device without writing. Apply transfers the payload. Add `--verification full` for opt-in SHA-256 readback.

See [deployment](user/deploy.md) for selection, transport, ownership, transfer verification and recovery. See [launcher setup](user/launcher.md) for Android configuration precedence.

## Validation and distribution

The released beta completed 676 regression tests: 675 passed, one skipped, zero failures. The portable GUI self-test and CLI version check passed in an environment with system Python removed from PATH, and the source and frozen code digests matched. Source-tree synthetic ADB regression tests passed; frozen executable transfer execution was not separately verified.

The [reference results and limitations](user/limitations.md) distinguish actual observations, static checks and synthetic evidence. The [beta release notes](https://github.com/DaveJV/total-overhaul-mobile/releases/tag/v0.2.0-beta) describe the published build.

Source game and mod installations and existing saves are read-only. Keep generated inventories, caches, logs, local paths, credentials and private data outside the repository. Do not redistribute game, mod, engine or external tool assets. Preserve upstream licensing and third-party notices.

[Changelog](../CHANGELOG.md) · [Alpha release notes](release-notes-v0.1.0-alpha.md)
