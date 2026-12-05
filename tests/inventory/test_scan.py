from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.inventory import scan


class ScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_missing_and_duplicate_dirs(self) -> None:
        (self.root / "a").mkdir()
        paths = [str(self.root / "a"), str(self.root / "a") + os_sep(), str(self.root / "missing")]
        existing, missing = scan.resolve_existing_dirs(paths)
        unique, duplicates = scan.dedupe_dirs(existing)
        self.assertEqual(len(existing), 2)
        self.assertEqual(len(missing), 1)
        self.assertEqual(len(unique), 1)
        self.assertEqual(len(duplicates), 1)

    def test_archive_resolution_prefers_later_dir_and_is_ascii_ci(self) -> None:
        first = self.root / "first"
        second = self.root / "second"
        first.mkdir()
        second.mkdir()
        (first / "morrowind.bsa").write_bytes(b"x")
        (second / "Morrowind.BSA").write_bytes(b"y")
        resolved = scan.resolve_archive("MORROWIND.bsa", [str(first), str(second)])
        self.assertEqual(Path(resolved).parent, second)

    def test_scan_returns_relative_paths_and_sizes(self) -> None:
        (self.root / "sub").mkdir()
        (self.root / "sub" / "A.DDS").write_bytes(b"12345")
        (self.root / "b.nif").write_bytes(b"12")
        result = scan.scan_directory(str(self.root))
        mapping = {relative: size for relative, size, _ in result.files}
        self.assertEqual(mapping["sub/A.DDS"], 5)
        self.assertEqual(mapping["b.nif"], 2)

    def test_symlink_is_reported(self) -> None:
        target = self.root / "target"
        target.mkdir()
        (target / "a.dds").write_bytes(b"1")
        link = self.root / "link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not permitted")
        result = scan.scan_directory(str(self.root))
        kinds = {issue.kind for issue in result.issues}
        self.assertIn("symlink", kinds)
        relative = {path for path, _, _ in result.files}
        self.assertIn("link/a.dds", relative)


def os_sep() -> str:
    import os

    return os.sep


if __name__ == "__main__":
    unittest.main()
