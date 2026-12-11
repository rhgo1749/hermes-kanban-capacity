"""Contract tests for period-scoped queries and the purge write path (issue #27).

The purge deletes kanban ``task_runs`` only — session rows are never touched (a
Core delete guard protects sessions that carry gateway runtime ledger rows).
Covers the purge module (dry-run, full/scoped/time-range deletes, sessions left
alone), the /kanban-usage command wiring (--since/--until window, --purge
dry-run/commit, full-purge watermark reset), the kanban_usage_purge tool, and
the dashboard backend (GET /usage period params + /usage/scopes,
POST /usage/purge). Only fastapi is required; hermes_cli is monkeypatched.
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import tempfile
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


def _load_plugin_package():
    name = "capacity_kanban_usage_purge_under_test"
    spec = importlib.util.spec_from_file_location(
        name, REPO / "__init__.py", submodule_search_locations=[str(REPO)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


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
    return home


def _count(db_path: Path, table: str) -> int:
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]


class PurgeModuleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = _fixture_home(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_reports_counts_and_touches_nothing(self):
        result = purge.plan(self.home)
        self.assertFalse(result["commit"])
        self.assertEqual(result["task_runs"], 4)
        self.assertEqual(sorted(result["profiles"]), ["p1", "p2"])
        self.assertNotIn("sessions", result)
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 4)

    def test_full_commit_deletes_runs_but_not_sessions(self):
        result = purge.purge(self.home, commit=True)
        self.assertTrue(result["commit"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)
        # Sessions are never purged — the Core guard protects them.
        self.assertEqual(_count(self.home / "profiles" / "p1" / "state.db", "sessions"), 2)
        self.assertEqual(_count(self.home / "profiles" / "p2" / "state.db", "sessions"), 1)

    def test_profile_scope_deletes_only_that_profile_runs(self):
        result = purge.purge(self.home, profile="p2", commit=True)
        self.assertEqual(result["task_runs"], 1)
        self.assertEqual(result["profiles"], ["p2"])
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 3)
        self.assertEqual(_count(self.home / "profiles" / "p1" / "state.db", "sessions"), 2)

    def test_time_range_scope(self):
        result = purge.plan(self.home, since=110, until=150)
        self.assertEqual(result["task_runs"], 2)

    def test_board_scoped_purge_only_that_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = _fixture_two_boards(Path(tmp))
            result = purge.purge(home, board="b1", commit=True)
            self.assertEqual(result["task_runs"], 1)
            self.assertEqual(_count(home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)
            self.assertEqual(_count(home / "kanban" / "boards" / "b2" / "kanban.db", "task_runs"), 1)

    def test_board_delete_failure_reports_errors_and_real_count(self):
        orig = purge._delete_in

        def flaky(db, table, column, ids):
            if table == "task_runs":
                raise OSError("boom")
            return orig(db, table, column, ids)

        with mock.patch.object(purge, "_delete_in", side_effect=flaky):
            result = purge.purge(self.home, commit=True)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["task_runs"], 0)  # actual deleted count, not estimate
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 4)

    def test_blank_profile_runs_are_counted_but_not_listed(self):
        db = self.home / "kanban" / "boards" / "b1" / "kanban.db"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("INSERT INTO task_runs VALUES (5, '', '{\"worker_session_id\":\"s-blank\"}', 180, 190)")
            conn.execute("INSERT INTO task_runs VALUES (6, NULL, '{\"worker_session_id\":\"s-null\"}', 200, 210)")
        result = purge.plan(self.home)
        # The blank/NULL-profile runs are still purge targets...
        self.assertEqual(result["task_runs"], 6)
        # ...but an empty/None profile must never leak into the reported list.
        self.assertNotIn("", result["profiles"])
        self.assertNotIn(None, result["profiles"])
        self.assertEqual(sorted(result["profiles"]), ["p1", "p2"])

    def test_invalid_scope_rejected(self):
        with self.assertRaises(ValueError):
            purge.plan(self.home, board="../evil")
        with self.assertRaises(ValueError):
            purge.plan(self.home, since=200, until=100)


class CommandPurgeTests(unittest.TestCase):
    def setUp(self):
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

    def test_full_purge_resets_watermark(self):
        with mock.patch.object(commands, "hermes_home", return_value=self.home), \
             mock.patch.object(commands.time, "time", return_value=1791777600):
            commands.handle_overview("--purge --yes", summarise=lambda *a: {})
        watermark = self.home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
        self.assertTrue(watermark.is_file())
        self.assertEqual(json.loads(watermark.read_text(encoding="utf-8"))["since"], 1791777600)

    def test_partial_purge_preserves_watermark(self):
        with mock.patch.object(commands, "hermes_home", return_value=self.home):
            commands.handle_overview("--purge --profile p1 --yes", summarise=lambda *a: {})
        watermark = self.home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
        self.assertFalse(watermark.is_file())

    def test_failed_full_purge_does_not_reset_watermark(self):
        purge_mod = commands._purge()

        def flaky(db, table, column, ids):
            raise OSError("boom")

        with mock.patch.object(commands, "hermes_home", return_value=self.home), \
             mock.patch.object(purge_mod, "_delete_in", side_effect=flaky):
            commands.handle_overview("--purge --yes", summarise=lambda *a: {})
        watermark = self.home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
        self.assertFalse(watermark.is_file())

    def test_since_until_override_watermark_window(self):
        calls = []

        def summarise(home, board, since, until):
            calls.append((since, until))
            return {"overall": {}, "boards": {}}

        with mock.patch.object(commands, "hermes_home", return_value=self.home), \
             mock.patch.object(commands, "_load_baseline", return_value=999):
            commands.handle_overview("--since 100 --until 150", summarise=summarise)
        self.assertEqual(calls, [(100, 150)])

    def test_until_only_does_not_apply_watermark(self):
        calls = []

        def summarise(home, board, since, until):
            calls.append((since, until))
            return {"overall": {}, "boards": {}}

        with mock.patch.object(commands, "hermes_home", return_value=self.home), \
             mock.patch.object(commands, "_load_baseline", return_value=999):
            commands.handle_overview("--until 150", summarise=summarise)
        self.assertEqual(calls, [(None, 150)])

    def test_datetime_local_bound_parses(self):
        calls = []

        def summarise(home, board, since, until):
            calls.append((since, until))
            return {"overall": {}, "boards": {}}

        with mock.patch.object(commands, "hermes_home", return_value=self.home):
            commands.handle_overview("--since 2026-12-01T10:30", summarise=summarise)
        from datetime import datetime
        self.assertEqual(calls[0][0], int(datetime.strptime("2026-12-01T10:30", "%Y-%m-%dT%H:%M").timestamp()))

    def test_usage_error_on_bad_time_bound(self):
        with mock.patch.object(commands, "hermes_home", return_value=self.home):
            reply = commands.handle_overview("--since not-a-time", summarise=lambda *a: {})
        self.assertIn("❌", reply)

    def test_profile_without_purge_is_usage_error(self):
        with mock.patch.object(commands, "hermes_home", return_value=self.home):
            reply = commands.handle_overview("--profile p1", summarise=lambda *a: {})
        self.assertIn("❌", reply)
        self.assertIn("Usage:", reply)


class ToolPurgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = _fixture_home(Path(self._tmp.name))
        self.plugin = _load_plugin_package()
        self._patch = mock.patch.object(self.plugin.commands, "hermes_home", return_value=self.home)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_purge_tool_dry_run_then_commit(self):
        handler = self.plugin._purge_summary
        dry = json.loads(handler({"board": "b1"}))
        self.assertFalse(dry["commit"])
        self.assertGreater(dry["task_runs"], 0)
        self.assertNotIn("sessions", dry)
        done = json.loads(handler({"board": "b1", "confirm": True}))
        self.assertTrue(done["commit"])
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)

    def test_purge_tool_full_resets_watermark(self):
        json.loads(self.plugin._purge_summary({"confirm": True}))
        watermark = self.home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
        self.assertTrue(watermark.is_file())

    def test_failed_full_purge_does_not_reset_watermark(self):
        purge_mod = self.plugin._purge()

        def flaky(db, table, column, ids):
            raise OSError("boom")

        with mock.patch.object(purge_mod, "_delete_in", side_effect=flaky):
            json.loads(self.plugin._purge_summary({"confirm": True}))
        watermark = self.home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
        self.assertFalse(watermark.is_file())

    def test_purge_tool_rejects_bad_args(self):
        with self.assertRaises(ValueError):
            self.plugin._purge_summary({"board": "../evil"})
        with self.assertRaises(ValueError):
            self.plugin._purge_summary({"read_only": True})


@unittest.skipUnless(importlib.util.find_spec("fastapi"), "fastapi required")
class BackendPurgeTests(unittest.TestCase):
    def setUp(self):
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
        self.assertNotIn("sessions", dry)
        done = self.client.post(prefix + "/usage/purge", json={"confirm": True}).json()
        self.assertTrue(done["commit"])
        self.assertEqual(_count(self.home / "kanban" / "boards" / "b1" / "kanban.db", "task_runs"), 0)

    def test_full_purge_resets_watermark_via_endpoint(self):
        prefix = "/api/plugins/hermes-kanban-capacity"
        self.client.post(prefix + "/usage/purge", json={"confirm": True})
        watermark = self.home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
        self.assertTrue(watermark.is_file())

    def test_scopes_endpoint_lists_boards_and_profiles(self):
        body = self.client.get("/api/plugins/hermes-kanban-capacity/usage/scopes").json()
        self.assertIn("b1", body["boards"])
        self.assertEqual(sorted(body["profiles"]), ["p1", "p2"])

    def test_scopes_endpoint_excludes_non_profile_dirs(self):
        # Hidden/odd directories under profiles/ must not enter the dropdown;
        # choosing one as a purge scope would otherwise 400.
        (self.home / "profiles" / ".hidden").mkdir(parents=True, exist_ok=True)
        (self.home / "profiles" / "bad name").mkdir(parents=True, exist_ok=True)
        body = self.client.get("/api/plugins/hermes-kanban-capacity/usage/scopes").json()
        self.assertEqual(sorted(body["profiles"]), ["p1", "p2"])

    def test_failed_full_purge_does_not_reset_watermark(self):
        prefix = "/api/plugins/hermes-kanban-capacity"
        purge_mod = self.api._load_purge()

        def flaky(db, table, column, ids):
            raise OSError("boom")

        with mock.patch.object(purge_mod, "_delete_in", side_effect=flaky):
            self.client.post(prefix + "/usage/purge", json={"confirm": True})
        watermark = self.home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
        self.assertFalse(watermark.is_file())

    def test_usage_endpoint_honors_period_params(self):
        prefix = "/api/plugins/hermes-kanban-capacity"
        body = self.client.get(prefix + "/usage?since=130&until=150").json()
        self.assertIsNone(body["error"])
        self.assertEqual(body["report"]["usage_since"], 130)
        self.assertEqual(body["report"]["usage_until"], 150)

    def test_purge_endpoint_rejects_bad_input_with_400(self):
        prefix = "/api/plugins/hermes-kanban-capacity"
        self.assertEqual(self.client.post(prefix + "/usage/purge", json={"since": "not-a-time"}).status_code, 400)
        self.assertEqual(self.client.post(prefix + "/usage/purge", json={"profile": "../evil"}).status_code, 400)
        self.assertEqual(self.client.post(prefix + "/usage/purge", json={"since": "200", "until": "100"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()