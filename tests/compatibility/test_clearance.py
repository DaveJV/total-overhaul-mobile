import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from total_overhaul_mobile.cli import main as cli_main
from total_overhaul_mobile.compatibility.clearance import (
    ClearanceError,
    generate_clearance,
    resolve_source_model,
)
from total_overhaul_mobile.inventory.config import ConfigError
from total_overhaul_mobile.packaging.gates import CompatibilityClearance, compatibility_blockers
from total_overhaul_mobile.packaging.manifest import ManifestDataset, ManifestRecord
from total_overhaul_mobile.packaging.order import OrderSpec, resolve_order
from total_overhaul_mobile.pipeline.config import load_config


def _write_source(root: Path, *, lua_text: str | None = None, fallback: str | None = None) -> Path:
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "Morrowind.esm").write_bytes(b"")
    (data_dir / "Grass.esp").write_bytes(b"")
    lines = [
        f'data="{data_dir}"',
        'content="Morrowind.esm"',
        'groundcover="Grass.esp"',
    ]
    if fallback:
        lines.append(f'fallback-archive="{fallback}"')
        (data_dir / fallback).write_bytes(b"")
    cfg = root / "openmw.cfg"
    cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if lua_text is not None:
        scripts_dir = data_dir / "scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        (scripts_dir / "mod.lua").write_text(lua_text, encoding="utf-8")
    return cfg


def _config(cfg_path: Path):
    return load_config(None, {"source.config": str(cfg_path)})


class ClearanceGenerationTests(unittest.TestCase):
    def test_missing_plugin_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            data_dir = root / "data"
            data_dir.mkdir()
            (data_dir / "Morrowind.esm").write_bytes(b"")
            cfg = root / "openmw.cfg"
            cfg.write_text(
                f'data="{data_dir}"\n'
                'content="Morrowind.esm"\n'
                'content="Missing.esp"\n',
                encoding="utf-8",
            )
            out = Path(tmp) / "out" / "clearance.json"
            result = generate_clearance(_config(cfg), out)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["items"]["Missing.esp"], "blocked")
            self.assertEqual(data["items"]["Morrowind.esm"], "verified")
            self.assertEqual(result.blocked_count, 1)

    def test_nonverified_capabilities_appear_in_unknowns_alpha_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            out = Path(tmp) / "out" / "clearance.json"
            generate_clearance(_config(cfg), out)
            data = json.loads(out.read_text(encoding="utf-8"))
            unknowns = data["unknowns"]
            # device_runtime is always needs_device_test in the static audit.
            self.assertTrue(
                any(entry.startswith("device_runtime: needs_device_test - ") for entry in unknowns)
            )

    def test_fallback_archive_yields_archive_members_not_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root, fallback="Morrowind.bsa")
            out = Path(tmp) / "out" / "clearance.json"
            generate_clearance(_config(cfg), out)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertIn("archive_members_not_scanned: 1 configured archive(s)", data["unknowns"])

    def test_items_equal_content_and_groundcover_and_match_required_plugin_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            out = Path(tmp) / "out" / "clearance.json"
            generate_clearance(_config(cfg), out)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(sorted(data["items"]), ["Grass.esp", "Morrowind.esm"])

            dataset = ManifestDataset(path=Path("synthetic.jsonl"))
            for index, (name, kind) in enumerate(
                (("Morrowind.esm", "plugin"), ("Grass.esp", "plugin"))
            ):
                row = {
                    "asset_id": f"asset-{index}",
                    "relative_path": name,
                    "source_path": str(root / "data" / name),
                    "container_id": None,
                    "member_path": None,
                    "kind": kind,
                    "bytes": 0,
                    "sha256": None,
                    "effective": True,
                    "decision": "keep",
                    "layer_index": 0,
                    "output_path": None,
                    "output_bytes": None,
                    "output_sha256": None,
                }
                dataset.records.append(ManifestRecord(row=row, line=index + 1))
            spec = OrderSpec(content=("Morrowind.esm",), groundcover=("Grass.esp",))
            resolution = resolve_order(dataset, spec)
            self.assertEqual(resolution.errors, [])
            self.assertEqual(resolution.required_plugin_names, ["Morrowind.esm", "Grass.esp"])
            self.assertEqual(set(data["items"]), set(resolution.required_plugin_names))

    def test_two_runs_on_unchanged_inputs_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            out1 = Path(tmp) / "out1" / "clearance.json"
            out2 = Path(tmp) / "out2" / "clearance.json"
            generate_clearance(_config(cfg), out1)
            generate_clearance(_config(cfg), out2)
            self.assertEqual(out1.read_bytes(), out2.read_bytes())

    def test_loads_through_compatibility_clearance_and_feeds_blockers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            out = Path(tmp) / "out" / "clearance.json"
            generate_clearance(_config(cfg), out)
            clearance = CompatibilityClearance.load(out)
            self.assertEqual(clearance.gate, "G0.5-static")
            blockers = compatibility_blockers(
                clearance, required_plugin_names=["Morrowind.esm", "Grass.esp"]
            )
            codes = {entry["code"] for entry in blockers}
            # Every item is verified (present, lua not blocked), but the
            # clearance still lists structural unknowns (e.g. device_runtime),
            # which are deployment-only blockers.
            self.assertIn("compatibility_unresolved", codes)
            self.assertNotIn("compatibility_not_verified", codes)
            self.assertNotIn("compatibility_missing", codes)

    def test_basis_present_and_blocked_lua_api_never_verified_from_presence_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(
                root, lua_text="if core.API_REVISION < 9999 then\n  error('too old')\nend\n"
            )
            out = Path(tmp) / "out" / "clearance.json"
            generate_clearance(_config(cfg), out)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["basis"], "static: present + Lua API revision; not runtime verified")
            self.assertEqual(data["items"]["Morrowind.esm"], "blocked")
            self.assertEqual(data["items"]["Grass.esp"], "blocked")


class ClearanceErrorTests(unittest.TestCase):
    def test_unknown_engine_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            config = load_config(
                None, {"source.config": str(cfg), "build.engine": "not-a-real-engine"}
            )
            out = Path(tmp) / "out" / "clearance.json"
            with self.assertRaises(ClearanceError) as ctx:
                generate_clearance(config, out)
            self.assertEqual(ctx.exception.code, "audit_engine_unknown")
            self.assertFalse(out.exists())

    def test_empty_items_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            (root / "openmw.cfg").write_text("", encoding="utf-8")
            out = Path(tmp) / "out" / "clearance.json"
            with self.assertRaises(ClearanceError) as ctx:
                generate_clearance(_config(root / "openmw.cfg"), out)
            self.assertEqual(ctx.exception.code, "audit_items_empty")
            self.assertFalse(out.exists())

    def test_missing_source_config_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nowhere" / "openmw.cfg"
            out = Path(tmp) / "out" / "clearance.json"
            with self.assertRaises(ClearanceError) as ctx:
                generate_clearance(_config(missing), out)
            self.assertEqual(ctx.exception.code, "audit_source_missing")

    def test_output_inside_repository_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            repo = Path(tmp) / "repo"
            (repo / ".git").mkdir(parents=True)
            out = repo / "out" / "clearance.json"
            with self.assertRaises(ClearanceError) as ctx:
                generate_clearance(_config(cfg), out)
            self.assertEqual(ctx.exception.code, "audit_output_inside_repository")
            self.assertFalse(out.exists())

    def test_cancel_leaves_no_partial_file_and_raises_audit_cancelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            out = Path(tmp) / "out" / "clearance.json"
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(ClearanceError) as ctx:
                generate_clearance(_config(cfg), out, cancel=cancel)
            self.assertEqual(ctx.exception.code, "audit_cancelled")
            self.assertFalse(out.exists())


class ResolveSourceModelTests(unittest.TestCase):
    def test_resolves_data_dirs_content_and_groundcover(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            model = resolve_source_model(_config(cfg))
            self.assertEqual(model.content, ["Morrowind.esm"])
            self.assertEqual(model.groundcover, ["Grass.esp"])


class UnparseableSourceTests(unittest.TestCase):
    def test_unparseable_openmw_cfg_is_audit_source_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = root / "openmw.cfg"
            cfg.write_text(
                'content="Foo.esp"\nthis line is not valid\n', encoding="utf-8"
            )
            out = Path(tmp) / "out" / "clearance.json"
            out.parent.mkdir()
            prior = b'{"prior":true}'
            out.write_bytes(prior)

            with self.assertRaises(ClearanceError) as ctx:
                generate_clearance(_config(cfg), out)
            self.assertEqual(ctx.exception.code, "audit_source_invalid")
            self.assertIsInstance(ctx.exception.__cause__, ConfigError)
            self.assertEqual(out.read_bytes(), prior)

            toml_path = Path(tmp) / "config.toml"
            toml_path.write_text(f'source.config = "{cfg.as_posix()}"\n', encoding="utf-8")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                status = cli_main(
                    ["audit", "--config", str(toml_path), "--out", str(out), "--json"]
                )
            self.assertEqual(status, 2)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["status"], "error")
            self.assertEqual(payload["code"], "audit_source_invalid")
            self.assertNotIn("Traceback", stderr.getvalue())
            self.assertEqual(out.read_bytes(), prior)


class ProgressEventTests(unittest.TestCase):
    def test_emits_five_stages_started_and_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            out = Path(tmp) / "out" / "clearance.json"
            events: list[dict] = []
            generate_clearance(_config(cfg), out, progress=events.append)
            started = [event["stage"] for event in events if event["event"] == "stage_started"]
            finished = [event["stage"] for event in events if event["event"] == "stage_finished"]
            self.assertEqual(started, ["config", "lua", "dds", "media", "plugins"])
            self.assertEqual(finished, started)


class AuditCliTests(unittest.TestCase):
    def test_tom_audit_writes_clearance_and_reports_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            cfg = _write_source(root)
            out = Path(tmp) / "out" / "clearance.json"
            toml_path = Path(tmp) / "config.toml"
            toml_path.write_text(f'source.config = "{cfg.as_posix()}"\n', encoding="utf-8")
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                status = cli_main(["audit", "--config", str(toml_path), "--out", str(out), "--json"])
            self.assertEqual(status, 0)
            payload = json.loads(stream.getvalue())
            self.assertEqual(payload["schema"], "tom-audit-result-1")
            self.assertTrue(out.is_file())

    def test_tom_audit_error_path_reports_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            toml_path = Path(tmp) / "config.toml"
            toml_path.write_text('source.config = "does-not-exist/openmw.cfg"\n', encoding="utf-8")
            out = Path(tmp) / "out" / "clearance.json"
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                status = cli_main(["audit", "--config", str(toml_path), "--out", str(out), "--json"])
            self.assertEqual(status, 2)
            payload = json.loads(stream.getvalue())
            self.assertEqual(payload["code"], "audit_source_missing")


if __name__ == "__main__":
    unittest.main()
