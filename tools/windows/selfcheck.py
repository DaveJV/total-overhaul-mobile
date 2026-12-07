#!/usr/bin/env python3
"""Focused checks for the Windows packaging skeleton.

Run from the repository root:

    python tools/windows/selfcheck.py

These checks exercise the build-support logic and the frozen smoke checks with
synthetic temporary trees.  They do not install PyInstaller, build an
executable, touch real game data, or contact a device.
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parents[1]
SMOKE_PATH = REPO_ROOT / "tests" / "frozen" / "smoke.py"
sys.path.insert(0, str(TOOLS_DIR))

import build_support  # noqa: E402


def load_smoke():
    spec = importlib.util.spec_from_file_location("tom_frozen_smoke", SMOKE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SMOKE_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = load_smoke()
VERSION = "0.2.0b1"


class VersionTests(unittest.TestCase):
    def test_version_tuple(self):
        self.assertEqual(build_support.version_tuple("0.2.0b1"), (0, 2, 0, 1))
        self.assertEqual(build_support.version_tuple("1.2.3"), (1, 2, 3, 0))
        with self.assertRaises(build_support.PackagingError):
            build_support.version_tuple("0.2")

    def test_version_resource(self):
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "version.txt"
            build_support.make_version_info(
                VERSION,
                "Total Overhaul Mobile command line",
                "tom.exe",
                target,
                internal_name="tom",
            )
            text = target.read_text(encoding="utf-8")
            compile(text, str(target), "exec")
            self.assertIn("filevers=(0, 2, 0, 1)", text)
            self.assertIn("StringStruct('FileVersion', '0.2.0b1')", text)
            self.assertIn("OriginalFilename', 'tom.exe'", text)
            self.assertNotIn("LegalCopyright", text)
            self.assertNotIn("CompanyName", text)


class RequirementsTests(unittest.TestCase):
    def test_real_requirements_are_pinned_and_hashed(self):
        names = build_support.parse_requirements(
            TOOLS_DIR / "requirements-build.txt"
        )
        self.assertIn("pyinstaller", names)
        self.assertIn("pyinstaller-hooks-contrib", names)
        self.assertIn("sv-ttk", names)
        self.assertEqual(len(names), 8)

    def test_unpinned_requirement_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "requirements.txt"
            path.write_text("requests>=2\n", encoding="utf-8")
            with self.assertRaises(build_support.PackagingError) as caught:
                build_support.parse_requirements(path)
            self.assertEqual(caught.exception.code, "requirements_unpinned")

    def test_missing_hash_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "requirements.txt"
            path.write_text("pyinstaller==6.22.3\n", encoding="utf-8")
            with self.assertRaises(build_support.PackagingError) as caught:
                build_support.parse_requirements(path)
            self.assertEqual(caught.exception.code, "requirements_unhashed")


class SpecAndSourceTests(unittest.TestCase):
    def test_spec_shape(self):
        text = build_support.check_spec_shape(TOOLS_DIR / "tom.spec")
        self.assertEqual(text.count("COLLECT("), 1)
        self.assertIn("console=True", text)
        self.assertIn("console=False", text)
        self.assertNotIn("upx=True", text)
        self.assertIn("collect_data_files", text)
        self.assertIn("sv_ttk", text)

    def test_spec_shape_rejects_missing_sv_ttk_collection(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "tom.spec"
            path.write_text(
                "datas = package_sources(x)\nCOLLECT(a, console=True, console=False)\n",
                encoding="utf-8",
            )
            with self.assertRaises(build_support.PackagingError) as caught:
                build_support.check_spec_shape(path)
            self.assertEqual(caught.exception.code, "spec_invalid")

    def test_package_sources_layout(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw) / "total_overhaul_mobile"
            (root / "pipeline").mkdir(parents=True)
            (root / "gui").mkdir()
            (root / "__pycache__").mkdir()
            (root / "__init__.py").write_text("", encoding="utf-8")
            (root / "pipeline" / "build.py").write_text("", encoding="utf-8")
            (root / "gui" / "app.py").write_text("", encoding="utf-8")
            (root / "__pycache__" / "junk.py").write_text("", encoding="utf-8")
            entries = build_support.package_sources(root)
            destinations = {Path(source).name: destination for source, destination in entries}
            self.assertEqual(destinations["build.py"], "total_overhaul_mobile/pipeline")
            self.assertEqual(destinations["app.py"], "total_overhaul_mobile/gui")
            self.assertEqual(destinations["__init__.py"], "total_overhaul_mobile")
            self.assertEqual(len(entries), 3)


class PreflightTests(unittest.TestCase):
    def test_output_outside_repo(self):
        with tempfile.TemporaryDirectory() as raw:
            outside = Path(raw) / "out"
            self.assertTrue(build_support.output_is_outside_repo(REPO_ROOT, outside))
            self.assertFalse(
                build_support.output_is_outside_repo(REPO_ROOT, REPO_ROOT / "dist")
            )

    def test_real_repo_skeleton_passes(self):
        with tempfile.TemporaryDirectory() as raw:
            report = build_support.run_preflight(REPO_ROOT, Path(raw) / "out")
            self.assertTrue(report["skeleton_ok"], json.dumps(report, indent=2))
            checks = {item["check"]: item for item in report["checks"]}
            self.assertIn("version_agreement", checks)
            self.assertIn("gui_entry_present", checks)
            self.assertIn("project_license_present", checks)
            self.assertIn("runtime_dependency_declared", checks)
            self.assertTrue(checks["runtime_dependency_declared"]["ok"], checks["runtime_dependency_declared"])
            self.assertEqual(report["ok"], report["skeleton_ok"] and report["final_ok"])

    def test_runtime_dependency_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            shutil.copytree(REPO_ROOT, root / "repo", ignore=shutil.ignore_patterns(".git"))
            pyproject = root / "repo" / "pyproject.toml"
            text = pyproject.read_text(encoding="utf-8")
            pyproject.write_text(text.replace('dependencies = ["sv-ttk==2.6.1"]', "dependencies = []"), encoding="utf-8")
            report = build_support.run_preflight(root / "repo", root / "out")
            checks = {item["check"]: item for item in report["checks"]}
            self.assertFalse(checks["runtime_dependency_declared"]["ok"])
            self.assertEqual(checks["runtime_dependency_declared"]["code"], "runtime_dependency_missing")

    def test_output_inside_repo_fails(self):
        report = build_support.run_preflight(REPO_ROOT, REPO_ROOT / "dist")
        self.assertFalse(report["skeleton_ok"])
        codes = {item["code"] for item in report["checks"] if not item["ok"]}
        self.assertIn("output_inside_repository", codes)


class NoticeTests(unittest.TestCase):
    def _fixture(self, base: Path, purelib: Path) -> None:
        base.mkdir(parents=True)
        (base / "LICENSE.txt").write_text(
            "PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2\n", encoding="utf-8"
        )
        tcl = base / "tcl" / "tk8.6"
        tcl.mkdir(parents=True)
        (tcl / "license.terms").write_text(
            "This software is copyrighted by the Regents of the University of California\n",
            encoding="utf-8",
        )
        dist_info = purelib / "pyinstaller-6.22.3.dist-info" / "licenses"
        dist_info.mkdir(parents=True)
        (dist_info / "COPYING.txt").write_text(
            "PyInstaller terms\nBootloader Exception\n", encoding="utf-8"
        )
        sv_ttk_dist_info = purelib / "sv_ttk-2.6.1.dist-info" / "licenses"
        sv_ttk_dist_info.mkdir(parents=True)
        (sv_ttk_dist_info / "LICENSE").write_text(
            "MIT License\n\nPermission is hereby granted, free of charge, ...\n",
            encoding="utf-8",
        )

    def test_notices_copied_from_real_looking_sources(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            base = root / "base"
            purelib = root / "site-packages"
            self._fixture(base, purelib)
            out = root / "notices"
            copied = build_support.copy_notices(
                out,
                base_prefix=base,
                purelib=purelib,
                template=TOOLS_DIR / "THIRD-PARTY-NOTICES.txt",
            )
            names = {item["file"] for item in copied}
            self.assertEqual(
                names,
                {
                    "Python-LICENSE.txt",
                    "Tcl-Tk-license.terms",
                    "PyInstaller-COPYING.txt",
                    "sv_ttk-LICENSE.txt",
                    "THIRD-PARTY-NOTICES.txt",
                },
            )
            for name in names:
                self.assertGreater((out / name).stat().st_size, 0)

    def test_missing_pyinstaller_notice_fails_closed(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            base = root / "base"
            purelib = root / "site-packages"
            self._fixture(base, purelib)
            (purelib / "pyinstaller-6.22.3.dist-info" / "licenses" / "COPYING.txt").unlink()
            with self.assertRaises(build_support.PackagingError) as caught:
                build_support.copy_notices(
                    root / "notices",
                    base_prefix=base,
                    purelib=purelib,
                    template=TOOLS_DIR / "THIRD-PARTY-NOTICES.txt",
                )
            self.assertEqual(caught.exception.code, "notice_missing")

    def test_missing_sv_ttk_notice_fails_closed(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            base = root / "base"
            purelib = root / "site-packages"
            self._fixture(base, purelib)
            shutil.rmtree(purelib / "sv_ttk-2.6.1.dist-info")
            with self.assertRaises(build_support.PackagingError) as caught:
                build_support.copy_notices(
                    root / "notices",
                    base_prefix=base,
                    purelib=purelib,
                    template=TOOLS_DIR / "THIRD-PARTY-NOTICES.txt",
                )
            self.assertEqual(caught.exception.code, "notice_missing")

    def test_pyinstaller_notice_without_exception_fails_closed(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            base = root / "base"
            purelib = root / "site-packages"
            self._fixture(base, purelib)
            (purelib / "pyinstaller-6.22.3.dist-info" / "licenses" / "COPYING.txt").write_text(
                "PyInstaller terms only\n", encoding="utf-8"
            )
            with self.assertRaises(build_support.PackagingError) as caught:
                build_support.copy_notices(
                    root / "notices",
                    base_prefix=base,
                    purelib=purelib,
                    template=TOOLS_DIR / "THIRD-PARTY-NOTICES.txt",
                )
            self.assertEqual(caught.exception.code, "notice_invalid")


class SmokeFixtureTests(unittest.TestCase):
    def _build_fixture(self, root: Path) -> Path:
        package = root / f"TotalOverhaulMobile-{VERSION}-win-x64"
        (package / "_internal").mkdir(parents=True)
        shutil.copytree(
            REPO_ROOT / "src" / "total_overhaul_mobile",
            package / "_internal" / "total_overhaul_mobile",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        for name in ("tom.exe", "TotalOverhaulMobile.exe"):
            (package / name).write_bytes(b"MZ")
        (package / "README-FIRST.txt").write_text("read me\n", encoding="utf-8")
        (package / "LICENSE.txt").write_text("license\n", encoding="utf-8")
        notices = package / "notices"
        notices.mkdir()
        for name in (
            "THIRD-PARTY-NOTICES.txt",
            "Python-LICENSE.txt",
            "Tcl-Tk-license.terms",
            "PyInstaller-COPYING.txt",
            "sv_ttk-LICENSE.txt",
        ):
            (notices / name).write_text("notice\n", encoding="utf-8")
        sv_ttk = package / "_internal" / "sv_ttk" / "theme"
        sv_ttk.mkdir(parents=True)
        (package / "_internal" / "sv_ttk" / "sv.tcl").write_text("", encoding="utf-8")
        for name in ("dark.tcl", "light.tcl", "spritesheet_dark.png", "spritesheet_light.png"):
            (sv_ttk / name).write_bytes(b"")
        return package

    def test_layout_and_digest_pass(self):
        with tempfile.TemporaryDirectory() as raw:
            package = self._build_fixture(Path(raw))
            summary = smoke.check_package(
                package,
                REPO_ROOT,
                VERSION,
                layout_only=True,
                timeout=10,
            )
            self.assertTrue(summary["ok"], json.dumps(summary, indent=2))
            self.assertEqual(summary["source_digest"], summary["frozen_digest"])
            self.assertNotEqual(summary["source_digest"], "")

    def test_policy_rejects_bundled_adb(self):
        with tempfile.TemporaryDirectory() as raw:
            package = self._build_fixture(Path(raw))
            (package / "adb.exe").write_bytes(b"MZ")
            summary = smoke.check_package(
                package,
                REPO_ROOT,
                VERSION,
                layout_only=True,
                timeout=10,
            )
            self.assertFalse(summary["ok"])
            failed = {item["check"] for item in summary["checks"] if not item["ok"]}
            self.assertIn("distribution_policy", failed)

    def test_tests_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            package = self._build_fixture(Path(raw))
            target = package / "_internal" / "tests"
            target.mkdir()
            (target / "test_x.py").write_text("", encoding="utf-8")
            summary = smoke.check_package(
                package,
                REPO_ROOT,
                VERSION,
                layout_only=True,
                timeout=10,
            )
            failed = {item["check"] for item in summary["checks"] if not item["ok"]}
            self.assertIn("tests_excluded", failed)

    def test_missing_frozen_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            package = self._build_fixture(Path(raw))
            (package / "_internal" / "total_overhaul_mobile" / "pipeline" / "build.py").unlink()
            summary = smoke.check_package(
                package,
                REPO_ROOT,
                VERSION,
                layout_only=True,
                timeout=10,
            )
            failed = {item["check"] for item in summary["checks"] if not item["ok"]}
            self.assertIn("frozen_sources_present", failed)
            self.assertIn("code_digest_match", failed)

    def test_missing_sv_ttk_theme_asset_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            package = self._build_fixture(Path(raw))
            (package / "_internal" / "sv_ttk" / "theme" / "dark.tcl").unlink()
            summary = smoke.check_package(
                package,
                REPO_ROOT,
                VERSION,
                layout_only=True,
                timeout=10,
            )
            self.assertFalse(summary["ok"])
            failed = {item["check"] for item in summary["checks"] if not item["ok"]}
            self.assertIn("sv_ttk_theme_assets_present", failed)

    def test_zip_checks_pass_and_match_digest(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            package = self._build_fixture(root)
            archive = root / f"{package.name}.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
                for path in sorted(package.rglob("*")):
                    if path.is_file():
                        handle.write(path, path.relative_to(root).as_posix())
            summary = smoke.check_zip(archive, REPO_ROOT, VERSION, timeout=10)
            self.assertTrue(summary["ok"], json.dumps(summary, indent=2))
            self.assertEqual(summary["source_digest"], summary["frozen_digest"])

    def test_zip_policy_rejects_extra_executable(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            package = self._build_fixture(root)
            (package / "texconv.exe").write_bytes(b"MZ")
            archive = root / f"{package.name}.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
                for path in sorted(package.rglob("*")):
                    if path.is_file():
                        handle.write(path, path.relative_to(root).as_posix())
            summary = smoke.check_zip(archive, REPO_ROOT, VERSION, timeout=10)
            self.assertFalse(summary["ok"])
            failed = {item["check"] for item in summary["checks"] if not item["ok"]}
            self.assertIn("distribution_policy", failed)

    def test_smoke_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as raw:
            package = self._build_fixture(Path(raw))
            output = io.StringIO()
            with redirect_stdout(output):
                code = smoke.main(
                    [
                        "--package",
                        str(package),
                        "--source",
                        str(REPO_ROOT),
                        "--version",
                        VERSION,
                        "--layout-only",
                        "--json",
                    ]
                )
            self.assertEqual(code, 0, output.getvalue())
            self.assertTrue(json.loads(output.getvalue())["ok"])

            (package / "adb.exe").write_bytes(b"MZ")
            output = io.StringIO()
            with redirect_stdout(output):
                code = smoke.main(
                    [
                        "--package",
                        str(package),
                        "--source",
                        str(REPO_ROOT),
                        "--version",
                        VERSION,
                        "--layout-only",
                        "--json",
                    ]
                )
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(output.getvalue())["ok"])


class BuildRecordTests(unittest.TestCase):
    def test_record_matches_digests(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            package = SmokeFixtureTests()._build_fixture(root)
            archive = root / f"{package.name}.zip"
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
                for path in sorted(package.rglob("*")):
                    if path.is_file():
                        handle.write(path, path.relative_to(root).as_posix())
            out = root / "out"
            record = build_support.write_build_record(
                REPO_ROOT,
                out,
                package,
                archive,
                python_version="3.13.17",
                pyinstaller_version="6.22.3",
            )
            self.assertTrue(record["code_digest_match"])
            self.assertEqual(record["source_code_digest"], record["frozen_code_digest"])
            self.assertTrue((out / "build-record.json").is_file())
            sums = (out / "SHA256SUMS.txt").read_text(encoding="utf-8")
            self.assertIn(archive.name, sums)

    def test_record_requires_frozen_sources(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            package = root / "package"
            package.mkdir()
            archive = root / "package.zip"
            archive.write_bytes(b"PK")
            with self.assertRaises(build_support.PackagingError) as caught:
                build_support.write_build_record(
                    REPO_ROOT,
                    root / "out",
                    package,
                    archive,
                    python_version="3.13.17",
                    pyinstaller_version="6.22.3",
                )
            self.assertEqual(caught.exception.code, "frozen_sources_missing")


if __name__ == "__main__":
    unittest.main(verbosity=2)
