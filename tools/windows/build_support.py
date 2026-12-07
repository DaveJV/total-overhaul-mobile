"""Deterministic checks and asset assembly for the Windows beta package.

This module is build tooling only.  It is never imported by the application at
runtime.  ``tools/windows/build.ps1`` calls it for preflight checks, the
version resource, third-party notices, and the build record.

Standard library only, so it runs under the same pinned CPython 3.13 build as
the application.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tomllib
from pathlib import Path
from typing import Any, Sequence

PACKAGE_NAME = "total_overhaul_mobile"
PREFLIGHT_SCHEMA = "tom-packaging-preflight-1"
BUILD_RECORD_SCHEMA = "tom-build-record-1"

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
_PACKAGE_VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE)
_REQUIREMENT_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9,._-]+\])?==[^\s;]+$"
)

SKELETON_FILES = (
    "pyproject.toml",
    "src/total_overhaul_mobile/__init__.py",
    "tools/windows/build.ps1",
    "tools/windows/build_support.py",
    "tools/windows/tom.spec",
    "tools/windows/requirements-build.txt",
    "tools/windows/README-FIRST.txt",
    "tools/windows/README.md",
    "tools/windows/THIRD-PARTY-NOTICES.txt",
    "tests/frozen/smoke.py",
    "tests/frozen/README.md",
)


class PackagingError(RuntimeError):
    """A build-preparation failure with a stable code for the caller."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_project_version(repo_root: str | Path) -> str:
    path = Path(repo_root) / "pyproject.toml"
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        version = data["project"]["version"]
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise PackagingError("project_version_unreadable", f"{path}: {exc}") from exc
    if not isinstance(version, str) or not version:
        raise PackagingError("project_version_unreadable", f"{path} has no string version")
    return version


def read_package_version(repo_root: str | Path) -> str:
    path = Path(repo_root) / "src" / PACKAGE_NAME / "__init__.py"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PackagingError("package_version_unreadable", f"{path}: {exc}") from exc
    match = _PACKAGE_VERSION_RE.search(text)
    if match is None:
        raise PackagingError("package_version_unreadable", f"{path} has no __version__")
    return match.group(1)


def read_cli_version(repo_root: str | Path, python_exe: str | Path) -> str:
    repo = Path(repo_root)
    env = os.environ.copy()
    src = str((repo / "src").resolve())
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = src if not existing else src + os.pathsep + existing
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        completed = subprocess.run(
            [str(python_exe), "-m", PACKAGE_NAME, "--version"],
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PackagingError("cli_version_unavailable", str(exc)) from exc
    value = completed.stdout.strip()
    if completed.returncode != 0 or not value:
        detail = completed.stderr.strip() or completed.stdout.strip() or "no output"
        raise PackagingError(
            "cli_version_unavailable",
            f"{python_exe} -m {PACKAGE_NAME} --version failed: {detail}",
        )
    return value


def version_tuple(value: str) -> tuple[int, int, int, int]:
    """Return the Windows file-version tuple for a PEP 440 beta-style version.

    The fourth field carries the pre-release number and is zero for a final
    release, for example 0.2.0b1 -> (0, 2, 0, 1).
    """

    match = _VERSION_RE.fullmatch(value)
    if match is None:
        raise PackagingError("version_invalid", f"unsupported version: {value!r}")
    major, minor, micro, pre, number = match.groups()
    return (
        int(major),
        int(minor),
        int(micro),
        int(number) if pre else 0,
    )


def package_sources(package_root: str | Path) -> list[tuple[str, str]]:
    """Return PyInstaller data tuples for every package .py source.

    The frozen package must keep ``_internal/total_overhaul_mobile/`` on disk
    with the same relative layout as the source tree so that
    ``pipeline.stages.code_digest`` sees the same files in both runs.
    """

    root = Path(package_root)
    entries: list[tuple[str, str]] = []
    for path in sorted(root.rglob("*.py"), key=lambda item: item.as_posix()):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(root)
        destination = Path(PACKAGE_NAME, *relative.parts[:-1]).as_posix()
        entries.append((str(path), destination))
    return entries


def parse_requirements(path: str | Path) -> list[str]:
    """Validate a fully pinned, hash-checked requirements file."""

    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise PackagingError("requirements_unreadable", f"{path}: {exc}") from exc

    names: list[str] = []
    pending: str | None = None
    hashes = 0

    def finish() -> None:
        nonlocal pending, hashes
        if pending is not None and hashes == 0:
            raise PackagingError(
                "requirements_unhashed",
                f"{path}: {pending} has no --hash entry",
            )
        if pending is not None:
            names.append(pending.split("==", 1)[0])
        pending = None
        hashes = 0

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "\\":
            continue
        if line.startswith("--hash="):
            if pending is None:
                raise PackagingError(
                    "requirements_invalid",
                    f"{path}: --hash without a requirement",
                )
            if not line.startswith("--hash=sha256:"):
                raise PackagingError(
                    "requirements_invalid",
                    f"{path}: only sha256 hashes are accepted",
                )
            hashes += 1
            continue
        requirement = line[:-1].rstrip() if line.endswith("\\") else line
        if not _REQUIREMENT_RE.fullmatch(requirement):
            raise PackagingError(
                "requirements_unpinned",
                f"{path}: not an exact '==' pin: {requirement!r}",
            )
        finish()
        pending = requirement
    finish()
    if not names:
        raise PackagingError("requirements_empty", f"{path}: no requirements")
    return names


def read_runtime_dependencies(repo_root: str | Path) -> list[str]:
    path = Path(repo_root) / "pyproject.toml"
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        deps = data["project"]["dependencies"]
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise PackagingError("project_dependencies_unreadable", f"{path}: {exc}") from exc
    if not isinstance(deps, list) or not all(isinstance(item, str) for item in deps):
        raise PackagingError("project_dependencies_unreadable", f"{path} has no dependency list")
    return deps


def check_spec_shape(spec_path: str | Path) -> str:
    path = Path(spec_path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PackagingError("spec_unreadable", f"{path}: {exc}") from exc
    try:
        compile(text, str(path), "exec")
    except SyntaxError as exc:
        raise PackagingError("spec_invalid", f"{path}: {exc}") from exc
    if text.count("COLLECT(") != 1:
        raise PackagingError("spec_invalid", "tom.spec must define exactly one COLLECT")
    if "console=True" not in text or "console=False" not in text:
        raise PackagingError("spec_invalid", "tom.spec must define a console and a windowed exe")
    if "upx=True" in text:
        raise PackagingError("spec_upx_enabled", "tom.spec must not enable UPX")
    if "package_sources(" not in text:
        raise PackagingError("spec_invalid", "tom.spec must add package .py sources as data")
    if "collect_data_files" not in text or "sv_ttk" not in text:
        raise PackagingError(
            "spec_invalid", "tom.spec must collect sv_ttk's theme data as PyInstaller datas"
        )
    return text


def output_is_outside_repo(repo_root: str | Path, out_path: str | Path) -> bool:
    repo = Path(repo_root).resolve()
    out = Path(out_path).resolve()
    return out != repo and repo not in out.parents


def _check(
    name: str,
    phase: str,
    ok: bool,
    *,
    code: str = "",
    detail: str = "",
) -> dict[str, Any]:
    return {
        "check": name,
        "phase": phase,
        "ok": bool(ok),
        "code": "" if ok else code,
        "detail": detail,
    }


def run_preflight(
    repo_root: str | Path,
    out_path: str | Path,
    *,
    python_exe: str | Path | None = None,
) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    out = Path(out_path).resolve()
    python = Path(python_exe) if python_exe is not None else Path(sys.executable)
    checks: list[dict[str, Any]] = []

    checks.append(
        _check(
            "output_outside_repository",
            "skeleton",
            output_is_outside_repo(repo, out),
            code="output_inside_repository",
            detail=f"build output must be outside the repository: {out}",
        )
    )

    missing = [name for name in SKELETON_FILES if not (repo / name).is_file()]
    checks.append(
        _check(
            "skeleton_files_present",
            "skeleton",
            not missing,
            code="skeleton_file_missing",
            detail="missing: " + ", ".join(missing) if missing else "all present",
        )
    )

    try:
        requirements = parse_requirements(repo / "tools" / "windows" / "requirements-build.txt")
        req_ok = True
        req_detail = f"{len(requirements)} pinned requirement(s)"
    except PackagingError as exc:
        requirements = []
        req_ok = False
        req_detail = exc.detail
    checks.append(
        _check(
            "requirements_pinned",
            "skeleton",
            req_ok,
            code="requirements_invalid",
            detail=req_detail,
        )
    )

    try:
        runtime_deps = read_runtime_dependencies(repo)
        runtime_dep_detail = ", ".join(runtime_deps) if runtime_deps else "(none)"
        runtime_dep_ok = (
            "sv-ttk==2.6.1" in runtime_deps
            and "sv-ttk" in requirements
        )
        if not runtime_dep_ok:
            runtime_dep_detail = (
                f"pyproject dependencies={runtime_deps!r}; "
                f"requirements-build.txt pinned={requirements!r}"
            )
    except PackagingError as exc:
        runtime_dep_ok = False
        runtime_dep_detail = exc.detail
    checks.append(
        _check(
            "runtime_dependency_declared",
            "skeleton",
            runtime_dep_ok,
            code="runtime_dependency_missing",
            detail=runtime_dep_detail,
        )
    )

    try:
        check_spec_shape(repo / "tools" / "windows" / "tom.spec")
        spec_ok = True
        spec_detail = "two executables, one COLLECT, sources as data, no UPX"
    except PackagingError as exc:
        spec_ok = False
        spec_detail = exc.detail
    checks.append(
        _check("spec_shape", "skeleton", spec_ok, code="spec_invalid", detail=spec_detail)
    )

    package_root = repo / "src" / PACKAGE_NAME
    sources = package_sources(package_root) if package_root.is_dir() else []
    required_sources = {
        "__init__.py",
        "cli.py",
        "pipeline/build.py",
        "pipeline/stages.py",
    }
    seen = {
        Path(source).relative_to(package_root).as_posix() for source, _ in sources
    }
    sources_ok = required_sources.issubset(seen)
    checks.append(
        _check(
            "package_sources",
            "skeleton",
            sources_ok,
            code="package_sources_incomplete",
            detail=f"{len(sources)} source file(s); required core modules present",
        )
    )

    versions: dict[str, str | None] = {"project": None, "package": None, "tom": None}
    version_errors: list[str] = []
    readers = (
        ("project", lambda: read_project_version(repo)),
        ("package", lambda: read_package_version(repo)),
        ("tom", lambda: read_cli_version(repo, python)),
    )
    for label, reader in readers:
        try:
            versions[label] = reader()
        except PackagingError as exc:
            version_errors.append(f"{label}: {exc.detail}")
    version_values = list(versions.values())
    versions_agree = (
        all(value is not None for value in version_values)
        and len(set(version_values)) == 1
    )
    checks.append(
        _check(
            "version_agreement",
            "final",
            versions_agree,
            code="version_mismatch",
            detail=(
                "; ".join(version_errors)
                if version_errors
                else ", ".join(f"{key}={value}" for key, value in versions.items())
            ),
        )
    )

    gui_entry = repo / "src" / PACKAGE_NAME / "gui" / "app.py"
    checks.append(
        _check(
            "gui_entry_present",
            "final",
            gui_entry.is_file(),
            code="gui_entry_missing",
            detail=str(gui_entry),
        )
    )

    license_path = repo / "LICENSE"
    checks.append(
        _check(
            "project_license_present",
            "final",
            license_path.is_file() and license_path.stat().st_size > 0,
            code="license_missing",
            detail=f"{license_path} (owner decision D5)",
        )
    )

    runtime_ok = (
        platform.python_implementation() == "CPython"
        and sys.version_info[:2] == (3, 13)
        and platform.architecture()[0] == "64bit"
    )
    checks.append(
        _check(
            "python_313_x64",
            "final",
            runtime_ok,
            code="python_unsupported",
            detail=(
                f"{platform.python_implementation()} {platform.python_version()} "
                f"{platform.architecture()[0]} via {python}"
            ),
        )
    )

    skeleton_ok = all(item["ok"] for item in checks if item["phase"] == "skeleton")
    final_ok = all(item["ok"] for item in checks if item["phase"] == "final")
    return {
        "schema": PREFLIGHT_SCHEMA,
        "repo_root": str(repo),
        "out": str(out),
        "python": str(python),
        "versions": versions,
        "checks": checks,
        "skeleton_ok": skeleton_ok,
        "final_ok": final_ok,
        "ok": skeleton_ok and final_ok,
    }


def make_version_info(
    version: str,
    description: str,
    original_filename: str,
    out_path: str | Path,
    *,
    internal_name: str | None = None,
    product_name: str = "Total Overhaul Mobile",
) -> Path:
    numbers = version_tuple(version)
    internal = internal_name or Path(original_filename).stem
    escaped_description = description.replace("'", "''")
    escaped_original = original_filename.replace("'", "''")
    escaped_internal = internal.replace("'", "''")
    text = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={numbers!r},
    prodvers={numbers!r},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [StringStruct('FileDescription', '{escaped_description}'),
         StringStruct('FileVersion', '{version}'),
         StringStruct('InternalName', '{escaped_internal}'),
         StringStruct('OriginalFilename', '{escaped_original}'),
         StringStruct('ProductName', '{product_name}'),
         StringStruct('ProductVersion', '{version}')])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    try:
        compile(text, str(out_path), "exec")
    except SyntaxError as exc:
        raise PackagingError("version_info_invalid", str(exc)) from exc
    destination = Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8", newline="\n")
    return destination


def _license_candidates(
    base_prefix: Path, purelib: Path
) -> dict[str, list[Path]]:
    python_licenses = [base_prefix / "LICENSE.txt", base_prefix / "LICENSE"]
    tcl_licenses = sorted(
        base_prefix.glob("tcl/**/license.terms"),
        key=lambda item: ("demos" in item.parts, len(item.parts), item.as_posix()),
    )
    pyinstaller_licenses = sorted(
        list(purelib.glob("pyinstaller-*.dist-info/licenses/COPYING.txt"))
        + list(purelib.glob("PyInstaller/**/COPYING.txt")),
        key=lambda item: item.as_posix(),
    )
    sv_ttk_licenses = sorted(
        (
            item
            for item in (
                list(purelib.glob("sv_ttk-*.dist-info/licenses/LICENSE"))
                + list(purelib.glob("sv_ttk-*.dist-info/LICENSE*"))
            )
            if item.is_file()
        ),
        key=lambda item: item.as_posix(),
    )
    return {
        "Python-LICENSE.txt": [item for item in python_licenses if item.is_file()],
        "Tcl-Tk-license.terms": tcl_licenses,
        "PyInstaller-COPYING.txt": pyinstaller_licenses,
        "sv_ttk-LICENSE.txt": sv_ttk_licenses,
    }


def copy_notices(
    out_dir: str | Path,
    *,
    base_prefix: str | Path | None = None,
    purelib: str | Path | None = None,
    template: str | Path | None = None,
) -> list[dict[str, Any]]:
    base = Path(base_prefix) if base_prefix is not None else Path(sys.base_prefix)
    packages = (
        Path(purelib)
        if purelib is not None
        else Path(sysconfig.get_paths()["purelib"])
    )
    index = (
        Path(template)
        if template is not None
        else Path(__file__).with_name("THIRD-PARTY-NOTICES.txt")
    )
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)

    candidates = _license_candidates(base, packages)
    required_markers = {
        "Python-LICENSE.txt": "PYTHON SOFTWARE FOUNDATION LICENSE",
        "Tcl-Tk-license.terms": "Regents of the University of California",
        "PyInstaller-COPYING.txt": "Bootloader Exception",
        "sv_ttk-LICENSE.txt": "Permission is hereby granted, free of charge",
    }
    copied: list[dict[str, Any]] = []
    for output_name, paths in candidates.items():
        unique: dict[str, Path] = {}
        for path in paths:
            unique.setdefault(_sha256(path), path)
        if not unique:
            raise PackagingError(
                "notice_missing",
                f"no license source found for {output_name} under {base} or {packages}",
            )
        source = next(iter(unique.values()))
        target = destination / output_name
        shutil.copyfile(source, target)
        marker = required_markers.get(output_name)
        if marker is not None:
            text = target.read_text(encoding="utf-8", errors="replace")
            normalized = " ".join(text.split())
            if marker.lower() not in normalized.lower():
                raise PackagingError(
                    "notice_invalid",
                    f"{source} does not contain the expected text {marker!r}",
                )
        copied.append(
            {
                "file": output_name,
                "source": str(source),
                "sha256": _sha256(target),
                "bytes": target.stat().st_size,
            }
        )

    if not index.is_file():
        raise PackagingError("notice_template_missing", str(index))
    shutil.copyfile(index, destination / "THIRD-PARTY-NOTICES.txt")
    copied.append(
        {
            "file": "THIRD-PARTY-NOTICES.txt",
            "source": str(index),
            "sha256": _sha256(destination / "THIRD-PARTY-NOTICES.txt"),
            "bytes": (destination / "THIRD-PARTY-NOTICES.txt").stat().st_size,
        }
    )
    return copied


def _source_code_digest(repo_root: Path) -> str:
    digest = _code_digest_function(repo_root)
    return digest(repo_root / "src" / PACKAGE_NAME)


def _frozen_code_digest(dist: Path) -> str:
    digest = _code_digest_function(Path(__file__).resolve().parents[2])
    return digest(dist / "_internal" / PACKAGE_NAME)


def _code_digest_function(repo_root: Path):
    src = str((repo_root / "src").resolve())
    sys.path.insert(0, src)
    try:
        from total_overhaul_mobile.pipeline.stages import code_digest  # noqa: PLC0415

        return code_digest
    except Exception as exc:  # pragma: no cover - exercised only on a broken tree
        raise PackagingError("code_digest_unavailable", str(exc)) from exc
    finally:
        sys.path.pop(0)


def _git_commit(repo_root: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = completed.stdout.strip()
    return value if completed.returncode == 0 and value else None


def write_build_record(
    repo_root: str | Path,
    out_dir: str | Path,
    dist_dir: str | Path,
    zip_path: str | Path,
    *,
    python_version: str,
    pyinstaller_version: str,
) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    out = Path(out_dir).resolve()
    dist = Path(dist_dir).resolve()
    archive = Path(zip_path).resolve()

    frozen_root = dist / "_internal" / PACKAGE_NAME
    if not frozen_root.is_dir():
        raise PackagingError("frozen_sources_missing", str(frozen_root))
    source_digest = _source_code_digest(repo)
    frozen_digest = _frozen_code_digest(dist)
    if not source_digest or source_digest != frozen_digest:
        raise PackagingError(
            "code_digest_mismatch",
            f"source {source_digest or '(empty)'} != frozen {frozen_digest or '(empty)'}",
        )

    rows: list[tuple[str, Path]] = []
    total_bytes = 0
    for path in sorted(dist.rglob("*"), key=lambda item: item.as_posix()):
        if not path.is_file():
            continue
        relative = path.relative_to(dist).as_posix()
        rows.append((relative, path))
        total_bytes += path.stat().st_size

    notices = []
    for path in sorted((dist / "notices").glob("*"), key=lambda item: item.name):
        if path.is_file():
            notices.append(
                {
                    "file": path.name,
                    "sha256": _sha256(path),
                    "bytes": path.stat().st_size,
                }
            )

    record = {
        "schema": BUILD_RECORD_SCHEMA,
        "version": read_project_version(repo),
        "python": python_version,
        "pyinstaller": pyinstaller_version,
        "git_commit": _git_commit(repo),
        "source_code_digest": source_digest,
        "frozen_code_digest": frozen_digest,
        "code_digest_match": source_digest == frozen_digest,
        "package_folder": dist.name,
        "files": len(rows),
        "bytes": total_bytes,
        "notices": notices,
        "zip": {
            "name": archive.name,
            "sha256": _sha256(archive),
            "bytes": archive.stat().st_size,
        },
    }
    out.mkdir(parents=True, exist_ok=True)
    record_path = out / "build-record.json"
    record_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    sums = [f"{_sha256(path)}  {dist.name}/{relative}" for relative, path in rows]
    sums.append(f"{record['zip']['sha256']}  {archive.name}")
    (out / "SHA256SUMS.txt").write_text(
        "\n".join(sums) + "\n", encoding="utf-8", newline="\n"
    )
    return record


def python_info() -> dict[str, Any]:
    return {
        "implementation": platform.python_implementation(),
        "version": platform.python_version(),
        "major": sys.version_info.major,
        "minor": sys.version_info.minor,
        "micro": sys.version_info.micro,
        "bits": platform.architecture()[0],
        "executable": sys.executable,
    }


def _print(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=True, sort_keys=True))
        return
    for item in payload.get("checks", []):
        state = "ok" if item["ok"] else "FAIL"
        detail = f" - {item['detail']}" if item["detail"] else ""
        print(f"[{state}] {item['phase']}: {item['check']}{detail}")
    if "skeleton_ok" in payload:
        print(f"skeleton_ok: {payload['skeleton_ok']}")
        print(f"final_ok: {payload['final_ok']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_support.py",
        description="Total Overhaul Mobile Windows package build support",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    preflight = sub.add_parser("preflight", help="check repository and output preconditions")
    preflight.add_argument("--repo-root", required=True)
    preflight.add_argument("--out", required=True)
    preflight.add_argument("--python", dest="python_exe", default=None)
    preflight.add_argument(
        "--require-final",
        action="store_true",
        help="fail unless the final release gates also pass",
    )
    preflight.add_argument("--json", action="store_true")

    info = sub.add_parser("python-info", help="print the interpreter identity")
    info.add_argument("--json", action="store_true")

    version_info = sub.add_parser("version-info", help="write a PyInstaller version resource")
    version_info.add_argument("--version", required=True)
    version_info.add_argument("--description", required=True)
    version_info.add_argument("--original-filename", required=True)
    version_info.add_argument("--internal-name", default=None)
    version_info.add_argument("--out", required=True)
    version_info.add_argument("--json", action="store_true")

    notices = sub.add_parser("notices", help="copy third-party license texts")
    notices.add_argument("--out", required=True)
    notices.add_argument("--base-prefix", default=None)
    notices.add_argument("--purelib", default=None)
    notices.add_argument("--template", default=None)
    notices.add_argument("--json", action="store_true")

    record = sub.add_parser("record", help="write build-record.json and SHA256SUMS.txt")
    record.add_argument("--repo-root", required=True)
    record.add_argument("--out", required=True)
    record.add_argument("--dist", required=True)
    record.add_argument("--zip", dest="zip_path", required=True)
    record.add_argument("--python-version", required=True)
    record.add_argument("--pyinstaller-version", required=True)
    record.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "preflight":
            report = run_preflight(
                args.repo_root,
                args.out,
                python_exe=args.python_exe,
            )
            _print(report, args.json)
            if args.require_final:
                return 0 if report["ok"] else 1
            return 0 if report["skeleton_ok"] else 1
        if args.command == "python-info":
            payload = python_info()
            print(json.dumps(payload, indent=2, sort_keys=True))
            return 0
        if args.command == "version-info":
            path = make_version_info(
                args.version,
                args.description,
                args.original_filename,
                args.out,
                internal_name=args.internal_name,
            )
            payload = {
                "ok": True,
                "path": str(path),
                "sha256": _sha256(path),
                "bytes": path.stat().st_size,
            }
            _print(payload, args.json)
            return 0
        if args.command == "notices":
            copied = copy_notices(
                args.out,
                base_prefix=args.base_prefix,
                purelib=args.purelib,
                template=args.template,
            )
            payload = {"ok": True, "notices": copied}
            _print(payload, args.json)
            return 0
        if args.command == "record":
            record = write_build_record(
                args.repo_root,
                args.out,
                args.dist,
                args.zip_path,
                python_version=args.python_version,
                pyinstaller_version=args.pyinstaller_version,
            )
            _print(record, args.json)
            return 0
    except PackagingError as exc:
        payload = {"ok": False, "code": exc.code, "detail": exc.detail}
        if getattr(args, "json", False):
            print(json.dumps(payload, indent=2, ensure_ascii=True, sort_keys=True))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
