"""Engine-boundary contract for the /kanban-usage command and usage tool.

The surfaces resolve the Hermes home through the official Core resolver
(never a baked ``~/.hermes`` literal) and aggregate the parent home when the
process is profile-scoped. Runtime watermark state lives under
``plugin-data/`` so reinstalls of the deployed plugin tree can never
overwrite it. The usage engine ships inside the plugin tree and is reached
in-process by both consumers — there is no second deployment path.
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


commands = load("capacity_commands_boundary", REPO / "commands.py")


class HermesHomeResolutionTests(unittest.TestCase):
    def test_home_resolves_from_env_not_baked_literal(self):
        with mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/alt-home-boundary"}):
            self.assertEqual(commands.hermes_home(), Path("/tmp/alt-home-boundary"))

    def test_profile_scoped_home_aggregates_the_parent_home(self):
        with mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/alt-home-boundary/profiles/worker-a"}):
            self.assertEqual(commands.aggregation_home(), Path("/tmp/alt-home-boundary"))

    def test_plain_home_aggregates_itself(self):
        with mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/alt-home-boundary"}):
            self.assertEqual(commands.aggregation_home(), Path("/tmp/alt-home-boundary"))

    def test_profile_scoped_command_reads_parent_but_keeps_own_watermark(self):
        # The 2026-11-29 review regression: a profile-scoped gateway must
        # aggregate the PARENT home's boards while the watermark stays in
        # the profile's own plugin-data (main's engine-CLI behavior).
        with tempfile.TemporaryDirectory() as tmp:
            profile_home = Path(tmp) / "profiles" / "worker-a"
            profile_home.mkdir(parents=True)
            seen = []

            def summarise(home, board, since, until):
                seen.append(home)
                return {"overall": {}, "boards": {}}

            with mock.patch.dict(os.environ, {"HERMES_HOME": str(profile_home)}), \
                 mock.patch.object(commands.time, "time", return_value=1791777600):
                commands.handle_overview("--reset", summarise=summarise)
            self.assertEqual(seen, [Path(tmp)])
            watermark = profile_home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
            self.assertEqual(json.loads(watermark.read_text(encoding="utf-8"))["since"], 1791777600)

    def test_no_baked_home_companion_path_literal_remains(self):
        # The invariant: no module-level baked companion/baseline path. The
        # dynamic Path.home()/".hermes" platform-default fallback inside
        # hermes_home() is intentional and allowed.
        for rel in ("commands.py", "__init__.py"):
            source = (REPO / rel).read_text(encoding="utf-8")
            self.assertNotIn('Path.home() / ".hermes" / "plugins"', source, rel)
            self.assertNotIn('HOME = Path.home()', source, rel)


class EngineOwnershipTests(unittest.TestCase):
    def test_engine_is_internal_not_a_foreign_companion(self):
        # This product owns the engine: it ships inside this plugin tree and
        # the manifest declares no requires_plugins edge to another product.
        text = (REPO / "plugin.yaml").read_text(encoding="utf-8")
        self.assertNotIn("requires_plugins", text)
        self.assertIn("kanban_usage_summary", text)
        self.assertTrue((REPO / "local_usage.py").is_file())

    def test_command_and_tool_share_one_engine_call(self):
        # register() wires /overview and kanban_usage_summary to
        # local_usage.summarise (two thin consumers), and
        # kanban_outcomes_summary to local_outcomes.summarise (one thin
        # consumer), with no subprocess deployment-path indirection.
        init_src = (REPO / "__init__.py").read_text(encoding="utf-8")
        self.assertEqual(init_src.count("_usage().summarise("), 1, init_src)
        self.assertEqual(init_src.count("usage.summarise("), 1, init_src)
        self.assertEqual(init_src.count("outcomes.summarise("), 1, init_src)
        self.assertEqual(init_src.count(".summarise("), 3, init_src)
        self.assertNotIn("subprocess", init_src)


class BaselineStateTests(unittest.TestCase):
    def test_reset_writes_under_plugin_data_not_plugin_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            commands._watermark().store(home, 123)
            target = home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
            self.assertTrue(target.is_file())
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["since"], 123)
            self.assertFalse((home / "plugins" / "hermes-kanban-capacity" / "usage-baseline.json").exists())

    def test_corrupt_watermark_reads_as_absent_not_partial_guess(self):
        # plugin-data is the watermark's only storage channel: a malformed
        # file yields a full-history read (None), never a stale guess.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            target = home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
            target.parent.mkdir(parents=True)
            target.write_text("{corrupt", encoding="utf-8")
            self.assertIsNone(commands._watermark().read(home)["since"])


class PluginLifecycleStateTests(unittest.TestCase):
    """Watermark invariants behind the install/removal matrix in
    docs/INSTALL.md, pinned by direct file operations. These tests simulate
    the state outcomes of loader lifecycle actions (tree removal,
    config-entry forgetting); they do NOT drive the official loader itself —
    the loader-effect columns of the matrix are source-derived expectations,
    not CI-pinned here."""

    def test_watermark_survives_plugin_tree_removal(self):
        # `plugins remove` deletes the deployed tree (and forgets the config
        # entry) but has no plugin-data cleanup path; the watermark read must
        # keep working with the tree gone, exactly as after a real removal.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            deployed = home / "plugins" / "hermes-kanban-capacity"
            deployed.mkdir(parents=True)
            (deployed / "commands.py").write_text("# deployed\n", encoding="utf-8")
            commands._watermark().store(home, 4242)
            shutil.rmtree(deployed)
            self.assertEqual(commands._watermark().read(home)["since"], 4242)

    def test_watermark_never_written_to_forgettable_config_entry(self):
        # plugins.entries.<id> is deleted by removal and refused on managed
        # installs; the watermark writer must keep plugin-data as its only
        # storage channel.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = home / "config.yaml"
            config.write_text("plugins:\n  enabled: []\n", encoding="utf-8")
            commands._watermark().store(home, 555)
            self.assertEqual(json.loads(
                (home / "plugin-data" / "kanban-usage" / "usage-baseline.json")
                .read_text(encoding="utf-8"))["since"], 555)
            self.assertNotIn("usage_baseline", config.read_text(encoding="utf-8"))
            self.assertNotIn("entries", config.read_text(encoding="utf-8"))

    def test_watermark_reset_is_deleting_the_single_plugin_data_file(self):
        # The documented reset path: deleting the plugin-data watermark is
        # the only way it disappears. Deleting the plugin tree alone never
        # resets, and an absent watermark reads as a full-history baseline.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            deployed = home / "plugins" / "hermes-kanban-capacity"
            deployed.mkdir(parents=True)
            commands._watermark().store(home, 777)
            target = home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
            read = commands._watermark().read
            self.assertEqual(read(home)["since"], 777)
            shutil.rmtree(deployed)
            self.assertEqual(read(home)["since"], 777)
            target.unlink()
            self.assertIsNone(read(home)["since"])


if __name__ == "__main__":
    unittest.main()
