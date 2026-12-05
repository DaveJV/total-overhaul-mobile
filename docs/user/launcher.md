# Launcher setup, game folder, and arguments

This page gives the exact reference layout for the pinned Andiweli OpenMW Android 0.51.0-20 launcher and explains what the launcher owns. The generated instructions JSON and deploy report always take precedence if your package or target root differs.

## The game folder

The launcher discovers the base game as a directory named `Data Files` plus every immediate sibling directory. The generated layout is therefore:

```text
<game folder>/Data Files          base game
<game folder>/mod-0000            first mod layer, in order
<game folder>/mod-0001            second mod layer, in order
...
```

The order of the `mod-NNNN` directories is the load order. Do not sort, rename, or flatten them. Do not select the `Data Files` directory itself as the game folder; select its parent.

For the reference profile with package `com.ast.openmw`, the exact game folder is a new scoped directory outside the launcher's own user-files root:

```text
/storage/emulated/0/TOM/OpenMW
```

The base game is then at:

```text
/storage/emulated/0/TOM/OpenMW/Data Files
```

The launcher's user-files root remains:

```text
/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW
```

The converter reads the launcher-owned `resources/vfs-mw` below that root for the generated override. It never writes the launcher's own config directory or launcher settings, and the generated config directory is always a sibling of the scoped target, not part of that root.

The launcher's game check also expects `Morrowind.ini` in the game root. That file is outside the data-directory layout, so confirm it is present rather than assuming the payload contains it. If it is missing, copy it from your own Morrowind installation.

If you chose a different scoped installation directory under your game root, use the folder printed by the deploy report or manual instructions. The path above is the reference default, not a hardcoded requirement.

## The command line

The generated user override is loaded from a separate tool-owned config directory that has higher priority than the launcher's global file. The exact reference command line is:

```text
--config "/storage/emulated/0/TOM/OpenMW-config"
```

Set this in the launcher's Command line preference. The launcher builds its argument list as `--resources <path> <commandLine>`. It forwards the preference only when the string contains `--`, which the generated value does. For a different target root, the config directory is the non-overlapping sibling `<target_root>-config`; the deploy report and generated instructions give the exact value.

The related reference paths are:

| Purpose | Reference path |
|---|---|
| Game folder selected in the launcher | `/storage/emulated/0/TOM/OpenMW` |
| Tool-owned user config override directory | `/storage/emulated/0/TOM/OpenMW-config` |
| User files root (launcher-owned; never written) | `/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW` |
| Engine `vfs-mw` data directory (read only) | `/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW/resources/vfs-mw` |
| App-private files root (launcher-owned) | `/data/user/0/com.ast.openmw/files` |

Install the generated `openmw.cfg` as `<tool-owned config dir>/openmw.cfg`. OpenMW always loads a directory's `openmw.cfg` when that directory is passed with `--config`. The generated `settings.cfg` and the rest of the bundle follow the paths in the build's instructions JSON. The config directory is claimed with `.tom-config.json`; a pre-existing non-empty directory without that marker is never written.

OpenMW writes runtime settings such as `settings.cfg` into the last `--config` directory. In this layout that is the tool-owned directory, not the launcher's own config directory. A later deploy refuses changed owned config files unless you pass `--replace-recognized` and confirm, and it backs them up on the host first.

Setting the Command line preference is a write to app-private launcher settings. The converter does not perform that write during a normal build, and it does not claim that the preference has been applied. Do it yourself in the launcher, or use a separately authorized deployment step.

## Why an override is needed

The Android launcher regenerates its global `openmw.cfg` from its own mod database on every start. The launcher's database order, not a copied file, determines runtime precedence. A generated `openmw.cfg` alone is not authoritative unless the launcher database matches it.

OpenMW 0.51 loads configuration in layers: local config, global config, then extra config directories passed with `--config`, with later layers winning. The generated override is designed for that order. This is source-verified behavior, but the exact runtime precedence on the device is not verified; record it as an open limitation until a device check proves it.

The override uses only the safe shape:

- `replace=data`
- `replace=content`
- `replace=groundcover`
- `replace=fallback-archive`

It never emits `replace=config`, which would discard the lower configuration layers.

It repeats the full intended lists, plus the launcher-injected runtime layer:

- `resources/vfs-mw` before the game data, so `replace=data` does not drop the engine fallback scripts.
- The launcher `handheld`, `launcher-settings`, and `cheats` data directories.
- `handheld.omwscripts`, `launcher-settings.omwscripts`, and `cheats.omwscripts` content entries.

The launcher writes those three data directories and content files on every start, even when the optional mode is off; the content file is then empty. Disabling handheld mode or cheats keeps their scripts empty, but the entries are still present. Do not remove them from the override without an explicit replacement decision.

The engine itself inserts `<resources>/vfs` as a data directory. The launcher separately adds `<user files>/resources/vfs-mw`; the override repeats that line before the game data because a `replace=data` line would otherwise drop it.

## What the launcher owns

Do not try to force these through `settings.cfg` and expect the launcher UI or the runtime to follow:

- Shadows.
- Video resolution x/y.
- Groundcover enabled, density, rendering distance, and point lighting.
- Post-processing chain, transparent postpass, and enabled state.
- GUI font size and controller keys.
- Sound camera listener and doppler.
- The `LIBGL_SHRINK` preference (values `off`, `low`, `medium`, `high`).
- Launcher defaults for viewing distance and framerate limit.

The launcher writes these on every start from its own preferences. Set them in the launcher UI. A `settings.cfg` value may be overwritten or ineffective.

The generated `settings.cfg` is limited to whitelisted keys the launcher does not own. The bundle records the dropped PC keys and the launcher-owned keys so you can review the difference. It does not copy PC engine resources, the PC shader chain, navmesh cache, or PC saves.

## First launch

1. Confirm the game folder contains `Data Files`, the ordered `mod-NNNN` directories, and `Morrowind.ini`.
2. Confirm the tool-owned config directory (`<target_root>-config`) contains the generated `openmw.cfg` and `.tom-config.json`, and that the launcher Command line preference points at that directory.
3. Start the launcher, confirm it sees the game folder, and start the game.
4. Inspect `openmw.log` for the loaded config file, the data directories in order, and the final content list. The log should show the `vfs-mw` layer before the base game and the mod layers.
5. Expect the first start to take noticeably longer than later starts. The reference report was about two minutes on a Galaxy S24 Ultra, with smooth gameplay afterward. Your device and storage can differ.

The first-run wizard may add data directories or content. The pinned launcher's exact behavior is not fully probed. If the log differs from the generated order, stop and review the launcher database and the override rather than assuming the build is wrong.

## Rollback

The converter never modifies or deletes your previous installation, the launcher's own user config directory, or your saves. To stop using this profile:

1. In the launcher, clear the Command line preference or point it at your previous config directory. The generated `--config` value points at the tool-owned `<target_root>-config` directory, which is separate from the launcher's own config directory.
2. Select your previous game folder in the launcher.
3. Leave the new scoped installation and its sibling config directory in place until you have confirmed you no longer need them, then remove only those directories with your own tools.

Do not delete the launcher's data, your saves, or unrelated shared storage while rolling back.

## Runtime status

A correct game folder and command line are necessary but not sufficient. Transfer verification does not prove that the profile starts, loads every plugin in order, renders correctly, or remains stable. The only reference runtime result is the user report in [limitations](limitations.md). Other devices, other engine builds, water and view-distance tuning, and broad quest/Lua/audio coverage remain unverified.
