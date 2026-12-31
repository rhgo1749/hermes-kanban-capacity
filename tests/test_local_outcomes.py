"""Contract tests for bounded, read-only structured outcome metrics."""
from __future__ import annotations

from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import types
import unittest

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[1]


def _load_plugin_package():
    name = "capacity_local_outcomes_pkg_under_test"
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(
        name, REPO / "__init__.py", submodule_search_locations=[str(REPO)]
    )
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


def _load_plugin_api():
    name = "capacity_dashboard_plugin_api_outcomes_test"
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, REPO / "dashboard" / "plugin_api.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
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


def _fixture_home(root: Path) -> Path:
    home = root / "hermes-home"
    b1 = home / "kanban" / "boards" / "board-a"
    b2 = home / "kanban" / "boards" / "board-b"
    b1.mkdir(parents=True)
    b2.mkdir(parents=True)
    (b1 / "board.json").write_text('{"archived":false}', encoding="utf-8")
    (b2 / "board.json").write_text('{"archived":false}', encoding="utf-8")

    with closing(sqlite3.connect(b1 / "kanban.db")) as db, db:
        db.executescript("""
            CREATE TABLE task_runs (
                id INTEGER PRIMARY KEY,
                profile TEXT,
                status TEXT,
                outcome TEXT,
                started_at INTEGER,
                ended_at INTEGER,
                summary TEXT,
                error TEXT,
                metadata TEXT
            );
            CREATE TABLE task_events (
                id INTEGER PRIMARY KEY,
                kind TEXT,
                payload TEXT,
                created_at INTEGER
            );
        """)
        db.executemany(
            "INSERT INTO task_runs VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (1, "kanban-developer", "done", "completed", 100, 160,
                 "SECRET_SUMMARY_TEXT", "SECRET_ERROR_TEXT",
                 '{"worker_session_id":"session-a-secret"}'),
                (2, "kanban-reviewer", "crashed", "crashed", 120, 220,
                 "SECRET_SUMMARY_2", "SECRET_ERROR_2",
                 '{}'),
                (3, "kanban-developer", "weird_status", "custom_outcome", 130, 130,
                 "SECRET_SUMMARY_3", None,
                 '{"worker_session_id":"session-a-secret"}'),
            ],
        )
        db.executemany(
            "INSERT INTO task_events VALUES (?,?,?,?)",
            [
                (1, "changes_requested", '{"note":"SECRET_EVENT_PAYLOAD"}', 110),
                (2, "changes_requested", '{"note":"SECRET_EVENT_PAYLOAD_2"}', 125),
                (3, "protocol_violation", '{"note":"SECRET_EVENT_PAYLOAD_3"}', 150),
                (4, "heartbeat", '{"note":"IGNORED"}', 155),
                (5, "worker_lost", '{"note":"OLD_OUT_OF_WINDOW"}', 50),
            ],
        )

    # board-b deliberately has no task_events table to test partial_task_events
    with closing(sqlite3.connect(b2 / "kanban.db")) as db, db:
        db.executescript("""
            CREATE TABLE task_runs (
                id INTEGER PRIMARY KEY,
                profile TEXT,
                status TEXT,
                outcome TEXT,
                started_at INTEGER,
                ended_at INTEGER,
                metadata TEXT
            );
        """)
        db.execute(
            "INSERT INTO task_runs VALUES (?,?,?,?,?,?,?)",
            (1, "kanban-developer", "done", "completed", 200, 250,
             '{"worker_session_id":"session-b-secret"}'),
        )

    pdir = home / "profiles" / "kanban-developer"
    pdir.mkdir(parents=True)
    with closing(sqlite3.connect(pdir / "state.db")) as db, db:
        db.executescript("""
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                model TEXT,
                billing_provider TEXT,
                tool_call_count INTEGER
            );
        """)
        db.executemany(
            "INSERT INTO sessions VALUES (?,?,?,?)",
            [
                ("session-a-secret", "model-a", "prov-a", 12),
                ("session-b-secret", "model-b", "prov-b", 8),
            ],
        )
    return home


def test_summarise_structured_metrics_privacy_and_partial_events(tmp_path):
    home = _fixture_home(tmp_path)
    lo = _load_module("local_outcomes_test_mod", REPO / "local_outcomes.py")
    report = lo.summarise(home)

    assert report["schema_id"] == "kanban-outcomes-read-v1"
    assert report["read_only"] is True
    assert report["status"] == "measured"
    assert report["coverage"] == "partial"

    overall = report["overall"]
    assert overall["runs"] == 4
    assert overall["linked_runs"] == 2
    assert overall["unlinked_runs"] == 2
    assert overall["status_counts"] == {"crashed": 1, "done": 2, "other": 1}
    assert overall["outcome_counts"] == {"completed": 2, "crashed": 1, "other": 1}
    assert overall["duration"] == {"observed_runs": 4, "total_seconds": 210, "avg_seconds": 52.5}
    assert overall["tool_calls"] == {"observed_runs": 2, "total": 20, "avg": 10.0}
    assert overall["missing_reasons"] == {
        "duplicate_worker_session": 1,
        "worker_session_id_missing": 1,
    }
    assert overall["events"] == {
        "changes_requested": 2,
        "review_reopened": 0,
        "blocked": 0,
        "crashed": 0,
        "worker_lost": 1,
        "protocol_violation": 1,
        "block_loop_detected": 0,
    }
    assert overall["events_unobserved_reason"] == "partial_task_events"
    assert report["boards"]["board-b"]["events"] is None
    assert report["boards"]["board-b"]["events_unobserved_reason"] == "task_events_unavailable"

    dumped = json.dumps(report)
    for forbidden in (
        "SECRET_SUMMARY_TEXT",
        "SECRET_ERROR_TEXT",
        "SECRET_EVENT_PAYLOAD",
        "session-a-secret",
        "session-b-secret",
    ):
        assert forbidden not in dumped


def test_summarise_time_bounds_and_profile_filter(tmp_path):
    home = _fixture_home(tmp_path)
    lo = _load_module("local_outcomes_test_filters", REPO / "local_outcomes.py")

    bounded = lo.summarise(home, selected_board="board-a", since=100, until=170)
    assert bounded["overall"]["runs"] == 3
    assert bounded["overall"]["events"]["changes_requested"] == 2
    assert bounded["overall"]["events"]["worker_lost"] == 0
    assert bounded["overall"]["events"]["protocol_violation"] == 1
    assert "events_unobserved_reason" not in bounded["overall"]

    by_prof = lo.summarise(home, selected_board="board-a", profile="kanban-developer")
    assert by_prof["overall"]["runs"] == 2
    assert by_prof["overall"]["events"] is None
    assert by_prof["overall"]["events_unobserved_reason"] == "profile_filter_unsupported"


def test_missing_columns_report_null_not_zero(tmp_path):
    home = tmp_path / "minimal"
    board = home / "kanban" / "boards" / "legacy"
    board.mkdir(parents=True)
    (board / "board.json").write_text('{"archived":false}', encoding="utf-8")
    with closing(sqlite3.connect(board / "kanban.db")) as db, db:
        db.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, profile TEXT, metadata TEXT)")
        db.execute("INSERT INTO task_runs VALUES (1, 'p1', '{\"worker_session_id\":\"s1\"}')")
    pdir = home / "profiles" / "p1"
    pdir.mkdir(parents=True)
    with closing(sqlite3.connect(pdir / "state.db")) as db, db:
        db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT)")
        db.execute("INSERT INTO sessions VALUES ('s1', 'm1')")

    lo = _load_module("local_outcomes_test_minimal", REPO / "local_outcomes.py")
    report = lo.summarise(home)
    overall = report["overall"]
    assert overall["runs"] == 1
    assert overall["linked_runs"] == 1
    assert overall["status_counts"] is None
    assert overall["outcome_counts"] is None
    assert overall["duration"] == {"observed_runs": 0, "total_seconds": None, "avg_seconds": None}
    assert overall["tool_calls"] == {"observed_runs": 0, "total": None, "avg": None}
    assert overall["events"] is None
    assert overall["events_unobserved_reason"] == "task_events_unavailable"


def test_event_limit_fails_closed(tmp_path, monkeypatch):
    home = _fixture_home(tmp_path)
    lo = _load_module("local_outcomes_test_limit", REPO / "local_outcomes.py")
    monkeypatch.setattr(lo, "MAX_EVENTS_PER_BOARD", 2)
    with pytest.raises(ValueError, match="event count exceeds limit"):
        lo.summarise(home, selected_board="board-a")


def test_tool_registration_contract_and_readonly(tmp_path, monkeypatch):
    home = _fixture_home(tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))
    plugin = _load_plugin_package()
    ctx = FakePluginContext()
    plugin.register(ctx)

    tool = ctx.tools["kanban_outcomes_summary"]
    assert tool["toolset"] == "kanban_usage"
    params = tool["schema"]["parameters"]
    assert set(params["properties"]) == {"read_only", "board", "profile", "since", "until"}
    assert params["properties"]["read_only"]["const"] is True
    assert params["required"] == ["read_only"]
    assert params["additionalProperties"] is False

    db_paths = [
        home / "kanban" / "boards" / "board-a" / "kanban.db",
        home / "profiles" / "kanban-developer" / "state.db",
    ]
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in db_paths]
    payload = json.loads(tool["handler"]({"read_only": True, "board": "board-a"}))
    after = [hashlib.sha256(p.read_bytes()).hexdigest() for p in db_paths]
    assert after == before
    assert payload["schema_id"] == "kanban-outcomes-read-v1"
    assert payload["overall"]["runs"] == 3

    missing = json.loads(tool["handler"]({"read_only": True, "board": "missing-board"}))
    assert missing["status"] == "unavailable"
    assert missing["overall"]["runs"] is None

    with unittest.TestCase().assertRaisesRegex(ValueError, "unsupported outcome report arguments"):
        tool["handler"]({"read_only": True, "sql": "SELECT 1"})
    with unittest.TestCase().assertRaisesRegex(ValueError, "read_only must be true"):
        tool["handler"]({"read_only": False})
    with unittest.TestCase().assertRaisesRegex(ValueError, "invalid board scope"):
        tool["handler"]({"read_only": True, "board": "../evil"})
    with unittest.TestCase().assertRaisesRegex(ValueError, "invalid profile scope"):
        tool["handler"]({"read_only": True, "profile": "../evil"})


def test_http_outcomes_endpoint_contract_and_error_redaction(tmp_path, monkeypatch):
    home = _fixture_home(tmp_path)
    api = _load_plugin_api()
    monkeypatch.setattr(api, "_dashboard_home", lambda: home)

    app = FastAPI()
    app.include_router(api.router, prefix="/api/plugins/hermes-kanban-capacity")
    client = TestClient(app)

    res = client.get("/api/plugins/hermes-kanban-capacity/outcomes?board=board-a")
    assert res.status_code == 200
    body = res.json()
    assert body["error"] is None
    assert body["report"]["schema_id"] == "kanban-outcomes-read-v1"
    assert body["report"]["overall"]["runs"] == 3

    assert client.get("/api/plugins/hermes-kanban-capacity/outcomes?board=../evil").status_code == 400
    assert client.get("/api/plugins/hermes-kanban-capacity/outcomes?usage_profile=../evil").status_code == 400

    lo = _load_module("local_outcomes_test_err", REPO / "local_outcomes.py")

    def _boom(*args, **kwargs):
        raise OSError(f"boom at {home}/secret/kanban.db")

    monkeypatch.setattr(
        api,
        "_load_outcomes",
        lambda: types.SimpleNamespace(
            BOARD_RE=lo.BOARD_RE,
            PROFILE_RE=lo.PROFILE_RE,
            parse_since=lo.parse_since,
            parse_until=lo.parse_until,
            summarise=_boom,
        ),
    )
    err_body = api.get_outcomes()
    assert err_body == {"report": None, "error": "OSError"}
    assert str(home) not in str(err_body)
