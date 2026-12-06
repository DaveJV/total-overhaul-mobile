"""A4/AC7: the GUI session must stay reproducible with ``tom.exe build
--config`` and the TOML it wrote, so ``write_workspace_config`` has to put
exactly the dotted keys ``resolve_config`` resolves in memory onto disk."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.gui import backend, model as model_mod
from total_overhaul_mobile.pipeline.config import load_config


class WriteWorkspaceConfigTests(unittest.TestCase):
    def test_written_toml_round_trips_to_the_same_resolved_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            profile_dir = root / "profile"
            profile_dir.mkdir()
            config_file = profile_dir / "openmw.cfg"
            config_file.write_text('data="Data Files"\n', encoding="utf-8")
            staging = root / "staging"

            state = model_mod.WizardState()
            state.workspace = workspace
            state.sources_config = config_file
            state.output_staging = staging
            state.output_target_root = "/storage/emulated/0/TOM/OpenMW"
            state.atlas_policy = model_mod.ATLAS_KEEP_ORIGINAL

            path = backend.write_workspace_config(state)
            self.assertEqual(path, workspace / "config.toml")
            self.assertTrue(path.is_file())

            in_memory = backend.resolve_config(state)
            from_disk = load_config(path, {})
            for key in ("source.config", "output.staging", "layout.target_root"):
                self.assertEqual(from_disk.get(key), in_memory.get(key))

    def test_requires_a_workspace(self) -> None:
        state = model_mod.WizardState()
        with self.assertRaises(ValueError):
            backend.write_workspace_config(state)


if __name__ == "__main__":
    unittest.main()
