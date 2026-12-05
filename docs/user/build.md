# Build-only workflow

Build-only produces a complete Android payload and config without ADB, a serial, or a connected device. It is the same build used before a USB or wireless deployment, and it is the whole workflow for manual transfer.

## Interface status

The reviewed alpha interface is one entry point:

```text
tom --version
tom build --config <total-overhaul-mobile.toml>
tom stage <name>
tom clean --stale
```

These commands and the `--config` option are part of the reviewed alpha interface. The exact placement of global options and the optional stage selector syntax are provisional until the integration commit fixes them. Do not add or assume flags that are not in the integration help text.

`tom build` checks the local input manifest before doing work, runs the stages in order, writes stage records, and assembles the output. `tom stage <name>` runs one stage for diagnostics or resume. `tom clean --stale` lists non-current stage directories under the configured output root and removes them only after confirmation.

## Configuration

Configuration precedence is strict:

1. A command-line value.
2. A TOML file passed with `--config`.
3. Built-in defaults.

Environment variables are not read. `ANDROID_SERIAL` is deliberately ignored and is stripped from child `adb` processes. There is no implicit discovery of a config file in the current directory or the home directory. OpenMW path candidates are offered only with explicit confirmation.

Path rules:

- Relative paths in a TOML file resolve against that file's directory.
- Relative command-line paths resolve against the current working directory.
- Unknown keys are errors.
- Secret-like keys such as `pairing_code`, `password`, and `token` are rejected.
- The resolved value and its source (`cli`, `file`, or `default`) for every key are written to `resolved-config.json` in the run directory.

Keys are split by purpose:

| Scope | Values |
|---|---|
| Build | Source config, mod root, PC settings, texture tier, budget, local-disk reserve, atlas policy, encoder path |
| Deploy | adb path, transport selector, target game root, device reserve, verification level |
| Output | Staging and output root outside the repository |

Only build keys enter build stage keys. Changing a deploy value such as the target root or verification level does not invalidate a completed build.

The checked-in `config.example.toml` is the authoritative key list once integration lands. At the reviewed base it still shows a deploy serial in the target/build section; the integration moves deploy-only values out of the build input as required by the alpha review.

## Stages

`tom build` drives these stages:

1. **Inventory.** Parse the effective OpenMW configuration, includes, ordered data directories, fallback archives, content, and groundcover. Produce the frozen input manifest, lookup and collision findings, and measured size accounting.
2. **Compatibility audit.** Evaluate the ordered plugins and dependencies against the pinned Android profile. Record evidence and blockers. No silent plugin removal.
3. **Textures.** Apply the approved 1024 tier and the atlas policy. Stage only validated outputs.
4. **Mobile config.** Generate the target layout, ordered config, settings whitelist, user override candidate, and launcher instructions.
5. **Assembly.** Build the payload from the final plan and write the final manifest.

The exact stage names used by `tom stage` are the reviewed names above; confirm them in the integration help text.

## Frozen inputs and invalidation

At build start, every source in the frozen manifest is re-statted for size and `mtime_ns`. Any mismatch blocks the build with `source_changed_since_inventory` and asks for a new inventory run. A stale inventory is never used silently.

Every stage writes `stage-record.json` with schema `stage-record-1`:

- stage and contract version
- code digest of the installed package source
- input digests
- canonical parameters
- tool versions and hashes
- upstream stage keys
- status (`partial` or `complete`)
- timestamps

The stage key is the SHA-256 of canonical JSON over those fields. Outputs live in `<out>/stages/<stage>/<key[:16]>/`. A changed key means a new directory. Old directories are never mutated and are never deleted automatically. A `partial` stage is never consumed downstream.

Record-level resume inside a stage is allowed only when the stage key matches the current key, the source size and `mtime_ns` match, and the output exists with the recorded size. `--verify-resume-hashes` additionally re-reads the recorded output hash. `--resume` allows a stage to reuse valid records; it does not reuse a record from a different key.

This means:

- Changing the tier, an atlas parameter, the encoder hash, an input digest, or the code digest produces a new stage directory and redoes that stage.
- Re-running with `--resume` after a real parameter change restages the work rather than reporting the old outputs under the new parameters.
- Old stage directories remain until you run `tom clean --stale` and confirm.

## Texture policy

The approved alpha policy is conservative:

- Default and only approved tier: 1024 long side.
- Method: drop whole top mip levels and copy the remaining encoded bytes unchanged.
- No pixel resampling, no normal renormalization, and no alpha repacking.
- Normal, specular, height, alpha, and material maps are conditional: they are kept out of the primary conservative projection and may only be transformed when the retained encoded payload matches the source byte for byte and the header, semantic class, and alpha capability all validate.
- UI, font, lookup, support, environment, special-format, archive-member, non-DDS, malformed, and unknown assets are protected outright.
- Archives stay whole. The alpha does not repack BSA files.
- A no-mip texture that is above the tier cannot be reduced by stripping. It is kept whole and reported as a blocker rather than resampled.
- Outputs are validated before they are recorded. A changed source, tier, semantic config, override document, encoder, or code version invalidates the affected downstream output.

The reference source contains a single oversized normal atlas, `tx_imperial_atlas1_n.dds`, at 2048x16691. That file cannot reach the limit by top-mip stripping and is the only encoder candidate in the reference profile.

## Oversized atlas

The general candidate rule is a DDS whose largest dimension exceeds the target maximum and which cannot reach the limit by top-mip stripping. The output long side is the target max texture size (16384 for the reference profile, recorded as assumed until the device is probed), the width is rounded to a multiple of 4, and the format and mip count are preserved.

For the reference candidate, the pinned recipe is:

```text
texconv.exe -nologo -nogpu -f <source BC format> -w <w> -h <h> -m <source mip count> -y -o <stage-dir> <source>
```

The source is copied into the stage directory first so the encoder never writes beside your source file. The encoder is refused if its SHA-256 is not the pinned value.

Validation is independent of the encoder. It checks the header dimensions, format, and mip count against the plan, decodes the full source and the output, and computes normal-length statistics and angular error on a fixed deterministic sample grid. Reference values are mean angle 3.4 degrees, p95 9.5 degrees, and p99 15.0 degrees. Proposed acceptance is p95 at most 12 degrees and a normal-length fraction in [0.8, 1.2] that is not lower than the source by more than 0.01.

If the output SHA-256 equals the reference output `33e7d424...a1d5`, the stage records `reference_identical: true`. A different hash alone does not fail the build, because BC1 output can vary by encoder internals, but it is reported and the independent validation still has to pass.

If the pinned encoder is missing or mismatched, the default is to fail closed with `atlas_encoder_missing`. The explicit alternative is:

```text
tom build --config <file> --atlas-policy keep-original
```

That keeps the atlas byte-identical and records that it exceeds the assumed 16384 px limit and that the result is not reference-equivalent. Do not describe a keep-original build as reproducing the reference result.

## Assembly and final manifest

The final manifest is `final-manifest.jsonl`. Each row records:

- `target_relative`
- `bytes`
- `sha256`
- `asset_id`
- `decision`
- `layer`
- `override` flag

The SHA-256 of the final manifest is the payload digest.

Assembly state is keyed by the assembly-plan digest. A resume skips an entry only when the recorded `sha256`, `asset_id`, and size all equal the current plan item. A same-size file with different content or a different asset is re-copied, never trusted. After assembly, a full listing of the payload root must equal the plan set exactly. Missing files, extra files, and size mismatches each fail assembly.

The build budget is checked against local free space and the configured budget before writing. Device free space is not a build input; it is checked at deploy preflight and on every resume.

## Output bundle

The build writes to the configured output root outside the repository. The reviewed bundle contents are:

- The assembled payload root.
- `final-manifest.jsonl`, whose hash is the payload digest.
- The generated config bundle: `openmw.cfg`, `openmw-user-override.cfg`, `settings.cfg`, `config-plan.json`, `launcher-recommendations.json`, `packaging-notes.json`, the performance protocol, and the report.
- `resolved-config.json` with the source of every config value.
- Stage directories and their `stage-record.json` files.
- Manual-transfer instructions and the manifest needed to check a manual copy.

Packaging may group these files differently, but the final manifest and the generated config files are always included.

## Manual transfer

Use [manual transfer](manual-transfer.md) after a successful build-only run. You can also deploy the same bundle over USB or wireless with [deploy](deploy.md). The build result is identical; only the transfer method differs.
