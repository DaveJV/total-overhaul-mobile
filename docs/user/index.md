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
| USB ADB deployment | Same implementation as wireless; the real end-to-end session used the loopback wireless route, so USB transport itself is not exercised at runtime |
| Wireless ADB deployment, including reconnect | Same implementation as USB; verified on the WSA loopback endpoint with disconnect/reconnect, identity and journal preserved; a reconnect on a new `ip:port` is covered synthetically |
| Manual transfer without ADB | Supported through the build-only bundle and documented instructions |
| Full SHA-256 transfer verification | Opt-in; default is exact path coverage plus sizes; critical generated files are always hashed. Completed for the 5-file WSA fixture; the reference payload was only partially read back |
| Runtime success | Never claimed by a build or transfer result; the only runtime result is the user-reported S24 Ultra run in [limitations](limitations.md) |
| Other phones, other engine builds, water and view-distance tuning, broad quest/Lua/audio coverage | Unverified |

## Interface

The alpha interface exposes one installed `tom` entry point with `build`, `stage`, `deploy`, `verify`, and `clean` commands. The shared contracts are fixed by the alpha review and are implemented on this branch.

Do not infer additional flags from these pages. Use `tom <command> --help` for the exact option list.

## Safety rules

- Use legitimate, user-obtained game and overhaul sources.
- Keep the PC installation and existing saves read-only.
- Build and test with fixture or disposable data. Do not point worker tests at a real payload or unrelated device data.
- Never commit assets, local paths, credentials, personal data, generated manifests, or large binaries.
- Do not publish, tag, or push a release without the integrator's approval.
