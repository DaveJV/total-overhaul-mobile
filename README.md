<h1 align="center">Total Overhaul Mobile</h1>

<p align="center"><strong>Take your modded Morrowind from PC to Android.</strong></p>

<p align="center">
  A free, open-source Windows companion for bringing your installed Modding-OpenMW Total Overhaul to OpenMW on Android. Build a mobile-ready copy of your game and transfer it to your phone, without assembling the mod list all over again.
</p>

<p align="center">
  <a href="https://github.com/DaveJV/total-overhaul-mobile/releases/download/v0.2.0-beta/TotalOverhaulMobile-0.2.0b1-win-x64.zip"><strong>Download for Windows</strong></a>
  &nbsp; | &nbsp;
  <a href="#getting-started">Getting started</a>
  &nbsp; | &nbsp;
  <a href="https://github.com/DaveJV/total-overhaul-mobile/releases/tag/v0.2.0-beta">Release notes</a>
</p>

<p align="center">Created and maintained by <a href="https://github.com/DaveJV"><strong>DaveJV</strong></a></p>

<p align="center">v0.2.0-beta · Windows 10/11 (64-bit) · 16 MB portable download · No Python required</p>

<p align="center">
  <img src="docs/images/transfer-method.png" alt="Total Overhaul Mobile wizard showing build-only, manual copy, USB and Wi-Fi transfer options" width="820">
</p>

## Morrowind, wherever you go

Total Overhaul is a huge upgrade to Morrowind, but preparing hundreds of mods for Android by hand is a project in itself. Total Overhaul Mobile helps take care of that work for you. It reads your existing PC setup, prepares a separate copy for Android, optimizes textures and generates the OpenMW configuration with your intended mod load order.

You keep your original installation. You choose how the finished files get to your phone.

### What you can do

- **Find your installation:** automatically search for your OpenMW profile and Total Overhaul, or select them yourself.
- **Build for Android:** create a separate mobile-ready game folder and configuration.
- **Save storage:** prepare optimized textures while protecting special-purpose textures and preserving archives.
- **Transfer your way:** use USB, Wi-Fi, manual copying or build locally without a connected phone.
- **Pick up where you left off:** resume interrupted builds and supported transfers using the same workspace.
- **Stay in control:** review compatibility warnings, select your device and confirm replacements. Your existing PC installation and saves are not modified.

## Getting started

**1. Prepare your game.** Install your own copy of Morrowind and follow the [Total Overhaul installation guide](https://modding-openmw.com/guides/auto/total-overhaul/windows) on your PC. Install the supported [OpenMW Android 0.51.0-20](https://github.com/Andiweli/OpenMW-Android/releases/tag/0.51.0-20) on your phone.

**2. Download and extract.** Get the [Windows beta ZIP](https://github.com/DaveJV/total-overhaul-mobile/releases/download/v0.2.0-beta/TotalOverhaulMobile-0.2.0b1-win-x64.zip) and extract the entire folder. Open `TotalOverhaulMobile.exe`. No installer or separate Python setup is required.

**3. Follow the wizard.** Find your installation, choose where to save the build, select your transfer method and review the compatibility check. The app guides you through preparing the files.

**4. Play on Android.** Transfer the prepared files, then configure OpenMW using the generated game folder and configuration instructions. See the [launcher setup guide](docs/user/launcher.md) for the final step.

[Full setup walkthrough](docs/user/gui.md) · [Requirements](docs/user/prerequisites.md)

## How much storage do I need?

A full reference conversion of Total Overhaul produced a **54.1 GiB** mobile payload with 679 content entries and 1,241 mod layers. On the reference Samsung Galaxy S24 Ultra, startup took roughly two minutes, with smooth gameplay reported afterward.

Your results depend on your installed mods, texture choices, available storage and device. Allow plenty of free space for the source installation and the new build on your PC, plus the finished payload on your phone. The application checks available space before building or transferring.

## Before you download

| | What you need |
| --- | --- |
| PC | Windows 10 or 11, 64-bit |
| Game | Your own Morrowind installation and an installed Total Overhaul profile |
| Android | Target build: Andiweli OpenMW 0.51.0-20, ARM64, GL4ES |
| Storage | Enough free space for the separate mobile build and phone payload |
| USB / Wi-Fi | [Android platform-tools](https://developer.android.com/tools/releases/platform-tools) and debugging enabled on your phone; not needed for build-only or manual copying |

The beta targets the reference Android build above. Other engine builds and devices are not guaranteed to work. The full reference result predates the portable GUI; see [reference results and limitations](docs/user/limitations.md) for details. The current beta is a prerelease, and compatibility checks are not a guarantee that every mod will run.

## Help and documentation

- [Setup guide](docs/user/gui.md): start here if you're new to the application.
- [Requirements and supported versions](docs/user/prerequisites.md)
- [Manual transfer](docs/user/manual-transfer.md) or [USB and Wi-Fi transfer](docs/user/deploy.md)
- [Android launcher setup](docs/user/launcher.md)
- [Reference results and known limitations](docs/user/limitations.md)
- [Command-line and developer documentation](docs/development.md)

Having trouble or have a suggestion? [Open an issue](https://github.com/DaveJV/total-overhaul-mobile/issues). Include your app version, phone model, OpenMW build and any relevant error message. Remove private paths or sensitive information from logs before sharing them.

If this project helps you get Total Overhaul running on your phone, consider starring the repository so other Morrowind players can find it.

## License and credits

Total Overhaul Mobile is an independent project licensed under [GPL-3.0-only](LICENSE). It is not affiliated with Bethesda, OpenMW, the Modding-OpenMW team or the Android port.

Thank you to the [OpenMW](https://openmw.org/) community, [Modding-OpenMW](https://modding-openmw.com/), the [Android port](https://github.com/Andiweli/OpenMW-Android) and the mod authors whose work makes Total Overhaul possible. The application does not include or redistribute Morrowind, mods, OpenMW or external tools. You supply those separately.
