# Total Overhaul Mobile user documentation

This documentation describes the v0.1.0-alpha workflow for converting an existing Modding-OpenMW Total Overhaul installation into a native OpenMW 0.51 Android profile.

## Read in this order

1. [Prerequisites and supported versions](prerequisites.md): what you must supply, the pinned target build, tool pins, and space requirements.
2. [Build-only workflow](build.md): configure and run the conversion without any device.
3. [Manual transfer](manual-transfer.md): move the built payload and config to the phone yourself.
4. [USB and wireless deployment](deploy.md): authorize a device, select a route, deploy, resume, and verify.
5. [Launcher setup](launcher.md): the exact game folder and command line, and what the launcher owns.
6. [Reference results and limitations](limitations.md): what was actually observed and what remains unverified.

## Support matrix

| Capability | v0.1.0-alpha status |
|---|---|
| Build without ADB, serial, or a connected device | Required and testable with synthetic fixtures |
| USB ADB deployment | Same implementation as wireless; no device has been exercised through the new backend during development |
| Wireless ADB deployment, including reconnect with a new `ip:port` | Same implementation as USB; resume is keyed by device identity; synthetic tests only unless a device smoke is recorded |
| Manual transfer without ADB | Supported through the build-only bundle and documented instructions |
| Full SHA-256 transfer verification | Opt-in; default is exact path coverage plus sizes; critical generated files are always hashed |
| Runtime success | Never claimed by a build or transfer result; the only reference run is the user-reported S24 Ultra result in [limitations](limitations.md) |
| Other phones, other engine builds, water and view-distance tuning, broad quest/Lua/audio coverage | Unverified |

## Interface status

The reviewed alpha interface exposes one `tom` entry point with `build`, `stage`, `deploy`, `verify`, and `clean` commands. The shared contracts are fixed by the alpha review and are implemented during integration. This documentation describes that target interface and labels command examples provisional where the exact option placement or selector flag is not yet fixed by the integration commit.

Do not infer additional flags from these pages. Only the flags named in the alpha review and integration help text are supported.

## Safety rules

- Use legitimate, user-obtained game and overhaul sources.
- Keep the PC installation and existing saves read-only.
- Build and test with fixture or disposable data. Do not point worker tests at a real phone or a real payload.
- Never commit assets, local paths, credentials, personal data, generated manifests, or large binaries.
- Do not publish, tag, or push a release without the integrator's approval.
