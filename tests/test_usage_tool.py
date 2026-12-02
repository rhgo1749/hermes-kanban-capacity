"""Contract tests for the read-only usage tool/skill surface.

Pins the tool name, toolset, schema, bounded-report parity, zero-usage
provenance semantics, and read-only failure boundaries consumers depend on.
"""
from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = ROOT


def _load_plugin_package():
    """Load the repository-root plugin as a package so register()'s relative
    import of commands.py works exactly as the official loader imports it.
    The package stays registered in sys.modules for the process lifetime so
    the relative import resolves at register() time."""
    name = "capacity_kanban_usage_under_test"
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(
        name, PLUGIN_ROOT / "__init__.py", submodule_search_locations=[str(PLUGIN_ROOT)])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakePluginContext:
    def __init__(self):
        self.tools = {}
        self.skills = {}
        self.commands = {}

    def get_config(self, key, default=None):
        return default

    def register_tool(self, **kwargs):
        self.tools[kwargs["name"]] = kwargs

    def register_skill(self, name, path, **kwargs):
        self.skills[name] = {"path": Path(path), **kwargs}

    def register_command(self, name, handler, **kwargs):
        self.commands[name] = {"handler": handler, **kwargs}


def _fixture_home(path: Path) -> Path:
    home = path
    board = home / "kanban" / "boards" / "ctrl-hangul"
    board.mkdir(parents=True)
    (board / "board.json").write_text('{"archived":false}', encoding="utf-8")
    with closing(sqlite3.connect(board / "kanban.db")) as db, db:
        db.execute(
            "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, profile TEXT, metadata TEXT, started_at INTEGER, ended_at INTEGER)"
        )
        db.executemany("INSERT INTO task_runs VALUES (?,?,?,?,?)", [
            (1, "kanban-developer", '{"worker_session_id":"session-a"}', 100, 110),
            (2, "kanban-developer", "{}", 120, 130),
            (3, "kanban-developer", '{"worker_session_id":"missing-session"}', 140, 150),
            (4, "kanban-developer", '{"worker_session_id":"session-a"}', 160, 170),
            (5, "kanban-developer", '{"worker_session_id":"session-acp"}', 130, 140),
            (6, "kanban-developer", '{"worker_session_id":"session-unattributed-zero"}', 150, 160),
        ])
    profile = home / "profiles" / "kanban-developer"
    profile.mkdir(parents=True)
    with closing(sqlite3.connect(profile / "state.db")) as db, db:
        db.executescript("""
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY, model TEXT, billing_provider TEXT,
                input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                cache_write_tokens INTEGER, reasoning_tokens INTEGER
            );
            CREATE TABLE session_model_usage (
                session_id TEXT, model TEXT, billing_provider TEXT,
                input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                cache_write_tokens INTEGER, reasoning_tokens INTEGER
            );
        """)
        db.executemany("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)", [
            ("session-a", "model-A", "provider", 10, 5, 40, 7, 0),
            ("session-acp", "gemini-pro-agent", "bridge-acp", 0, 0, 0, 0, 0),
            ("session-unattributed-zero", "gemini-3.8-flash-high", None, 0, 0, 0, 0, 0),
        ])
        db.executemany("INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?)", [
            ("session-a", "model-A", "provider", 10, 5, 40, 7, 0),
            ("session-acp", "gemini-pro-agent", "bridge-acp", 0, 0, 0, 0, 0),
            ("session-unattributed-zero", "gemini-3.8-flash-high", None, 0, 0, 0, 0, 0),
        ])
    return home


def _without_generated_at(report):
    report = json.loads(json.dumps(report))
    report.pop("generated_at", None)
    return report


def test_registration_exposes_command_tool_and_skill(tmp_path, monkeypatch):
    home = _fixture_home(tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))

    plugin = _load_plugin_package()
    context = FakePluginContext()
    plugin.register(context)

    assert "kanban-usage" in context.commands
    tool = context.tools["kanban_usage_summary"]
    assert tool["toolset"] == "kanban_usage"
    properties = tool["schema"]["parameters"]["properties"]
    assert set(properties) == {"read_only", "board", "since", "until"}
    assert properties["read_only"]["const"] is True
    assert tool["schema"]["parameters"]["required"] == ["read_only"]
    assert tool["schema"]["parameters"]["additionalProperties"] is False
    assert context.skills["usage-report"]["path"].is_file()


def test_public_usage_tool_matches_bounded_report(tmp_path, monkeypatch):
    home = _fixture_home(tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))

    plugin = _load_plugin_package()
    context = FakePluginContext()
    plugin.register(context)
    tool = context.tools["kanban_usage_summary"]

    usage_module = _load_module("capacity_local_usage_test", PLUGIN_ROOT / "local_usage.py")
    report = json.loads(tool["handler"]({"read_only": True, "board": "ctrl-hangul", "since": "100", "until": "150"}))
    expected = usage_module.summarise(home, "ctrl-hangul", 100, 150)
    assert _without_generated_at(report) == _without_generated_at(expected)

    assert report["schema_id"] == "kanban-usage-read-v3"
    assert report["read_only"] is True
    assert report["status"] == "measured" and report["coverage"] == "partial"
    assert report["usage_since"] == 100 and report["usage_until"] == 150
    assert report["overall"]["known_runs"] == 2
    assert report["overall"]["known_only_total_tokens"] == 15
    # read = input + cache_read + cache_write over measured rows; the cache
    # split must reach the report or providers without cache accounting look
    # artificially cheap next to providers that report one. cache_write folds
    # into read_tokens (10+40+7=57) but must never leak into the exposed
    # cache_read share (40, not 47).
    assert report["overall"]["known_only_read_tokens"] == 57
    assert report["overall"]["known_only_cache_read_tokens"] == 40
    model_a = report["overall"]["by_model"]["provider/model-A"]
    assert model_a["read_tokens"] == 57 and model_a["cache_read_tokens"] == 40
    assert model_a["write_tokens"] == 5
    assert report["overall"]["missing_reasons"] == {
        "session_not_found": 1,
        "worker_session_id_missing": 1,
        "zero_usage_unattributed": 1,
    }
    acp = report["overall"]["by_model"]["bridge-acp/gemini-pro-agent"]
    assert acp["status"] == "measured" and acp["total_tokens"] == 0
    assert acp["read_tokens"] == 0 and acp["cache_read_tokens"] == 0
    assert acp["usage_provenance"] == {"zero_usage_attributed": 1}
    unattributed = report["overall"]["by_model"]["unknown/gemini-3.8-flash-high"]
    assert unattributed["status"] == "unavailable" and unattributed["total_tokens"] is None
    assert unattributed["missing_reasons"] == {"zero_usage_unattributed": 1}
    assert unattributed["usage_provenance"] == {"zero_usage_unattributed": 1}
    assert report["usage_provenance"] == {
        "zero_usage_attributed": 1,
        "zero_usage_unattributed": 1,
    }
    assert "zero_usage_attributed" in report["coverage_note"]
    assert "zero_usage_unattributed" in report["coverage_note"]
    assert "session-a" not in json.dumps(report)
    assert "missing-session" not in json.dumps(report)
    unavailable = json.loads(tool["handler"]({"read_only": True, "board": "missing-board"}))
    assert unavailable["read_only"] is True and unavailable["status"] == "unavailable"
    assert unavailable["overall"]["known_only_total_tokens"] is None

    with unittest.TestCase().assertRaisesRegex(ValueError, "unsupported usage report arguments"):
        tool["handler"]({"read_only": True, "database_path": str(home / "profiles" / "kanban-developer" / "state.db")})
    with unittest.TestCase().assertRaisesRegex(ValueError, "read_only must be true"):
        tool["handler"]({"read_only": False})
    with unittest.TestCase().assertRaisesRegex(ValueError, "invalid board scope"):
        tool["handler"]({"read_only": True, "board": "../state.db"})


def test_tool_reads_do_not_mutate_source_databases(tmp_path, monkeypatch):
    home = _fixture_home(tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))
    plugin = _load_plugin_package()
    context = FakePluginContext()
    plugin.register(context)
    helper = context.tools["kanban_usage_summary"]["handler"]
    paths = [home / "kanban" / "boards" / "ctrl-hangul" / "kanban.db",
             home / "profiles" / "kanban-developer" / "state.db"]
    before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]

    json.loads(helper({"read_only": True, "board": "ctrl-hangul"}))
    after = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
    assert after == before

    usage = _load_module("capacity_local_usage_readonly_test", PLUGIN_ROOT / "local_usage.py")
    unavailable = usage.unavailable_report()
    assert unavailable["overall"]["runs"] is None
    assert unavailable["overall"]["known_only_total_tokens"] is None
    assert unavailable["overall"]["context_occupancy"]["used"] is None
