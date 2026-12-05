"""Synthetic profiles for mobile-config tests.

No game, mod or phone data is used.  Directories and tiny placeholder files
are created below a temporary directory.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from total_overhaul_mobile.mobile_config.profile import GIB, SourceProfile


def write_text(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class SyntheticProfile:
    def __init__(self, root: Path, *, payload_gib: float = 45.0) -> None:
        self.root = root
        self.install = root / "install"
        self.engine_vfs = self.install / "resources" / "vfs"
        self.vfs_mw = self.install / "resources" / "vfs-mw"
        self.game = root / "game"
        self.mod_a = root / "mod_a"
        self.mod_b = root / "mod_b"
        for directory in (
            self.engine_vfs,
            self.vfs_mw,
            self.game,
            self.mod_a,
            self.mod_b,
        ):
            directory.mkdir(parents=True, exist_ok=True)

        write_text(self.game / "Morrowind.esm", "M" * 8)
        write_text(self.game / "Morrowind.bsa", "B" * 16)
        write_text(self.mod_a / "Small.esp", "S" * 5)
        write_text(self.mod_a / "grass.esp", "G" * 4)
        write_text(self.mod_b / "Plugin.esp", "P" * 6)

        self.profile = SourceProfile(
            data_dirs=[
                str(self.engine_vfs),
                str(self.vfs_mw),
                str(self.game),
                str(self.mod_a),
                str(self.mod_b),
            ],
            fallback_archives=["Morrowind.bsa"],
            content=["Morrowind.esm", "Small.esp", "Plugin.esp"],
            groundcover=["grass.esp"],
            encoding="win1252",
            engine_vfs_dir=str(self.engine_vfs),
            resources=str(self.install / "resources"),
            budget={
                "effective_payload_bytes": int(payload_gib * GIB),
                "free_space_bytes": 900 * GIB,
            },
        )


def make_profile(root: Path, *, payload_gib: float = 45.0) -> SyntheticProfile:
    return SyntheticProfile(root, payload_gib=payload_gib)


def temp_root(prefix: str = "t3mc-test-") -> tuple[tempfile.TemporaryDirectory, Path]:
    temp = tempfile.TemporaryDirectory(prefix=prefix)
    return temp, Path(temp.name)


TARGET_ROOT = "/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW"
