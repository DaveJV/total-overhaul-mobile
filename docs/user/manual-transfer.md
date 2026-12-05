# Manual transfer

Manual transfer is the build-only path. It needs no ADB, no serial, and no device selection. It uses the same payload, final manifest, generated config, and launcher setup as an automated deployment; only the copy step differs.

Manual transfer is a supported workflow, not a fallback with fewer build features. It has no automated push journal and no on-device readback. You are responsible for the copy and for checking it against the manifest.

## Before you copy

1. Complete a build-only run as described in [build](build.md).
2. Read the generated manual-install instructions JSON. It names the exact source bundle, target paths, game folder, and launcher command line for your build.
3. Keep the build directory intact until the copy is checked. Do not move or rename the manifest.
4. Confirm the phone has enough free space for the payload plus your own reserve. The reference payload is 54.110 GiB.
5. Do not copy PC saves, PC engine resources, navmesh cache, or the PC shader chain.

## Copy the bundle

Copy the assembled payload to the phone's target game folder. Use MTP, a file manager, or the launcher's own import UI if it provides one. Android may restrict desktop writes to `Android/data` on newer releases; the tool does not bypass Android storage controls, and neither should you.

The target game folder is the folder you select in the launcher. It contains the base game as `Data Files` and the mod layers as immediate siblings named `mod-0000`, `mod-0001`, and so on, in order. Do not select the `Data Files` directory itself.

The reference default for the Andiweli package `com.ast.openmw` is a new scoped game folder outside the launcher's own user-files root:

```text
/storage/emulated/0/TOM/OpenMW
```

That is the game folder for the reference profile: it directly contains `Data Files` and the `mod-NNNN` layers. Your build's instructions JSON and deploy report are authoritative if you use a different target root or package.

Copy the generated config bundle to the paths named in the instructions JSON. For a user config override, the reference locations are:

```text
config file:   /storage/emulated/0/TOM/OpenMW-config/openmw.cfg
game folder:   /storage/emulated/0/TOM/OpenMW
user files:    /storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW
engine vfs:    /storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW/resources/vfs-mw
```

The config directory is the sibling `<target_root>-config`, not the launcher's own `.../files/OpenMW/config` directory. Create it yourself and copy the generated config there; do not replace the launcher's global `openmw.cfg` or its user config directory. The generated user override is a separate higher-priority config directory loaded with `--config`. See [launcher](launcher.md) for the exact command line and the order rules.

## Check the copy

Manual transfer has no journal, so check the result yourself before launching:

- Exact coverage: every path in `final-manifest.jsonl` exists in the target, with no extra files in the payload root and no missing files.
- Sizes: every file's size equals the manifest `bytes` value.
- Optional full check: compute SHA-256 for every file and compare it with the manifest `sha256`. This is the only way to exclude same-size corruption.
- Critical files: hash the generated `openmw.cfg`, the user override, `settings.cfg`, and the installation marker if one was written.

A size-only check cannot detect a same-size corrupted file. If you skip the full hash, record that limitation in your own notes.

The tool does not control a manual copy and does not claim device-level verification for it. The reportable fields are still separate: copy completion, verification level you actually performed, and runtime success. A completed copy is not a runtime result.

## Equivalent results

The following are the same for manual transfer and automated deployment:

- The payload bytes and final manifest digest.
- The ordered config and user override.
- The launcher game folder and command line.
- The launcher-owned settings policy.

The following differ:

- Manual transfer has no persistent transfer journal and no automatic resume.
- Manual transfer has no on-device `find`/`stat` coverage check and no device `sha256sum` mode.
- Manual transfer cannot use `--replace-recognized`; if you overwrite a previous installation, you are doing it yourself with your own tools.
- A manual copy has no `.tom-install.json` or `.tom-config.json` marker. A later automated deploy to the same target or config directory refuses to adopt the unmarked directory (`target_not_owned` or `config_not_owned`) instead of overwriting it. Use a new target, or remove the manual copy with your own tools first.

## If the copy is interrupted

Rerun the copy from the beginning or carefully re-copy the remaining files, then repeat the coverage and size checks. Do not assume that a file with the right size is complete. If you use a file manager that leaves partial files, remove only the incomplete copy inside the target payload and copy it again.

Never delete the phone's saves, the launcher's own data, or unrelated folders to make the copy fit. Free space or choose a new target instead.

## Next step

Set up the launcher as described in [launcher](launcher.md), then read [limitations](limitations.md) before treating a successful launch as a verified reference result.
