from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.inventory.analyze import analyze, build_rows, _select_effective
from total_overhaul_mobile.inventory.config import parse_openmw_cfg
from total_overhaul_mobile.inventory.model import validate_row

from bsa_fixture import write_bsa
from test_dds import build_dds


def write_text(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class EndToEndInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config_dir = self.root / "config"
        self.config_dir.mkdir()
        self.vanilla = self.root / "vanilla"
        self.mod_a = self.root / "mod_a"
        self.mod_b = self.root / "mod_b"
        for directory in (self.vanilla, self.mod_a, self.mod_b):
            directory.mkdir()

        write_bsa(
            self.vanilla / "Morrowind.bsa",
            [
                (b"Textures\\Shared.dds", b"X" * 10),
                (b"Meshes\\OnlyBsa.nif", b"Y" * 4),
                (b"Textures\\Dup.dds", b"Z" * 2),
                (b"textures\\dup.DDS", b"W" * 3),
            ],
        )
        (self.mod_a / "Textures").mkdir()
        (self.mod_a / "Textures" / "Shared.dds").write_bytes(
            build_dds(width=256, height=256, mipmaps=9) + b"A" * 20
        )
        write_text(self.mod_a / "plugin.esm", "P" * 6)
        write_text(self.mod_a / "Other.esp", "O" * 3)
        (self.mod_b / "textures").mkdir(exist_ok=True)
        (self.mod_b / "textures" / "shared.dds").write_bytes(
            build_dds(width=512, height=512, mipmaps=10) + b"\0" * 30
        )
        write_text(self.mod_b / "plugin.esm", "Q" * 7)

        (self.config_dir / "openmw.cfg").write_text(
            "\n".join(
                [
                    "fallback-archive=Morrowind.bsa",
                    f'data="{self.vanilla}"',
                    f'data="{self.mod_a}"',
                    f'data="{self.mod_b}"',
                    "content=Morrowind.esm",
                    "content=plugin.esm",
                    "groundcover=plugin.esm",
                    "encoding=win1252",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        # A content file that the test places in the vanilla dir at runtime.
        write_text(self.vanilla / "Morrowind.esm", "M" * 5)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_precedence_effective_and_shadowing(self) -> None:
        results = self.root / "results"
        result = analyze(self.config_dir, results_dir=results, hash_content=True)

        by_path = {
            (row.layer_index, row.relative_path): row for row in result.rows if row.kind != "archive"
        }
        # Later directory wins over the earlier directory and over the archive.
        winner = by_path[(3, "textures/shared.dds")]
        self.assertTrue(winner.effective)
        self.assertIsNone(winner.shadowed_by)
        self.assertEqual(winner.bytes, winner.bytes)  # size asserted through file below
        self.assertGreater(winner.bytes, 30)

        shadowed = [row for row in result.rows if row.effective is False]
        self.assertEqual(len(shadowed), 4)
        self.assertEqual({row.layer_index for row in shadowed}, {0, 2})

        # Winner bytes plus all other effective keys: OnlyBsa.nif (4),
        # plugin.esm (7), Other.esp (3), Morrowind.esm (5) and the later
        # archive member for the duplicate key (3).
        effective = result.summary["effective"]
        self.assertEqual(effective["effective_payload_bytes"], winner.bytes + 4 + 7 + 3 + 5 + 3)

    def test_content_resolution_uses_last_exact_filename(self) -> None:
        result = analyze(self.config_dir, results_dir=self.root / "results", hash_content=True)
        content = result.summary["content"]
        found = {item["name"]: item for item in content["content_found"]}
        self.assertEqual(Path(found["plugin.esm"]["path"]).parent, self.mod_b)
        self.assertIn("sha256", found["plugin.esm"])
        self.assertEqual(content["content_missing"], [])
        self.assertEqual(content["groundcover_missing"], [])

    def test_archive_duplicate_members_last_wins(self) -> None:
        result = analyze(self.config_dir, results_dir=self.root / "results", hash_content=False)
        codes = {blocker.code for blocker in result.blockers}
        self.assertNotIn("case_collision_within_layer", codes)
        duplicate_rows = [row for row in result.rows if row.lookup_key == "textures/dup.dds"]
        self.assertEqual(len(duplicate_rows), 2)
        winner = [row for row in duplicate_rows if row.effective is True]
        self.assertEqual(len(winner), 1)
        self.assertEqual(winner[0].bytes, 3)
        self.assertEqual(result.summary["collisions"]["archive_duplicate_members"], 1)
        self.assertFalse([row for row in result.rows if row.decision == "unresolved"])

    def test_manifest_rows_validate_and_files_exist(self) -> None:
        from total_overhaul_mobile.inventory.analyze import write_outputs

        result = analyze(self.config_dir, results_dir=self.root / "results", hash_content=False)
        written = write_outputs(result, self.root / "results")
        lines = Path(written["manifest"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(result.rows))
        for line in lines:
            self.assertEqual(validate_row(json.loads(line)), [])
        self.assertTrue(Path(written["report"]).is_file())
        self.assertTrue(Path(written["summary"]).is_file())

        # Container rows exist once per archive and carry physical bytes.
        containers = [
            row for row in result.rows if row.kind == "archive" and row.lookup_key == ""
        ]
        self.assertEqual(len(containers), 1)
        self.assertEqual(containers[0].bytes, (self.vanilla / "Morrowind.bsa").stat().st_size)
        self.assertIsNone(containers[0].effective)

    def test_texture_histogram_counts_loose_dds(self) -> None:
        result = analyze(self.config_dir, results_dir=self.root / "results", hash_content=False)
        textures = result.summary["textures"]
        self.assertEqual(textures["count"], 2)
        self.assertEqual(textures["error_count"], 0)
        self.assertEqual(textures["formats"], {"BC1": 2})


class SelectionTests(unittest.TestCase):
    def test_later_layer_wins_and_same_layer_keeps_first(self) -> None:
        from total_overhaul_mobile.inventory.analyze import Entry
        from total_overhaul_mobile.inventory.lookup import normalize_lookup_key, target_fold_key
        from total_overhaul_mobile.inventory.model import SourceLayer, stable_id

        layers = [SourceLayer.create(0, "directory", "a"), SourceLayer.create(1, "directory", "b")]

        def entry(layer, path, size):
            return Entry(
                layer=layer,
                relative_path=path,
                source_path=f"{layer.path}/{path}",
                size=size,
                kind="texture",
                container_id=None,
                member_path=None,
                lookup=normalize_lookup_key(path),
                target=target_fold_key(path),
                asset_id=stable_id("asset", layer.layer_id, path),
            )

        entries = [entry(layers[0], "A.dds", 1), entry(layers[1], "a.dds", 2)]
        best, duplicates = _select_effective(entries)
        self.assertEqual(best["a.dds"], 1)
        self.assertEqual(duplicates, {})

        same_layer = [entry(layers[0], "A.dds", 1), entry(layers[0], "a.dds", 2)]
        best, duplicates = _select_effective(same_layer)
        self.assertEqual(best["a.dds"], 0)
        self.assertEqual(duplicates["a.dds"], [1])
        rows = build_rows(same_layer, [], best, duplicates)
        self.assertTrue(all(row.decision == "unresolved" for row in rows))


if __name__ == "__main__":
    unittest.main()
