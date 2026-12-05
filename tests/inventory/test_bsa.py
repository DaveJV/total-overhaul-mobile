from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.inventory.bsa import BsaError, index_members, read_bsa
from total_overhaul_mobile.inventory.lookup import normalize_lookup_key

from bsa_fixture import write_bsa


class BsaReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_reads_members_and_sizes(self) -> None:
        path = write_bsa(
            self.root / "test.bsa",
            [
                (b"Textures\\A.dds", b"0123456789"),
                (b"Meshes\\B.nif", b"xyz"),
            ],
        )
        archive = read_bsa(path)
        self.assertTrue(archive.supported)
        self.assertEqual(archive.version, 0x100)
        self.assertEqual([member.name for member in archive.members], ["Textures\\A.dds", "Meshes\\B.nif"])
        self.assertEqual([member.size for member in archive.members], [10, 3])
        self.assertEqual(archive.member_logical_bytes(), 13)

    def test_duplicate_normalized_names_later_wins(self) -> None:
        path = write_bsa(
            self.root / "dupe.bsa",
            [(b"A.dds", b"1"), (b"a.DDS", b"22")],
        )
        archive = read_bsa(path)
        index = index_members(archive)
        member, position = index[normalize_lookup_key("A.dds")]
        self.assertEqual(position, 1)
        self.assertEqual(member.size, 2)

    def test_win1252_names_decode_for_lookup(self) -> None:
        path = write_bsa(
            self.root / "latin.bsa",
            [(b"Textures\\\xc4.dds", b"x")],
        )
        archive = read_bsa(path, encoding="cp1252")
        self.assertEqual(archive.members[0].name, "Textures\\Ä.dds")
        # UTF-8 of Ä is C3 84; the engine does not fold it to ä.
        self.assertEqual(normalize_lookup_key(archive.members[0].name), "textures/Ä.dds")

    def test_unsupported_version_is_reported_not_skipped(self) -> None:
        path = write_bsa(self.root / "other.bsa", [(b"A", b"x")], version=0x67)
        archive = read_bsa(path)
        self.assertFalse(archive.supported)
        self.assertIn("unsupported", archive.unsupported_reason or "")
        self.assertEqual(archive.members, [])

    def test_truncated_archive_raises(self) -> None:
        path = write_bsa(self.root / "bad.bsa", [(b"A.dds", b"0123456789")])
        payload = path.read_bytes()
        path.write_bytes(payload[:-5])
        with self.assertRaises(BsaError):
            read_bsa(path)

    def test_bad_name_offset_raises(self) -> None:
        path = write_bsa(self.root / "badname.bsa", [(b"A.dds", b"x")])
        payload = bytearray(path.read_bytes())
        # Name offset table starts after the 12-byte header and the 8-byte
        # size/offset record for the single member.
        payload[12 + 8 : 12 + 12] = (9999).to_bytes(4, "little")
        path.write_bytes(bytes(payload))
        with self.assertRaises(BsaError):
            read_bsa(path)


if __name__ == "__main__":
    unittest.main()
