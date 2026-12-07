#!/usr/bin/env python3
"""Smoke checks for the packaged Windows beta folder or zip.

The script is run on the build host.  It does not need the package to contain
Python on PATH: child processes are started with Python-related environment
variables removed for the executable checks.

Checks:
  * the expected one-dir layout and both executables;
  * README-FIRST.txt, LICENSE.txt, and the three third-party notice files;
  * no game, mod, engine, texconv, platform-tools, or extra .exe file;
  * source and frozen code digests are non-empty and identical;
  * tom.exe --version reports the expected version;
  * TotalOverhaulMobile.exe --self-test exits 0;
  * optional tom.exe build with a caller-supplied disposable config.

Run:
  python tests/frozen/smoke.py --package <folder> --source <repo> --version 0.2.0b1
  python tests/frozen/smoke.py --zip <zip> --source <repo> --version 0.2.0b1
  python tests/frozen/smoke.py --package <folder> --source <repo> --version 0.2.0b1 --layout-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Iterable, Sequence

PACKAGE_NAME = "total_overhaul_mobile"
CORE_RELATIVE = (
    "_internal/total_overhaul_mobile/__init__.py",
    "_internal/total_overhaul_mobile/cli.py",
    "_internal/total_overhaul_mobile/pipeline/build.py",
    "_internal/total_overhaul_mobile/pipeline/stages.py",
)
REQUIRED_FILES = (
    "tom.exe",
    "TotalOverhaulMobile.exe",
    "README-FIRST.txt",
    "LICENSE.txt",
    "notices/THIRD-PARTY-NOTICES.txt",
    "notices/Python-LICENSE.txt",
    "notices/Tcl-Tk-license.terms",
    "notices/PyInstaller-COPYING.txt",
    "notices/sv_ttk-LICENSE.txt",
)
# The GUI theme's Tcl scripts and spritesheet images (non-.py package data;
# see tools/windows/tom.spec's collect_data_files("sv_ttk")).
SV_TTK_RELATIVE = (
    "_internal/sv_ttk/sv.tcl",
    "_internal/sv_ttk/theme/dark.tcl",
    "_internal/sv_ttk/theme/light.tcl",
    "_internal/sv_ttk/theme/spritesheet_dark.png",
    "_internal/sv_ttk/theme/spritesheet_light.png",
)
DENY_NAMES = {
    "morrowind.esm",
    "morrowind.bsa",
    "openmw.exe",
    "openmw-launcher.exe",
    "texconv.exe",
    "adb.exe",
    "fastboot.exe",
    "adbwinapi.dll",
    "adbwinusbapi.dll",
    "morrowind.ini",
}
DENY_SUFFIXES = {
    ".esm",
    ".esp",
    ".bsa",
    ".ba2",
    ".esl",
    ".omwaddon",
    ".omwscripts",
    ".omwgame",
}
DENY_DIRS = {
    "platform-tools",
    "morrowind",
    "bloodmoon",
    "tribunal",
    "openmw",
    "data files",
    "texconv",
}
ALLOWED_EXES = {"tom.exe", "totaloverhaulmobile.exe"}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest(entries: dict[str, bytes]) -> str:
    """Mirror total_overhaul_mobile.pipeline.stages.code_digest."""

    digest = hashlib.sha256()
    for relative in sorted(entries):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_sha256(entries[relative]).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _source_entries(repo: str | Path) -> dict[str, bytes]:
    root = Path(repo) / "src" / PACKAGE_NAME
    entries: dict[str, bytes] = {}
    for path in sorted(root.rglob("*.py"), key=lambda item: item.as_posix()):
        if "__pycache__" in path.parts:
            continue
        entries[path.relative_to(root).as_posix()] = path.read_bytes()
    return entries


def _package_entries(package: Path) -> dict[str, bytes]:
    root = package / "_internal" / PACKAGE_NAME
    entries: dict[str, bytes] = {}
    for path in sorted(root.rglob("*.py"), key=lambda item: item.as_posix()):
        if "__pycache__" in path.parts:
            continue
        entries[path.relative_to(root).as_posix()] = path.read_bytes()
    return entries


def _zip_entries(archive: zipfile.ZipFile, root: str) -> dict[str, bytes]:
    prefix = f"{root}/_internal/{PACKAGE_NAME}/"
    entries: dict[str, bytes] = {}
    for name in archive.namelist():
        if not name.startswith(prefix) or not name.endswith(".py"):
            continue
        if name.endswith("/"):
            continue
        relative = name[len(prefix) :]
        if "__pycache__" in relative.split("/"):
            continue
        entries[relative] = archive.read(name)
    return entries


def _policy_violations(paths: Iterable[str]) -> list[str]:
    problems: list[str] = []
    for relative in paths:
        clean = relative.replace("\\", "/")
        if clean.endswith("/"):
            continue
        parts = [part.lower() for part in clean.split("/") if part]
        if not parts:
            continue
        name = parts[-1]
        if name in DENY_NAMES:
            problems.append(f"forbidden file: {clean}")
        suffix = Path(name).suffix.lower()
        if suffix in DENY_SUFFIXES:
            problems.append(f"forbidden game/mod file: {clean}")
        if suffix == ".exe" and name not in ALLOWED_EXES:
            problems.append(f"unexpected executable: {clean}")
        for part in parts[:-1]:
            if part in DENY_DIRS:
                problems.append(f"forbidden directory: {clean}")
                break
    return problems


def _add(checks: list[dict[str, object]], name: str, ok: bool, detail: str = "") -> None:
    checks.append({"check": name, "ok": bool(ok), "detail": detail})


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "PYTHONEXECUTABLE",
    ):
        env.pop(key, None)
    path_parts = [
        part
        for part in env.get("PATH", "").split(os.pathsep)
        if part and "python" not in part.lower()
    ]
    env["PATH"] = os.pathsep.join(path_parts)
    return env


def _run(
    command: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(
        list(command),
        cwd=str(cwd),
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        **kwargs,
    )


def check_package(
    package: str | Path,
    source_repo: str | Path,
    version: str,
    *,
    layout_only: bool,
    timeout: float,
    build_config: str | Path | None = None,
    build_staging: str | Path | None = None,
) -> dict[str, object]:
    root = Path(package).resolve()
    expected_name = f"TotalOverhaulMobile-{version}-win-x64"
    checks: list[dict[str, object]] = []

    _add(checks, "package_folder_name", root.name == expected_name, root.name)
    _add(checks, "package_folder_exists", root.is_dir(), str(root))

    files = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file()
    ) if root.is_dir() else []
    file_set = set(files)
    missing = [name for name in REQUIRED_FILES if name not in file_set]
    _add(
        checks,
        "required_files",
        not missing,
        "missing: " + ", ".join(missing) if missing else f"{len(files)} files",
    )
    missing_core = [name for name in CORE_RELATIVE if name not in file_set]
    _add(
        checks,
        "frozen_sources_present",
        not missing_core,
        "missing: " + ", ".join(missing_core) if missing_core else "core sources present",
    )
    missing_sv_ttk = [name for name in SV_TTK_RELATIVE if name not in file_set]
    _add(
        checks,
        "sv_ttk_theme_assets_present",
        not missing_sv_ttk,
        "missing: " + ", ".join(missing_sv_ttk) if missing_sv_ttk else "theme assets present",
    )
    tests_paths = [
        name
        for name in files
        if "_internal/" in name and "tests" in name.split("/")
    ]
    _add(checks, "tests_excluded", not tests_paths, ", ".join(tests_paths[:5]))

    violations = _policy_violations(files)
    _add(
        checks,
        "distribution_policy",
        not violations,
        "; ".join(sorted(set(violations))[:10]),
    )

    for name in ("tom.exe", "TotalOverhaulMobile.exe"):
        path = root / name
        _add(
            checks,
            f"executable_nonempty:{name}",
            path.is_file() and path.stat().st_size > 0,
            str(path),
        )

    source_entries = _source_entries(source_repo)
    frozen_entries = _package_entries(root)
    source_digest = _digest(source_entries)
    frozen_digest = _digest(frozen_entries)
    _add(
        checks,
        "source_digest_nonempty",
        bool(source_entries) and bool(source_digest),
        f"{len(source_entries)} source files",
    )
    _add(
        checks,
        "frozen_digest_nonempty",
        bool(frozen_entries) and bool(frozen_digest),
        f"{len(frozen_entries)} frozen files",
    )
    _add(
        checks,
        "code_digest_match",
        source_digest == frozen_digest,
        f"{source_digest} vs {frozen_digest}",
    )

    total_bytes = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
    summary: dict[str, object] = {
        "mode": "package",
        "package": str(root),
        "files": len(files),
        "bytes": total_bytes,
        "source_digest": source_digest,
        "frozen_digest": frozen_digest,
    }

    if not layout_only:
        tom = root / "tom.exe"
        try:
            completed = _run([str(tom), "--version"], cwd=root, timeout=timeout)
            reported = completed.stdout.strip()
            _add(
                checks,
                "tom_version",
                completed.returncode == 0 and reported == version,
                f"exit {completed.returncode}, output {reported!r}",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            _add(checks, "tom_version", False, str(exc))

        gui = root / "TotalOverhaulMobile.exe"
        try:
            completed = _run([str(gui), "--self-test"], cwd=root, timeout=timeout)
            _add(
                checks,
                "gui_self_test",
                completed.returncode == 0,
                f"exit {completed.returncode}",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            _add(checks, "gui_self_test", False, str(exc))

        if build_config is not None:
            command = [
                str(tom),
                "build",
                "--config",
                str(Path(build_config).resolve()),
                "--json",
            ]
            if build_staging is not None:
                command.extend(["--staging", str(Path(build_staging).resolve())])
            try:
                completed = _run(command, cwd=root, timeout=timeout * 20)
                payload = json.loads(completed.stdout) if completed.stdout.strip() else {}
                ok = (
                    completed.returncode == 0
                    and payload.get("schema") == "tom-build-result-1"
                    and payload.get("transfer_performed") is False
                    and payload.get("runtime_verified") is False
                )
                _add(
                    checks,
                    "packaged_build_only",
                    ok,
                    f"exit {completed.returncode}, schema {payload.get('schema')!r}",
                )
                summary["build_result"] = {
                    "bundle_dir": payload.get("bundle_dir"),
                    "payload_digest": payload.get("payload_digest"),
                    "files": payload.get("files"),
                    "bytes": payload.get("bytes"),
                }
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                _add(checks, "packaged_build_only", False, str(exc))

    summary["checks"] = checks
    summary["ok"] = all(bool(item["ok"]) for item in checks)
    return summary


def check_zip(
    archive_path: str | Path,
    source_repo: str | Path,
    version: str,
    *,
    timeout: float,
) -> dict[str, object]:
    path = Path(archive_path).resolve()
    expected_name = f"TotalOverhaulMobile-{version}-win-x64"
    checks: list[dict[str, object]] = []
    _add(checks, "zip_exists", path.is_file(), str(path))

    names: list[str] = []
    if path.is_file():
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if not name.endswith("/")]
            tops = {name.split("/", 1)[0] for name in archive.namelist()}
            _add(checks, "zip_single_top_folder", tops == {expected_name}, ", ".join(sorted(tops)))
            file_set = set(names)
            missing = [name for name in REQUIRED_FILES if f"{expected_name}/{name}" not in file_set]
            _add(
                checks,
                "required_files",
                not missing,
                "missing: " + ", ".join(missing) if missing else f"{len(names)} files",
            )
            missing_core = [
                name for name in CORE_RELATIVE if f"{expected_name}/{name}" not in file_set
            ]
            _add(
                checks,
                "frozen_sources_present",
                not missing_core,
                "missing: " + ", ".join(missing_core) if missing_core else "core sources present",
            )
            missing_sv_ttk = [
                name for name in SV_TTK_RELATIVE if f"{expected_name}/{name}" not in file_set
            ]
            _add(
                checks,
                "sv_ttk_theme_assets_present",
                not missing_sv_ttk,
                "missing: " + ", ".join(missing_sv_ttk) if missing_sv_ttk else "theme assets present",
            )
            tests_paths = [
                name
                for name in names
                if f"{expected_name}/_internal/" in name and "tests" in name.split("/")
            ]
            _add(checks, "tests_excluded", not tests_paths, ", ".join(tests_paths[:5]))
            violations = _policy_violations(names)
            _add(
                checks,
                "distribution_policy",
                not violations,
                "; ".join(sorted(set(violations))[:10]),
            )
            _add(
                checks,
                "no_duplicate_entries",
                len(names) == len(set(names)),
                f"{len(names)} entries",
            )

            source_entries = _source_entries(source_repo)
            frozen_entries = _zip_entries(archive, expected_name)
            source_digest = _digest(source_entries)
            frozen_digest = _digest(frozen_entries)
            _add(
                checks,
                "source_digest_nonempty",
                bool(source_entries) and bool(source_digest),
                f"{len(source_entries)} source files",
            )
            _add(
                checks,
                "frozen_digest_nonempty",
                bool(frozen_entries) and bool(frozen_digest),
                f"{len(frozen_entries)} frozen files",
            )
            _add(
                checks,
                "code_digest_match",
                source_digest == frozen_digest,
                f"{source_digest} vs {frozen_digest}",
            )
            summary = {
                "mode": "zip",
                "zip": str(path),
                "files": len(names),
                "bytes": sum(info.file_size for info in archive.infolist()),
                "source_digest": source_digest,
                "frozen_digest": frozen_digest,
            }
    else:
        summary = {
            "mode": "zip",
            "zip": str(path),
            "files": 0,
            "bytes": 0,
            "source_digest": "",
            "frozen_digest": "",
        }

    summary["checks"] = checks
    summary["ok"] = all(bool(item["ok"]) for item in checks)
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smoke.py",
        description="Smoke checks for the Total Overhaul Mobile portable package",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--package", help="extracted package folder")
    target.add_argument("--zip", help="portable package zip")
    parser.add_argument("--source", required=True, help="source repository root")
    parser.add_argument("--version", required=True, help="expected package version")
    parser.add_argument(
        "--layout-only",
        action="store_true",
        help="check layout, sources, notices, and policy without running executables",
    )
    parser.add_argument("--build-config", default=None, help="optional disposable TOML for a build")
    parser.add_argument("--build-staging", default=None, help="optional staging root for that build")
    parser.add_argument("--timeout", type=float, default=180.0, help="per-executable timeout in seconds")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.package:
            summary = check_package(
                args.package,
                args.source,
                args.version,
                layout_only=args.layout_only,
                timeout=args.timeout,
                build_config=args.build_config,
                build_staging=args.build_staging,
            )
        else:
            summary = check_zip(args.zip, args.source, args.version, timeout=args.timeout)
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        summary = {"ok": False, "checks": [], "error": str(exc)}
        if args.json:
            print(json.dumps(summary, indent=2, ensure_ascii=True, sort_keys=True))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=True, sort_keys=True))
    else:
        for item in summary["checks"]:
            state = "ok" if item["ok"] else "FAIL"
            detail = f" - {item['detail']}" if item["detail"] else ""
            print(f"[{state}] {item['check']}{detail}")
        print(f"source digest: {summary['source_digest']}")
        print(f"frozen digest: {summary['frozen_digest']}")
        print(f"ok: {summary['ok']}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
