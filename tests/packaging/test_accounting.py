from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.accounting import account_sizes
from total_overhaul_mobile.packaging.model import PlanEntry


def entry(
    *,
    asset_id: str,
    layer: str,
    relative: str,
    source: Path,
    origin_bytes: int,
    bytes_: int | None = None,
    role: str = "loose",
    decision: str = "keep",
    copy_mode: str = "source-copy",
) -> PlanEntry:
    return PlanEntry(
        asset_ids=(asset_id,),
        role=role,
        relative_path=relative,
        output_path=f"{layer}/{relative}",
        source_path=str(source),
        origin_source_path=str(source),
        kind="texture",
        bytes=origin_bytes if bytes_ is None else bytes_,
        origin_bytes=origin_bytes,
        sha256=None,
        decision=decision,
        effective=True,
        layer_index=0,
        copy_mode="container-copy" if role == "container" else copy_mode,
        layer_dir=layer,
    )


class AccountingTests(unittest.TestCase):
    def test_container_once_and_physical_alias_copies(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            shared = tmp / "shared.dds"
            other = tmp / "other.dds"
            bsa = tmp / "Morrowind.bsa"
            entries = [
                entry(
                    asset_id="c1",
                    layer="Data Files",
                    relative="Morrowind.bsa",
                    source=bsa,
                    origin_bytes=100,
                    role="container",
                ),
                entry(
                    asset_id="a1",
                    layer="Data Files",
                    relative="Textures/a.dds",
                    source=shared,
                    origin_bytes=40,
                ),
                entry(
                    asset_id="a2",
                    layer="mod-0000",
                    relative="Textures/a.dds",
                    source=shared,
                    origin_bytes=40,
                ),
                entry(
                    asset_id="a3",
                    layer="mod-0001",
                    relative="Textures/b.dds",
                    source=other,
                    origin_bytes=60,
                    decision="transform",
                    bytes_=15,
                ),
            ]
            account = account_sizes(
                entries,
                layer_order=[
                    {"target_relative": "Data Files", "kind": "game"},
                    {"target_relative": "mod-0000", "kind": "mod"},
                    {"target_relative": "mod-0001", "kind": "mod"},
                ],
            )
            self.assertEqual(account.files, 4)
            self.assertEqual(account.container_files, 1)
            self.assertEqual(account.container_bytes, 100)
            self.assertEqual(account.baseline_bytes, 240)
            self.assertEqual(account.staged_bytes, 195)
            self.assertEqual(account.physical_unique_bytes, 200)
            self.assertEqual(account.alias_extra_bytes, 40)
            self.assertEqual(account.transformed_files, 1)
            self.assertEqual(
                [layer.target_relative for layer in account.layers],
                ["Data Files", "mod-0000", "mod-0001"],
            )
            self.assertEqual(account.layers[0].baseline_bytes, 140)
            self.assertEqual(account.layers[1].baseline_bytes, 40)
            self.assertEqual(account.layers[2].baseline_bytes, 60)
            self.assertEqual(account.layers[2].staged_bytes, 15)

    def test_projection_reduces_projected_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            source = tmp / "a.dds"
            one = entry(
                asset_id="a1",
                layer="Data Files",
                relative="Textures/a.dds",
                source=source,
                origin_bytes=100,
            )
            account = account_sizes([one], projection={"a1": 25})
            self.assertEqual(account.baseline_bytes, 100)
            self.assertEqual(account.staged_bytes, 100)
            self.assertEqual(account.projected_bytes, 25)
            self.assertEqual(account.projected_files, 1)


if __name__ == "__main__":
    unittest.main()
