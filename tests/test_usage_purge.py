"""Contract tests for period-scoped queries and the purge write path (issue #27).

Covers the purge module (dry-run, full/scoped/time-range deletes, safe-session
preservation), the /kanban-usage command wiring (--since/--until window,
--purge dry-run/commit), and the dashboard backend (GET /usage period params,
POST /usage/purge). Only fastapi is required; hermes_cli dependencies are
monkeypatched so the suite runs without the checked-out Core.
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, REPO / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


purge = _load("capacity_purge_test", "purge.py")
commands = _load("capacity_commands_purge_test", "commands.py")


def _fixture_home(path: Path) -> Path:
    home = path
    board = home / "kanban" / "boards" / "b1"
    board.mkdir(parents=True)
    (board / "board.json").write_text('{"archived":false}', encoding="utf-8")
    with closing(sqlite3.connect(board / "kanban.db")) as db, db:
        db.execute(
            "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, profile TEXT, "
            "metadata TEXT, started_at INTEGER, ended_at INTEGER)"
        )
        db.executemany("INSERT INTO task_runs VALUES (?,?,?,?,?)", [
            (1, "p1", '{"worker_session_id":"s-shared"}', 100, 110),
            (2, "p1", '{"worker_session_id":"s-only"}', 120, 130),
            (3, "p2", '{"worker_session_id":"s-other"}', 140, 150),
            (4, "p1", '{"worker_session_id":"s-shared"}', 160, 170),
        ])
    for prof, sids in (("p1", ["s-shared", "s-only"]), ("p2", ["s-other"])):
        d = home / "profiles" / prof
        d.mkdir(parents=True)
        with closing(sqlite3.connect(d / "state.db")) as db, db:
            db.executescript(
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, "
                "billing_provider TEXT, input_tokens INTEGER, output_tokens INTEGER, "
                "cache_read_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER);"
                "CREATE TABLE session_model_usage (session_id TEXT, model TEXT, "
                "billing_provider TEXT, input_tokens INTEGER, output_tokens INTEGER, "
                "cache_read_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER);"
            )
            for sid in sids:
                db.execute("INSERT INTO sessions VALUES (?,'m','pr',10,5,0,0,0)", (sid,))
                db.execute("INSERT INTO session_model_usage VALUES (?,'m','pr',10,5,0,0,0)", (sid,))
    return home


def _fixture_two_boards(path: Path) -> Path:
    """Two boards whose runs reference the SAME session, plus one private run."""
    home = path
    for slug in ("b1", "b2"):
        board = home / "kanban" / "boards" / slug
        board.mkdir(parents=True)
        (board / "board.json").write_text('{"archived":false}', encoding="utf-8")
    with closing(sqlite3.connect(home / "kanban" / "boards" / "b1" / "kanban.db")) as db, db:
        db.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, profile TEXT, metadata TEXT, started_at INTEGER, ended_at INTEGER)")
        db.execute("INSERT INTO task_runs VALUES (1,'p1','{\"worker_session_id\":\"s-shared\"}',100,110)")
    with closing(sqlite3.connect(home / "kanban" / "boards" / "b2" / "kanban.db")) as db, db:
        db.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, profile TEXT, metadata TEXT, started_at INTEGER, ended_at INTEGER)")
        db.execute("INSERT INTO task_runs VALUES (1,'p1','{\"worker_session_id\":\"s-shared\"}',200,210)")
    d = home / "profiles" / "p1"
    d.mkdir(parents=True)
    with closing(sqlite3.connect(d / "state.db")) as db, db:
        db.executescript(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, billing_provider TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER);"
            "CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER, reasoning_tokens INTEGER);"
        )
        db.execute("INSERT INTO sessions VALUES ('s-shared','m','pr',10,5,0,0,0)")
        db.execute("INSERT INTO session_model_usage VALUES ('s-shared','m','pr',10,5,0,0,0)")
    return home


def _count(db_path: Path, table: str) -> int:
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]


class PurgeModuleTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.home = _fixture_home(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_reports_counts_and_touches_nothing(self):
        result = purge.plan(self.home)
        self.assertFalse(result["commit"])
        self.assertEqual(result["task_runs"], 4)
        self.assertEqual(result["sessions"], 3)
        self.assertEqual(sorted(result["profiles"]), ["p1", "p2"])
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 4)

    def test_full_commit_empties_runs_and_sessions(self):
        result = purge.purge(self.home, commit=True)
        self.assertTrue(result["commit"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)
        self.assertEqual(_count(self.home / "profiles" / "p1" / "state.db", "sessions"), 0)
        self.assertEqual(_count(self.home / "profiles" / "p2" / "state.db", "sessions"), 0)

    def test_profile_scope_preserves_out_of_scope(self):
        result = purge.purge(self.home, profile="p2", commit=True)
        self.assertEqual(result["task_runs"], 1)
        self.assertEqual(result["profiles"], ["p2"])
        # Only run 3 (p2) is deleted; runs 1, 2, 4 survive.
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 3)
        # p1's sessions are untouched by a p2-scoped purge.
        self.assertEqual(_count(self.home / "profiles" / "p1" / "state.db", "sessions"), 2)
        self.assertEqual(_count(self.home / "profiles" / "p2" / "state.db", "sessions"), 0)

    def test_time_range_scope(self):
        result = purge.plan(self.home, since=110, until=150)
        # run2 (started 120) and run3 (started 140) fall in the window.
        self.assertEqual(result["task_runs"], 2)

    def test_safe_session_not_deleted_when_surviving_run_references_it(self):
        # Purge only run 1 (s-shared) by time; run 4 also references s-shared and
        # survives, so s-shared must NOT be deleted.
        result = purge.plan(self.home, since=100, until=110)
        self.assertEqual(result["task_runs"], 1)
        self.assertEqual(result["sessions"], 0)  # s-shared still referenced by run 4

    def test_invalid_scope_rejected(self):
        with self.assertRaises(ValueError):
            purge.plan(self.home, board="../evil")
        with self.assertRaises(ValueError):
            purge.plan(self.home, since=200, until=100)

    def test_board_scoped_purge_preserves_shared_session(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            home = _fixture_two_boards(Path(tmp))
            result = purge.purge(home, board="b1", commit=True)
            self.assertEqual(result["task_runs"], 1)  # only b1's run deleted
            self.assertEqual(_count(home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)
            self.assertEqual(_count(home / "kanban" / "boards" / "b2" / "kanban.db", "task_runs"), 1)
            # s-shared is still referenced by b2's run, so it must survive.
            self.assertEqual(_count(home / "profiles" / "p1" / "state.db", "sessions"), 1)

    def test_board_delete_failure_preserves_its_sessions(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            home = _fixture_home(Path(tmp))
            orig = purge._delete_in
            calls = {"n": 0}

            def flaky(db, table, column, ids):
                if table == "task_runs":
                    calls["n"] += 1
                    if calls["n"] == 1:
                        raise OSError("boom")
                return orig(db, table, column, ids)

            with mock.patch.object(purge, "_delete_in", side_effect=flaky):
                result = purge.purge(home, commit=True)
            self.assertEqual(len(result["errors"]), 1)
            self.assertEqual(result["task_runs"], 0)  # actual deleted count, not estimate
            # b1's runs survived, so none of its sessions were purged.
            self.assertEqual(_count(home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 4)
            self.assertEqual(_count(home / "profiles" / "p1" / "state.db", "sessions"), 2)
            self.assertEqual(_count(home / "profiles" / "p2" / "state.db", "sessions"), 1)


class CommandPurgeTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.home = _fixture_home(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_purge_dry_run_then_commit(self):
        with mock.patch.object(commands, "hermes_home", return_value=self.home):
            dry = commands.handle_overview("--purge", summarise=lambda *a: {})
            self.assertIn("would purge", dry)
            self.assertIn("Dry-run only", dry)
            self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 4)
            committed = commands.handle_overview("--purge --yes", summarise=lambda *a: {})
            self.assertIn("purged", committed)
            self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)

    def test_since_until_override_watermark_window(self):
        calls = []

        def summarise(home, board, since, until):
            calls.append((since, until))
            return {"overall": {}, "boards": {}}

        with mock.patch.object(commands, "hermes_home", return_value=self.home), \
             mock.patch.object(commands, "_load_baseline", return_value=999):
            commands.handle_overview("--since 100 --until 150", summarise=summarise)
        self.assertEqual(calls, [(100, 150)])

    def test_usage_error_on_bad_time_bound(self):
        with mock.patch.object(commands, "hermes_home", return_value=self.home):
            reply = commands.handle_overview("--since not-a-time", summarise=lambda *a: {})
        self.assertIn("❌", reply)

    def test_profile_without_purge_is_usage_error(self):
        with mock.patch.object(commands, "hermes_home", return_value=self.home):
            reply = commands.handle_overview("--profile p1", summarise=lambda *a: {})
        self.assertIn("❌", reply)
        self.assertIn("Usage:", reply)

    def test_until_only_does_not_apply_watermark(self):
        calls = []

        def summarise(home, board, since, until):
            calls.append((since, until))
            return {"overall": {}, "boards": {}}

        with mock.patch.object(commands, "hermes_home", return_value=self.home), \
             mock.patch.object(commands, "_load_baseline", return_value=999):
            commands.handle_overview("--until 150", summarise=summarise)
        # Explicit upper bound only: full history capped at until, no watermark.
        self.assertEqual(calls, [(None, 150)])


@unittest.skipUnless(importlib.util.find_spec("fastapi"), "fastapi required")
class BackendPurgeTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        self._tmp = tempfile.TemporaryDirectory()
        self.home = _fixture_home(Path(self._tmp.name))
        api = _load("capacity_plugin_api_purge_test", "dashboard/plugin_api.py")
        self.api = api
        app = FastAPI()
        app.state.auth_required = False
        app.include_router(api.router, prefix="/api/plugins/hermes-kanban-capacity")
        self.client = TestClient(app)
        self._patches = [
            mock.patch.object(api, "_dashboard_home", return_value=self.home),
            mock.patch.object(api, "_runtime_config", return_value={}),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def test_purge_endpoint_dry_run_and_confirm(self):
        prefix = "/api/plugins/hermes-kanban-capacity"
        dry = self.client.post(prefix + "/usage/purge", json={}).json()
        self.assertFalse(dry["commit"])
        self.assertEqual(dry["task_runs"], 4)
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 4)
        done = self.client.post(prefix + "/usage/purge", json={"confirm": True}).json()
        self.assertTrue(done["commit"])
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)

    def test_usage_endpoint_honors_period_params(self):
        prefix = "/api/plugins/hermes-kanban-capacity"
        body = self.client.get(prefix + "/usage?since=130&until=150").json()
        self.assertIsNone(body["error"])
        self.assertEqual(body["report"]["usage_since"], 130)
        self.assertEqual(body["report"]["usage_until"], 150)

    def test_purge_endpoint_rejects_bad_input_with_400(self):
        prefix = "/api/plugins/hermes-kanban-capacity"
        # Unparseable time bound.
        self.assertEqual(self.client.post(prefix + "/usage/purge", json={"since": "not-a-time"}).status_code, 400)
        # Invalid profile scope.
        self.assertEqual(self.client.post(prefix + "/usage/purge", json={"profile": "../evil"}).status_code, 400)
        # since > until (engine ValueError surfaced as 400, not 500).
        self.assertEqual(self.client.post(prefix + "/usage/purge", json={"since": "200", "until": "100"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()