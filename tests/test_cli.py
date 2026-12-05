from __future__ import annotations

import contextlib
import io
import unittest

from total_overhaul_mobile.cli import main


class CliTests(unittest.TestCase):
    def test_cli_help(self) -> None:
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(main([]), 0)
        self.assertIn("Total Overhaul Mobile", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
