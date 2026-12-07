# Prerequisites and supported versions

This page lists what you must supply for the portable Windows beta and its reference Android target. Nothing here is downloaded by the tool. Start with the [Windows setup guide](gui.md).

## You supply the game and the overhaul

The converter consumes an installation you already own and have installed yourself:

- A legitimate Morrowind installation.
- A Modding-OpenMW Total Overhaul profile installed by following the official overhaul instructions.
- The effective OpenMW configuration that describes that profile, the mod root containing the installed layers, and optionally the PC `settings.cfg`.
- Your own output directory outside this Git repository.

The tool never bundles, downloads, or rehosts game assets or mod assets. It keeps the source installation and existing saves read-only. Use the overhaul's own supported installation and patching steps; this project does not replace them.

The measured reference source profile is a PC OpenMW 0.52 RC2 profile, with 116.82 GiB of active source files, a 121.74 GiB source mod tree, 1,241 data paths, 679 content entries, and 23 groundcover entries. After case-insensitive relative-path collision resolution the source is estimated at 98.74 GiB. These are reference measurements, not requirements for every profile.

## Host requirements

- Windows 10 or 11, 64-bit.
- No separate Python installation is needed for the portable Windows release. A source checkout requires Python 3.13.x (`>=3.13,<3.14`).
- Enough local disk for the source tree plus staging. The reference source mod tree is 121.74 GiB and the reference final payload is 54.110 GiB. The build performs its own local free-space check against the configured budget and reserve before writing.
- An output and staging location outside the repository. Generated inventories, stage directories, logs, and manifests must not be committed.

The portable application bundles its runtime and GUI theme. External tools are user-supplied and are never installed by the converter.

## Target engine

The reference Android target is pinned to one build:

| Property | Value |
|---|---|
| Android build | Andiweli OpenMW Android 0.51.0-20 |
| Engine version | OpenMW 0.51.0 |
| ABI | arm64-v8a |
| Graphics stack | OpenGL ES 2.0 through GL4ES, OSG GL1 profile |
| Minimum Android SDK | 21 |
| Target Android SDK | 29 |
| Reference device | Samsung Galaxy S24 Ultra, Adreno 750 |
| APK size and SHA-256 | 44,374,253 bytes, `d8714a4bd4a31a6301250ace20fe76fd5e06750dc34dd00eccf924fb81ba7c5f` |

The desktop reference profile is OpenMW 0.52.0 RC2. The Android target is 0.51.0, not 0.52. Lua API revisions differ (129 on the Android build, 166 on the PC reference), so Lua behavior and save compatibility are not assumed.

Wireless debugging is an Android 11 or newer feature. USB debugging is available on older Android releases but the pinned target build remains the only tested app.

## Device capabilities recorded for the target

These values come from the pinned compatibility profile. They describe the build, not a measurement of your particular phone.

| Area | Recorded capability |
|---|---|
| Compressed textures | DXT1, DXT3, DXT5 plus raw 16/24/32-bit formats |
| Texture decode | GL4ES expands S3TC formats to RGBA8 in software |
| Maximum texture size | 16384 px assumed; not probed on the reference device |
| Audio | mp3, wav, pcm, opus, vorbis |
| Video | bink, vp8, vp9 |
| Not supported by the build profile | BC5, BC7, mp4, m4a, aac, flac, avi, mov, wmv |

The compatibility audit also measured a 507.1 GiB decoded RGBA8 footprint across all DDS files in the source profile. That is a screening total for the whole source set, not a claim that all textures are resident in memory at once. The 4 GiB decoded-texture screening threshold used by the profile is a conservative screening value for a 12 GB shared-memory phone, not a measured device limit.

## External tools

### texconv for the oversized atlas

The one oversized normal atlas must be encoded with a pinned texconv build. You supply the executable; the tool does not download it.

- Identity: `DirectXTex may2026`
- Required SHA-256: `dcfdec10244e02cf5037fba089c55fb7e1326b1c8181742d77d15fa5cb5eef06`
- Any other hash is refused before execution.
- The encoder identity and hash are part of the texture stage key, so changing the encoder invalidates the atlas stage and its downstream outputs.

Verify the file yourself before pointing the build at it:

```text
Get-FileHash -Algorithm SHA256 <path-to-texconv.exe>
```

The output must equal the required SHA-256 exactly. Do not rename, patch, or substitute a different texconv build.

If you do not have the pinned encoder, the build fails closed with `atlas_encoder_missing` and tells you how to supply and verify it. The only alternative is the explicit opt-in `--atlas-policy keep-original`, which keeps the atlas byte-identical, records that it exceeds the assumed 16384 px limit, and is explicitly not reference-equivalent. See [build](build.md) and [limitations](limitations.md).

### Android platform-tools for deployment

Deployment needs a user-supplied `adb`. The tool records the adb path, `adb version` output, and file SHA-256 in deploy logs. It is not part of any build key.

- Minimum version: 30.0.0, the first version with `adb pair`.
- Reference host version: 37.0.3.
- Check with `adb version` before deploying.

You can build and use manual transfer without adb. See [manual transfer](manual-transfer.md).

## Phone storage

The reference payload is 54.110 GiB. The hard deployment limit is freshly measured free space minus the configured reserve. The deploy reserve defaults to 1 GiB; the build reserve is separate and defaults to 10 GiB.

- Measure free space immediately before deployment. Do not reuse an old measurement.
- The phone used for the reference result had approximately 77 GiB free at measurement time.
- Device free space is checked at deploy preflight, again before the first batch, periodically during transfer, and on every resume.
- A payload that exceeds the hard cap blocks deployment; the tool does not silently delete other data to make room.

## Saves and existing data

PC saves are 0.52 format and the Android target is 0.51. Existing 0.52 PC saves are not readable by the target and are never copied by this tool. No save, screenshot, session, or navmesh data is part of the payload.

Deployment writes to a new scoped installation directory and never deletes saves or unrelated files. Replacing a recognized installation requires explicit consent. See [deploy](deploy.md).
