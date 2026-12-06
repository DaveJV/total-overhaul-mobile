Total Overhaul Mobile 0.2.0b1 - Windows x64 portable beta
=========================================================

Read this before running anything.

1. Extract the whole folder first
   Extract this archive with Windows Explorer or 7-Zip, then run the
   executables from the extracted folder. Do not run them from inside the
   archive view. Keep both executables and the _internal folder together.

2. What you supply
   This package does not include Morrowind, the Total Overhaul profile,
   OpenMW, texconv, or Android platform-tools. You need:
   - your own legitimate Morrowind installation;
   - a Total Overhaul profile installed by following its own instructions;
   - for the atlas, the pinned texconv build whose SHA-256 the wizard shows;
   - for device transfer, your own Android platform-tools 30.0.0 or newer.
   The wizard and tom.exe never download these for you.

3. Start the wizard
   Double-click TotalOverhaulMobile.exe. It walks through workspace, sources,
   inputs, output, workflow, review, build, result, and optional device steps.
   Build-only and manual-transfer workflows need no phone and no ADB.

4. Command line
   tom.exe is the same build and deploy backend used by the wizard.
   Run "tom.exe --help" for commands and "tom.exe --version" for the version.
   A wizard session is reproducible with tom.exe and the generated TOML.

5. What this beta does not claim
   This is an unsigned beta. Windows SmartScreen may warn on first launch.
   There is no installer, no auto-update, no registry write, and no telemetry.
   A completed build or transfer is not runtime verification. The package
   reports "runtime verified: no" and does not claim that any plugin or mod
   works on a device.

6. Files
   TotalOverhaulMobile.exe  GUI wizard
   tom.exe                  command-line build and deploy tool
   _internal\               bundled Python runtime and application sources
   notices\                 third-party license texts and attribution
   LICENSE.txt              license terms for this project's code

7. Logs and data
   Logs, generated TOML, staging, and build outputs stay in the workspace
   folder you choose. Nothing is sent anywhere. Device transfer contacts only
   the ADB server you configure.

8. License and source code
   Copyright (c) 2026 DaveJV. Project code: GNU GPL version 3 only.
   See LICENSE.txt. Corresponding source, including build scripts, must
   accompany any public binary distribution in accordance with the GPL.
   Third-party runtime components retain their respective licenses.
   No game or mod assets are covered by this project's license.
