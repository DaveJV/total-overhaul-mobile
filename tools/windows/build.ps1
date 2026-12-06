<#
.SYNOPSIS
Builds the portable Windows x64 beta package and zip outside the repository.

.DESCRIPTION
Validates the version fields and release gates, installs the pinned build
tooling into a throwaway virtual environment, builds both executables into one
one-dir package, adds notices, verifies the frozen code digest, writes
build-record.json and SHA256SUMS.txt, and creates the zip.

The build refuses an output path inside the repository.  A full build also
refuses to run until the package version, __version__, and tom --version agree,
the GUI entry point exists, and the owner-supplied LICENSE file exists (D5).

.PARAMETER Out
Output directory outside the repository.  Receives the package folder, zip,
build-record.json, and SHA256SUMS.txt.

.PARAMETER Python
Optional CPython 3.13 x64 interpreter.  Defaults to the py launcher 3.13 or
python on PATH.

.PARAMETER CheckOnly
Run skeleton and release-gate checks without installing or building anything.

.PARAMETER KeepWork
Keep the throwaway build environment under %TEMP% for diagnosis.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Out,

    [string]$Python = "",

    [switch]$CheckOnly,

    [switch]$KeepWork
)

$ErrorActionPreference = "Stop"

function Resolve-BuildPython {
    param([string]$Requested)

    if ($Requested) {
        $command = Get-Command $Requested -ErrorAction SilentlyContinue
        if (-not $command) {
            throw "python_not_found: $Requested"
        }
        return $command.Source
    }

    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        $candidate = & py -3.13 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $candidate) {
            return ([string]($candidate | Select-Object -First 1)).Trim()
        }
    }

    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        return $python.Source
    }
    throw "python_not_found: install CPython 3.13 x64 from python.org"
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Helper = Join-Path $PSScriptRoot "build_support.py"
$Requirements = Join-Path $PSScriptRoot "requirements-build.txt"
$Spec = Join-Path $PSScriptRoot "tom.spec"
$Smoke = Join-Path $RepoRoot "tests\frozen\smoke.py"
$OutPath = [System.IO.Path]::GetFullPath($Out)

$PythonExe = Resolve-BuildPython -Requested $Python
$infoText = & $PythonExe $Helper python-info
if ($LASTEXITCODE -ne 0) {
    throw "python_info_failed: $PythonExe"
}
$info = $infoText | ConvertFrom-Json
if ($info.implementation -ne "CPython" -or $info.major -ne 3 -or $info.minor -ne 13 -or $info.bits -ne "64bit") {
    throw "python_unsupported: need CPython 3.13 x64, got $($info.implementation) $($info.version) $($info.bits)"
}

$preflightArgs = @(
    $Helper, "preflight",
    "--repo-root", $RepoRoot,
    "--out", $OutPath,
    "--python", $PythonExe,
    "--json"
)
if (-not $CheckOnly) {
    $preflightArgs += "--require-final"
}
$preflightText = & $PythonExe @preflightArgs
$preflightExit = $LASTEXITCODE
$preflightText | Write-Host
$preflight = $preflightText | ConvertFrom-Json

if (-not $preflight.skeleton_ok) {
    Write-Host "error: skeleton checks failed; no build was attempted"
    exit 1
}

if ($CheckOnly) {
    if (-not $preflight.final_ok) {
        Write-Warning "Final release gates are not satisfied. This is expected before W1a, W2, and D5 land."
        $preflight.checks | Where-Object { $_.phase -eq "final" -and -not $_.ok } |
            ForEach-Object { Write-Warning ("{0}: {1}" -f $_.code, $_.detail) }
    }
    Write-Host "check-only complete: skeleton validated; no build was attempted"
    exit 0
}

if ($preflightExit -ne 0 -or -not $preflight.final_ok) {
    Write-Host "error: final release gates are not satisfied; no build was attempted"
    exit 2
}

$Version = [string]$preflight.versions.project
if (-not $Version) {
    throw "version_mismatch: project version is empty"
}
$DistName = "TotalOverhaulMobile-$Version-win-x64"

$WorkRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("tom-build-" + [guid]::NewGuid().ToString("N"))
$Venv = Join-Path $WorkRoot "venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$DistPath = Join-Path $OutPath $DistName
$ZipPath = Join-Path $OutPath ($DistName + ".zip")

try {
    New-Item -ItemType Directory -Path $OutPath -Force | Out-Null
    New-Item -ItemType Directory -Path $WorkRoot -Force | Out-Null

    Write-Host "creating throwaway build environment: $Venv"
    & $PythonExe -m venv $Venv
    if ($LASTEXITCODE -ne 0) {
        throw "venv_failed: $Venv"
    }

    Write-Host "installing pinned build requirements"
    & $VenvPython -m pip install --disable-pip-version-check --no-input --require-hashes -r $Requirements
    if ($LASTEXITCODE -ne 0) {
        throw "dependency_install_failed: see pip output above"
    }

    $VersionTom = Join-Path $WorkRoot "version-tom.txt"
    $VersionGui = Join-Path $WorkRoot "version-gui.txt"
    & $VenvPython $Helper version-info --version $Version --description "Total Overhaul Mobile command line" --original-filename "tom.exe" --out $VersionTom --json | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "version_info_failed: tom.exe"
    }
    & $VenvPython $Helper version-info --version $Version --description "Total Overhaul Mobile setup wizard" --original-filename "TotalOverhaulMobile.exe" --out $VersionGui --json | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "version_info_failed: TotalOverhaulMobile.exe"
    }

    Write-Host "building $DistName with PyInstaller"
    Push-Location $RepoRoot
    try {
        $previousNoBytecode = $env:PYTHONDONTWRITEBYTECODE
        $env:PYTHONDONTWRITEBYTECODE = "1"
        & $VenvPython -m PyInstaller --noconfirm --clean --log-level WARN --distpath $OutPath --workpath (Join-Path $WorkRoot "pyi") $Spec -- --version $Version --dist-name $DistName --tom-version-file $VersionTom --gui-version-file $VersionGui
        if ($LASTEXITCODE -ne 0) {
            throw "pyinstaller_failed: exit $LASTEXITCODE"
        }
    }
    finally {
        $env:PYTHONDONTWRITEBYTECODE = $previousNoBytecode
        Pop-Location
    }

    if (-not (Test-Path $DistPath)) {
        throw "package_missing: $DistPath"
    }

    Copy-Item (Join-Path $PSScriptRoot "README-FIRST.txt") (Join-Path $DistPath "README-FIRST.txt") -Force
    Copy-Item (Join-Path $RepoRoot "LICENSE") (Join-Path $DistPath "LICENSE.txt") -Force
    & $VenvPython $Helper notices --out (Join-Path $DistPath "notices") --json | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "notices_failed: see output above"
    }

    Write-Host "checking package layout, sources, notices, and distribution policy"
    & $PythonExe $Smoke --package $DistPath --source $RepoRoot --version $Version --layout-only --json
    if ($LASTEXITCODE -ne 0) {
        throw "smoke_failed: package layout"
    }

    Write-Host "checking executable startup and GUI self-test"
    & $PythonExe $Smoke --package $DistPath --source $RepoRoot --version $Version --timeout 30 --json
    if ($LASTEXITCODE -ne 0) {
        throw "smoke_failed: executable startup"
    }

    Write-Host "writing zip"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path $ZipPath) {
        Remove-Item -Force $ZipPath
    }
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $DistPath,
        $ZipPath,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $true
    )

    $venvPythonVersion = (& $VenvPython -c "import sys; print('.'.join(map(str, sys.version_info[:3])))").Trim()
    $pyinstallerVersion = (& $VenvPython -c "import PyInstaller; print(PyInstaller.__version__)").Trim()
    & $VenvPython $Helper record --repo-root $RepoRoot --out $OutPath --dist $DistPath --zip $ZipPath --python-version $venvPythonVersion --pyinstaller-version $pyinstallerVersion --json
    if ($LASTEXITCODE -ne 0) {
        throw "record_failed: see output above"
    }

    Write-Host "checking zip contents and frozen code digest"
    & $PythonExe $Smoke --zip $ZipPath --source $RepoRoot --version $Version --json
    if ($LASTEXITCODE -ne 0) {
        throw "smoke_failed: zip"
    }

    $zipHash = (Get-FileHash -Algorithm SHA256 -Path $ZipPath).Hash.ToLowerInvariant()
    Write-Host ""
    Write-Host "package: $DistPath"
    Write-Host "zip:     $ZipPath"
    Write-Host "sha256:  $zipHash"
    Write-Host "record:  $(Join-Path $OutPath 'build-record.json')"
}
catch {
    Write-Host ("error: " + $_.Exception.Message)
    exit 1
}
finally {
    if ($WorkRoot -and (Test-Path $WorkRoot) -and -not $KeepWork) {
        Remove-Item -Recurse -Force $WorkRoot -ErrorAction SilentlyContinue
    }
}
