# Reference results, limitations, and evidence

This page separates what was actually observed from what is supported only by code or synthetic tests, and from what is untested. Do not merge these categories in release notes, README claims, or support answers.

## Reference result versus untested support

| Item | Status | Evidence |
|---|---|---|
| Full overhaul on Galaxy S24 Ultra, Andiweli OpenMW 0.51.0-20, GL4ES | Reference result, user report | Startup about 2 minutes, smooth afterward |
| Payload 54.110 GiB, 192,806 files, 1,241 layer directories, 679 content entries | Reference result | Assembly results kept outside the repository |
| Transfer integrity of the reference payload | Partial only | Full SHA-256 readback was cancelled; do not describe the reference transfer as hash-verified |
| Atlas override `tx_imperial_atlas1_n.dds`, 2012x16384 BC1 | Reproducible recipe in the repo; the applied path is exercised end to end through local assembly and the bundle with a synthetic fixture and stub encoder, not against real game data | Pinned encoder, independent BC1 decoded-pixel validation and an assembly gate on that evidence are implemented; reference output SHA-256 `33e7d424d1ac19675cebe3ef84494a79110bdb60f551d78b0b24d6275d27a1d5`, encoder SHA-256 `dcfdec10...eef06` |
| Device maximum texture size 16384 | Assumed, not probed | The planner records it as assumed; the device probe does not record `GL_MAX_TEXTURE_SIZE` |
| Real ADB transfer code against a device | Not exercised on a device | The real backend exists and the USB/wireless parity suite passes against the fake ADB fixture; no device transfer through it is recorded |
| USB transport performance | Untested at runtime | The reference transfer route is not recorded in repository evidence |
| Wireless resume across a reconnect with a new `ip:port` | Untested on a device; covered synthetically | Journals are keyed by device identity, and the fake ADB suite covers reconnect with a new address |
| Other devices, other engine builds, water and view tuning, broad quest/Lua/audio coverage | Untested | No evidence |
| A single build entry point | Implemented and installed | `tom build`, `tom stage`, `tom deploy`, `tom verify`, `tom clean`; the package is namespaced and does not shadow PyPI `packaging` |

The reference payload is 54.110 GiB. The design planning range was 40 to 50 GiB if measured fidelity and savings justified it. The reference result is above that range; the hard limit remains measured free space minus the reserve, and the build must not claim to have met the 40 to 50 GiB planning target when it has not.

## What "reference result" means

It means one user-reported run on one device with one profile. It does not establish:

- Support for another phone, GPU, Android version, or storage layout.
- Support for another OpenMW Android build.
- Correct behavior for another overhaul, another plugin list, or another set of mod options.
- Water quality, view distance, shadows, post-processing, thermal, or sustained frame-time behavior.
- Broad quest, Lua, audio, or save/reload coverage.
- That every asset transformed by the alpha is visually equivalent.
- That a new automated transfer is safe on a real phone.

## Transfer and verification limits

- The default verification level is `sizes`: exit status, exact path coverage, and sizes. It cannot detect same-size corruption. Only the opt-in `full` level hashes every file on the device.
- The reference transfer was not fully hash-verified. Full SHA-256 readback was cancelled after partial verification. Say "partial verification", not "hash-verified".
- Critical generated files and the installation marker are always pulled back to the host and hashed, even at the default level.
- A successful transfer, including a successful full hash, does not prove the game starts, loads every plugin, renders correctly, or remains stable.
- Report transfer completion, verification level, and runtime status as three separate fields.
- Manual transfer has no automated journal and no on-device readback. You must perform your own coverage and size check, and optionally your own SHA-256 check.

## Atlas limits and evidence gap

The source atlas is 2048x16691, not 2048x16384. An earlier validation document listed 2048x16384, so its comparison was against a resized or truncated decode. The integrated validator decodes the full source and output independently of the encoder.

The reference output was originally prepared outside the repository with texconv `may2026`. The integrated pipeline now contains a pinned-encoder runner, refuses any other encoder SHA-256, and validates the result with an independent pure-Python BC1 decoder. It has been exercised with synthetic fixtures only; it has not been run against the real game assets or the reference device. The applied path now runs through texture staging and local assembly to the bundle stage in the test suite.

There is no human visual review in the automated pipeline, and none is claimed. The override records `visual_review.performed: false` and the build records the same as a limitation. The decoded BC1 comparison is the only visual evidence, and it is not proof of visual quality.

Reference values:

- Source: 2048x16691.
- Output: 2012x16384 BC1.
- Validation: mean angular error 3.4 degrees, p95 9.5 degrees, p99 15.0 degrees.
- Proposed acceptance: p95 at most 12 degrees, and a normal-length fraction in [0.8, 1.2] that is not lower than the source by more than 0.01.
- Reproducibility: if the full output SHA-256 equals `33e7d424d1ac19675cebe3ef84494a79110bdb60f551d78b0b24d6275d27a1d5`, record `reference_identical: true`; otherwise record false, report it, and rely on validation. A different BC1 hash alone is not a failure because encoder internals can vary. The comparison uses the complete digest, not a prefix.

If the pinned encoder is unavailable:

- Default: fail closed with `atlas_encoder_missing`.
- Explicit opt-in: `--atlas-policy keep-original` keeps the atlas byte-identical, records that it exceeds the assumed 16384 px limit, and is not reference-equivalent.

The independent validator implements BC1 normal-map angular comparison only. A candidate that is not BC1 or not a normal map is refused with `atlas_unsupported_format` or `atlas_unsupported_semantics` rather than being judged by normal-map metrics. The reference profile has one candidate, a BC1 normal map.

The assembly gate accepts an override only when it declares the pinned-resample method, a complete encoder identity and an independent decoded-pixel comparison whose metrics still meet the acceptance thresholds. A standalone `textures` or `packaging` CLI can still be given an externally produced override document; that path checks the evidence structurally but does not re-derive the encoder pin, so pinned provenance is enforced by `tom build`.

## Graphics and engine limits

- The target runs OpenGL ES 2.0 through GL4ES with the OSG GL1 profile. It is not a desktop OpenGL 4.x target.
- S3TC formats DXT1, DXT3, and DXT5 are expanded to RGBA8 in software by GL4ES. The source profile's decoded RGBA8 footprint is large: 507.1 GiB across all DDS files. That is a whole-source screening total, not simultaneous memory residency.
- The 4 GiB decoded-texture screening threshold in the pinned profile is a policy value for a 12 GB shared-memory phone, not a measured device ceiling.
- The maximum texture size of 16384 is assumed, not probed.
- BC5 and BC7 are not in the target build profile. Do not assume PC-only compressed formats work.
- The target build profile lists mp3, wav, pcm, opus, vorbis audio and bink, vp8, vp9 video. mp4, m4a, aac, flac, avi, mov, and wmv are not in that profile. Media transformation is out of scope for the alpha.
- The Android target is OpenMW 0.51.0. The PC reference is 0.52.0 RC2. Lua API 129 versus 166 and the 0.52 save format mean Lua and save parity are not assumed.
- PC engine resources, the PC shader chain, and navmesh cache are not transferred. The Android app supplies its own engine resources.
- The launcher owns shadows, resolution, groundcover render keys, post-processing, font size, controller keys, sound listener/doppler, and `LIBGL_SHRINK`. Presets are policy choices, not measured device profiles.
- Water quality, view distance, sustained frame time, thermals, and visual parity are unverified.
- The reference startup of about two minutes and smooth gameplay afterward are one report on one device, not a guarantee.
- PC 0.52 saves cannot be read by the 0.51 target. No save migration is provided.

## Texture policy limits

- The only approved tier is 1024 long side.
- The transform drops whole top mip levels and copies the remaining encoded bytes unchanged. It does not resample pixels, renormalize normals, or repack alpha.
- Non-power-of-two dimensions can undershoot the tier because only whole mip levels are dropped.
- Normal, specular, height, alpha, and material maps are conditional. They stay out of the primary conservative projection and may only change when the retained encoded payload matches the source byte for byte and the header, semantic class, and alpha capability validate.
- UI, font, lookup, support, environment, special-format, archive-member, non-DDS, malformed, and unknown assets are protected outright.
- Archives remain whole. Archive texture members are not optimized by the alpha.
- A no-mip texture above the tier is kept whole and reported as a blocker; it is not silently resized.
- The texture savings are projections from the manifest and DDS geometry. Only the bounded staged samples were materialized and re-read during planning.

## What the synthetic tests prove

The alpha acceptance suite is specified to cover source immutability, stage-key invalidation and resume, frozen-manifest changes, assembly exactness, config precedence, path policy, atlas candidate selection and validation, acceptance of an applied atlas through assembly and the bundle, rejection of missing or inconsistent override evidence, USB/wireless parity, device selection failures, same-identity duplicate routes, wireless reconnect with a new address, identity mismatch, disconnect recovery, same-size partial files, stale journals, insufficient local and device space, argv limits with Unicode paths, default versus full verification, cancellation, and the absence of pairing secrets in argv, logs, and journals.

The acceptance suite uses synthetic fixtures and a fake ADB. It does not prove real device behavior, real USB or wireless performance, Android storage quirks, the pinned app's runtime behavior, or visual quality.

## Release-note wording

Use this split exactly:

- "USB and wireless use one implementation and pass the same synthetic parity suite."
- "No device has been transferred through the new ADB backend during development; it has been exercised against a fake ADB fixture."
- If a read-only device smoke is later performed, name the exact build, route, and probes (`discover`, `select`, `identity`, free space, toolbox). Do not describe a read-only probe as a transfer.
- "The reference payload transfer is partially verified; the full SHA-256 readback was cancelled. It is not fully hash-verified."
- "One user-reported reference run exists on a Galaxy S24 Ultra with Andiweli OpenMW 0.51.0-20 and GL4ES. Other devices, other engine builds, and broad gameplay coverage are unverified."
- "The oversized atlas is encoded by the in-repo pinned runner with independent BC1 decoded-pixel validation and assembled through the local bundle in synthetic tests. It was not run against the reference game assets or the device, and there is no human visual review."

Whether a read-only device smoke is required before tagging is an owner decision. The default is recommended, not required. If it is skipped, the release notes must state the gap.

## Out of scope

Do not add these to the alpha in an attempt to close a limitation:

- Repacking BSA archives.
- Media transforms.
- New texture tiers.
- Pairing automation.
- Auto-enabling Android debugging.
- Save migration.
- Lua, quest, or audio test automation.
- Additional device profiles.
- Any download or install of tools by the converter.
