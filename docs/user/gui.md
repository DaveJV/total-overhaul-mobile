# Getting started with Total Overhaul Mobile

This guide covers the portable Windows beta. It takes you from an already installed Total Overhaul profile to a mobile build or transfer. No Python installation is required.

[Download the Windows beta](https://github.com/DaveJV/total-overhaul-mobile/releases/tag/v0.2.0-beta) · [Requirements](prerequisites.md)

## 1. Prepare your PC and phone

- Install Morrowind and complete the [official Total Overhaul installation guide](https://modding-openmw.com/guides/auto/total-overhaul/windows).
- Install the supported [Andiweli OpenMW Android 0.51.0-20](https://github.com/Andiweli/OpenMW-Android/releases/tag/0.51.0-20) on the phone (ARM64, GL4ES).
- Make sure you have enough free space for the new mobile build on your PC and its copy on your phone. The reference conversion produced a 54.1 GiB payload; other builds can be larger.
- If you intend to transfer with USB or Wi-Fi, download [Android platform-tools](https://developer.android.com/tools/releases/platform-tools) and extract them. Build-only and manual copying do not require them.

The app reads your existing installation; it does not download the mod list or copy your PC saves.

## 2. Open the app

1. Download `TotalOverhaulMobile-0.2.0b1-win-x64.zip` from the release page.
2. Extract the whole ZIP to a writable folder.
3. Launch `TotalOverhaulMobile.exe` inside the extracted folder. Keep `tom.exe` and the `_internal` folder alongside it.

The application is unsigned, so Windows may display a SmartScreen warning. Verify that the download came from the project's release page. Do not disable SmartScreen system-wide.

## 3. Find your installation

![The setup screen with automatic profile discovery and a save location selector](../images/setup.png)

Choose **Find automatically** to look for your OpenMW configuration and Total Overhaul installation. Confirm the correct result, or use **Browse** to select your own `openmw.cfg`.

Choose a **Save location** with enough free space. Use a separate workspace, not your game or mod directory. The app keeps the configuration, build output and resume information there. Choose **Continue**.

## 4. Choose how to transfer

![The four transfer choices in the wizard](../images/transfer-method.png)

| Method | What happens |
| --- | --- |
| Build only | Prepare the files on your PC without a phone. |
| Build, then I'll copy it myself | Prepare the files for manual copying. |
| Build, then send over USB | Prepare the files, then transfer using a USB connection and ADB. |
| Build, then send over Wi-Fi | Prepare the files, then transfer over your local network using wireless debugging and ADB. |

USB and Wi-Fi use the same deployment backend. Pick whichever is convenient.

## 5. Review compatibility and textures

The wizard performs a static compatibility check of your selected installation. Review any problems or limitations before continuing. A static check can identify known issues but cannot guarantee runtime compatibility.

The texture screen offers two choices. **Keep original textures** avoids requiring texconv for the oversized atlas; the retained atlas may exceed the target's assumed texture limit and is not equivalent to the reference conversion. The advanced option requires the exact supported texconv build to prepare the reference atlas. See [encoder requirements](prerequisites.md#texconv-for-the-oversized-atlas) for the pinned version and hash.

Other texture optimization follows the selected build policy. Review the detailed settings under **Advanced settings** if needed, then continue to Build.

## 6. Build the mobile copy

Select **Build**. The app prepares the game files and Android configuration, leaving your original installation intact. Large profiles can take considerable time and disk space.

The progress display shows the current operation. You can cancel the build and reopen the same workspace later to resume. Keep the workspace and its build records intact.

After the build finishes, review the results. Blocking compatibility or assembly findings need to be resolved before automated transfer. Known static limitations may require an explicit acknowledgment.

- **Build only:** your finished files stay on the PC.
- **Manual copy:** follow the [manual transfer guide](manual-transfer.md) using the generated bundle instructions.
- **USB or Wi-Fi:** continue to **Transfer**.

## 7. Send to your phone (optional)

### USB

Enable developer options and USB debugging on your phone, connect the cable, and accept the debugging authorization prompt. Make sure ADB is available on your PC (on PATH or through the advanced settings).

### Wi-Fi

On Android 11 or newer, enable Wireless debugging and pair with your PC using Android platform-tools. Pairing is done outside the application. Use the phone's connection address and port with **Connect**, not the pairing port or pairing code. See the [deployment guide](deploy.md) for the full pairing instructions.

### Transfer

1. Select **Refresh devices**, choose the correct phone and confirm its identity.
2. Read and acknowledge any applicable known limitations. Resolve actual blockers first.
3. Select **Send to phone** and let the transfer finish. If a recognized installation needs to be replaced, read the confirmation carefully before accepting.
4. Keep the workspace until you've checked the game. If a supported transfer is interrupted, reconnect and use the same build and target to resume. See [transfer recovery](deploy.md#interrupted-marker-writes-and-replacement-recovery) for details.

## 8. Launch OpenMW on Android

Use the game folder and launcher arguments from your build's generated instructions. In the reference layout, select the game folder containing `Data Files` and the numbered mod folders, not `Data Files` itself.

Confirm `Morrowind.ini` exists in the game root (copy it from your own installation if necessary). Enter the generated `--config` argument in the Android launcher's Command line preference. The app prepares the configuration but does not change the launcher's settings for you.

[Detailed launcher setup](launcher.md)

Launch the game and check it before deleting your PC build or any backups. A completed transfer does not establish that the game runs correctly.

## If something goes wrong

- Check **Advanced settings** or the detailed error information for the reason and suggested action.
- Keep the same workspace and bundle when recovering an interruption.
- Do not delete files from an unrelated installation or remove ownership markers just to bypass a refusal.
- See [known limitations](limitations.md) and [deployment recovery](deploy.md) for detailed behavior.
- [Report an issue](https://github.com/DaveJV/total-overhaul-mobile/issues) with the version, error message, phone and engine build. Remove personal paths and sensitive information from any logs you share.

For command-line usage, source builds and engineering details, see [developer documentation](../development.md).
