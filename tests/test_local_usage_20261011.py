"""Contract tests for broker-only local token telemetry."""
import hashlib
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).with_name("local_usage_20261011.py")
if not SOURCE.is_file():
    SOURCE = Path(__file__).resolve().parents[1] / "local_usage.py"
spec = importlib.util.spec_from_file_location("local_usage", SOURCE)
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.board_path = self.home / "kanban" / "boards" / "ctrl-hangul"
        self.board_path.mkdir(parents=True)
        (self.board_path / "board.json").write_text('{"archived":false}')
        self.create_runs(self.board_path / "kanban.db", [
            (1, "kanban-developer", '{"worker_session_id":"session-a"}'),
            (2, "kanban-reviewer", '{"worker_session_id":"missing"}'),
            (3, "kanban-developer", '{}'),
            (4, "kanban-developer", '{"worker_session_id":"session-a"}')
        ])
        self.profile = self.home / "profiles" / "kanban-developer"
        self.profile.mkdir(parents=True)
        db = self.profile / "state.db"
        with closing(sqlite3.connect(db)) as c, c:
            c.executescript("""
                CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, billing_provider TEXT,
                    input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                    cache_write_tokens INTEGER, reasoning_tokens INTEGER);
                CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT,
                    input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                    cache_write_tokens INTEGER, reasoning_tokens INTEGER);
                INSERT INTO sessions VALUES ('session-a', 'model-A', 'provider', 120, 30, 0, 0, 2);
                INSERT INTO session_model_usage VALUES ('session-a', 'model-A', 'provider', 120, 30, 0, 0, 2);
            """)
        self.session_db = db
        self.run_db = self.board_path / "kanban.db"

    def create_runs(self, path, rows):
        with closing(sqlite3.connect(path)) as c, c:
            c.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, profile TEXT, metadata TEXT)")
            c.executemany("INSERT INTO task_runs VALUES (?,?,?)", rows)

    def test_non_acp_report_bytes_match_the_pre_acp_baseline(self):
        with patch.object(usage.time, "time", return_value=1793683000):
            report = usage.summarise(self.home)
        payload = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        # Re-pinned at the read/cache rollup fields (schema_id v3): the added
        # read_tokens/write_tokens/cache fields are the only byte change, and
        # they are derived from the same measured rows this fixture already
        # counts (no provider-reported cache split, no ACP join). Prior pins:
        # v2 a2820945b6fc914cabbefc8a6309d0d355560a128284c731bc7dee80d4bdcdfe
        # (ACP bucket separation), v1 38fda943a8a8ce3d6d3d6ee622125ba62ddb79203ff792171a9cbc08c9e5adb4.
        self.assertEqual(
            hashlib.sha256(payload).hexdigest(),
            "0eae03e159357193bf322c3d43e4094e04434fc4effe5e214a2ceb9f6d961a22",
        )

    def test_known_only_and_coverage_and_duplicate_dedup(self):
        results = usage.summarise(self.home)
        item = results["boards"]["ctrl-hangul"]
        self.assertEqual(item["runs"], 4)
        self.assertEqual(item["known_runs"], 1)
        self.assertEqual(item["unknown_runs"], 3)
        self.assertEqual(item["coverage"], "partial")
        self.assertEqual(item["known_only_total_tokens"], 150)
        self.assertEqual(item["by_model"]["provider/model-A"]["total_tokens"], 150)
        self.assertEqual(item["missing_reasons"], {
            "worker_session_id_missing": 1,
            "duplicate_worker_session": 1,
            "session_db_unavailable": 1,
        })
        self.assertNotIn("session-a", json.dumps(results))
        self.assertNotIn('"worker_session_id": "missing"', json.dumps(results))

    def test_zero_usage_is_classified_by_token_columns_and_provider_provenance(self):
        with closing(sqlite3.connect(self.run_db)) as c, c:
            c.executemany("INSERT INTO task_runs VALUES (?,?,?)", [
                (5, "kanban-developer", '{"worker_session_id":"session-no-provider"}'),
                (6, "kanban-developer", '{"worker_session_id":"session-acp"}'),
                (7, "kanban-developer", '{"worker_session_id":"session-cli"}'),
                (8, "kanban-developer", '{"worker_session_id":"session-known-zero"}'),
            ])
        with closing(sqlite3.connect(self.session_db)) as c, c:
            c.executemany("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)", [
                ("session-no-provider", "gemini-3.8-flash-high", None, 0, 0, 0, 0, 0),
                ("session-acp", "gemini-pro-agent", "bridge-acp", 0, 0, 0, 0, 0),
                ("session-cli", "gemini-cli", "bridge-cli", 0, 0, 0, 0, 0),
                ("session-known-zero", "known-empty", "provider", 0, 0, 0, 0, 0),
            ])
            c.executemany("INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?)", [
                ("session-no-provider", "gemini-3.8-flash-high", None, 0, 0, 0, 0, 0),
                ("session-acp", "gemini-pro-agent", "bridge-acp", 0, 0, 0, 0, 0),
                ("session-cli", "gemini-cli", "bridge-cli", 0, 0, 0, 0, 0),
                ("session-known-zero", "known-empty", "provider", 0, 0, 0, 0, 0),
            ])

        result = usage.summarise(self.home)
        overall = result["overall"]
        self.assertEqual(overall["known_runs"], 4)
        self.assertEqual(overall["known_only_total_tokens"], 150)
        self.assertEqual(overall["missing_reasons"], {
            "duplicate_worker_session": 1,
            "session_db_unavailable": 1,
            "worker_session_id_missing": 1,
            "zero_usage_unattributed": 1,
        })
        unattributed = overall["by_model"]["unknown/gemini-3.8-flash-high"]
        self.assertEqual(unattributed["status"], "unavailable")
        self.assertIsNone(unattributed["total_tokens"])
        self.assertEqual(unattributed["missing_reasons"], {"zero_usage_unattributed": 1})
        self.assertEqual(unattributed["usage_provenance"], {"zero_usage_unattributed": 1})
        for key in (
            "bridge-acp/gemini-pro-agent",
            "bridge-cli/gemini-cli",
            "provider/known-empty",
        ):
            with self.subTest(model=key):
                attributed = overall["by_model"][key]
                self.assertEqual(attributed["status"], "measured")
                self.assertEqual(attributed["total_tokens"], 0)
                self.assertEqual(attributed["usage_provenance"], {"zero_usage_attributed": 1})
        self.assertEqual(overall["usage_provenance"], {
            "zero_usage_attributed": 3,
            "zero_usage_unattributed": 1,
        })
        self.assertIn("zero_usage_attributed", result["coverage_note"])
        self.assertIn("zero_usage_unattributed", result["coverage_note"])
        self.assertEqual(overall["context_occupancy"]["status"], "unavailable")
        self.assertIsNone(overall["context_occupancy"]["used"])
        self.assertIsNone(overall["context_occupancy"]["size"])
        serialized = json.dumps(result)
        self.assertNotIn('"unknown/gemini-3.8-flash-high": {"observations": 1, "total_tokens": 0}', serialized)
        self.assertNotIn('"worker_session_id":', serialized)

    def test_bridge_provider_usage_rows_from_state_db_aggregate_as_measured(self):
        # Core-path reception: a bridge adapter that reports its local token
        # estimate through completion.usage lands in state.db like any other
        # provider; the reader aggregates it with no adapter-store join.
        with closing(sqlite3.connect(self.run_db)) as c, c:
            c.execute(
                "INSERT INTO task_runs VALUES (?,?,?)",
                (5, "kanban-developer", json.dumps({"worker_session_id": "session-bridge"})),
            )
        with closing(sqlite3.connect(self.session_db)) as c, c:
            c.execute(
                "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)",
                ("session-bridge", "gemini-4-hydrogen-xhigh", "bridge-acp", 1000, 250, 0, 0, 0),
            )
            c.execute(
                "INSERT INTO session_model_usage VALUES (?,?,?,?,?,?,?,?)",
                ("session-bridge", "gemini-4-hydrogen-xhigh", "bridge-acp", 1000, 250, 0, 0, 0),
            )

        report = usage.summarise(self.home)
        overall = report["overall"]
        self.assertEqual(overall["known_runs"], 2)
        self.assertEqual(overall["known_only_input_tokens"], 1120)
        self.assertEqual(overall["known_only_output_tokens"], 280)
        self.assertEqual(overall["known_only_total_tokens"], 1400)
        row = overall["by_model"]["bridge-acp/gemini-4-hydrogen-xhigh"]
        self.assertEqual(row["status"], "measured")
        self.assertEqual(row["total_tokens"], 1250)
        self.assertNotIn("acp_usage", report)
        self.assertNotIn("known_only_acp_tokens", json.dumps(report))

    def test_token_status_uses_nullability_not_provider_or_model_names(self):
        self.assertEqual(usage.token_status({
            "model": "gemini-3.8-flash-high",
            "billing_provider": None,
            "input_tokens": 0,
            "output_tokens": 0,
        }), ("unavailable", "zero_usage_unattributed"))
        self.assertEqual(usage.token_status({
            "model": "ordinary-model",
            "billing_provider": "any-provider",
            "input_tokens": 0,
            "output_tokens": 0,
        }), ("measured", "zero_usage_attributed"))
        self.assertEqual(usage.token_status({
            "model": "gemini-3.8-flash-high",
            "billing_provider": None,
            "input_tokens": 12,
            "output_tokens": 0,
        }), ("measured", None))
        self.assertEqual(usage.token_status({
            "model": "ordinary-model",
            "billing_provider": "provider",
            "input_tokens": None,
            "output_tokens": 0,
        }), ("unavailable", "incomplete_token_fields"))
        self.assertEqual(usage.token_status({
            "billing_provider": None,
            "input_tokens": None,
            "output_tokens": None,
        }), ("unavailable", "usage_metadata_missing"))
        self.assertEqual(usage.token_status({
            "billing_provider": "provider",
            "input_tokens": -1,
            "output_tokens": 0,
        }), ("unavailable", "incomplete_token_fields"))

    def test_no_mutation_on_file_hash(self):
        before = (hashlib.sha256(self.run_db.read_bytes()).hexdigest(),
                  hashlib.sha256(self.session_db.read_bytes()).hexdigest())
        result = usage.summarise(self.home)
        self.assertTrue(result["read_only"])
        after = (hashlib.sha256(self.run_db.read_bytes()).hexdigest(),
                 hashlib.sha256(self.session_db.read_bytes()).hexdigest())
        self.assertEqual(after, before)

    def test_missing_board_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "board not found"):
            usage.summarise(self.home, "never-found")
        with self.assertRaisesRegex(ValueError, "invalid board"):
            usage.summarise(self.home, "../x")

    def test_invalid_profile_cannot_escape_profiles_root(self):
        outside = self.home / "outside"
        outside.mkdir()
        with closing(sqlite3.connect(outside / "state.db")) as c, c:
            c.executescript("""
                CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, billing_provider TEXT,
                    input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                    cache_write_tokens INTEGER, reasoning_tokens INTEGER);
                INSERT INTO sessions VALUES ('outside-session', 'secret-model', 'provider', 9000, 9000, 0, 0, 0);
            """)
        with closing(sqlite3.connect(self.run_db)) as c, c:
            c.execute("INSERT INTO task_runs VALUES (5, '../outside', '{\"worker_session_id\":\"outside-session\"}')")

        result = usage.summarise(self.home)
        self.assertEqual(result["overall"]["known_only_total_tokens"], 150)
        self.assertEqual(result["overall"]["missing_reasons"]["invalid_profile"], 1)
        serialized = json.dumps(result)
        self.assertNotIn("secret-model", serialized)
        self.assertNotIn("outside-session", serialized)

    def test_excludes_archived_boards(self):
        (self.board_path / "board.json").write_text('{"archived":true}')
        self.assertEqual(usage.summarise(self.home)["boards"], {})

    def test_missing_counts_unavailable_not_zero(self):
        (self.board_path / "board.json").write_text('{"archived":false}')
        with closing(sqlite3.connect(self.run_db)) as c, c:
            c.execute("DELETE FROM task_runs WHERE id=1 OR id=4")
        result = usage.summarise(self.home)
        board = result["boards"]["ctrl-hangul"]
        self.assertIsNone(board["known_only_total_tokens"])
        self.assertEqual(board["coverage"], "unavailable")

    def test_high_volume_refuses_partial_totals(self):
        with closing(sqlite3.connect(self.run_db)) as c, c:
            c.executemany("INSERT INTO task_runs VALUES (?,?,?)",
                          [(i, "kanban-developer", "{}") for i in range(5, 1507)])
        with self.assertRaisesRegex(ValueError, "run count exceeds limit"):
            usage.summarise(self.home)

    def test_cli_no_credential_requirement_and_bad_selector(self):
        # The child must resolve boards from this fixture home exactly. The
        # CLI resolver follows HERMES_HOME, so the fixture pins it to the
        # same home for the subprocess.
        env = {
            **os.environ,
            "HERMES_HOME": str(self.home),
        }
        env.pop("HERMES_KANBAN_DB", None)
        env.pop("HERMES_KANBAN_BOARD", None)
        good = subprocess.run([sys.executable, "-I", str(SOURCE), "--board", "ctrl-hangul"],
                              text=True, capture_output=True, env=env)
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(json.loads(good.stdout)["board_filter"], "ctrl-hangul")
        bad = subprocess.run([sys.executable, "-I", str(SOURCE), "--board", "../../etc"],
                             text=True, capture_output=True, env=env)
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(bad.stdout)


    def test_since_watermark_filters_and_falls_back(self):
        with closing(sqlite3.connect(self.run_db)) as c, c:
            c.execute("ALTER TABLE task_runs ADD COLUMN started_at")
            c.execute("ALTER TABLE task_runs ADD COLUMN ended_at")
            c.execute("UPDATE task_runs SET started_at=100 WHERE id=1")
            c.execute("UPDATE task_runs SET started_at=50 WHERE id=2")
            c.execute("UPDATE task_runs SET started_at='   ', ended_at=200 WHERE id=3")
            c.execute("UPDATE task_runs SET started_at='   ', ended_at=10 WHERE id=4")
        results = usage.summarise(self.home, since=100)
        board = results["boards"]["ctrl-hangul"]
        self.assertEqual(results["schema_id"], "kanban-usage-read-v3")
        self.assertEqual(results["usage_since"], 100)
        self.assertEqual(board["runs"], 2)
        self.assertEqual(board["known_runs"], 1)
        ranged = usage.summarise(self.home, since=100, until=150)
        self.assertEqual(ranged["usage_until"], 150)
        self.assertEqual(ranged["overall"]["runs"], 1)

    def test_requested_range_fails_closed_without_run_timestamps(self):
        with self.assertRaisesRegex(ValueError, "run time range unavailable"):
            usage.summarise(self.home, since=100)
        with self.assertRaisesRegex(ValueError, "since must not be greater than until"):
            usage.summarise(self.home, since=200, until=100)

    def test_parse_since_formats(self):
        from datetime import datetime
        self.assertEqual(usage.parse_since("1791781168"), 1791781168)
        self.assertEqual(usage.parse_since("2026-10-12"),
                         int(datetime.strptime("2026-10-12", "%Y-%m-%d").timestamp()))
        with self.assertRaises(ValueError):
            usage.parse_since("garbage")

    def test_profile_scoped_report_works_over_cap_but_unscoped_refuses(self):
        board_path = self.home / "kanban" / "boards" / "big"
        board_path.mkdir(parents=True)
        (board_path / "board.json").write_text('{"archived":false}')
        rows = [(i, "pbulk", "{}") for i in range(1, 1601)]
        rows += [(1601, "ptarget", "{}"), (1602, "ptarget", "{}")]
        self.create_runs(board_path / "kanban.db", rows)
        result = usage.summarise(self.home, "big", profile="ptarget")
        self.assertEqual(result["overall"]["runs"], 2)
        with self.assertRaises(ValueError):
            usage.summarise(self.home, "big")

    def test_multi_board_unscoped_report_counts_every_board(self):
        # Regression: the loop must not rebind the `profile` scope parameter
        # to a run's display profile, or later boards get silently filtered.
        for slug, rows in (("board-a", [(1, "alice", "{}")]),
                           ("board-b", [(1, "bob", "{}"), (2, "bob", "{}")])):
            board_path = self.home / "kanban" / "boards" / slug
            board_path.mkdir(parents=True)
            (board_path / "board.json").write_text('{"archived":false}')
            self.create_runs(board_path / "kanban.db", rows)
        result = usage.summarise(self.home)
        # 4 runs from the setUp fixture board plus the two boards below.
        self.assertEqual(result["overall"]["runs"], 7)
        self.assertEqual(result["boards"]["board-a"]["runs"], 1)
        self.assertEqual(result["boards"]["board-b"]["runs"], 2)
        self.assertIn("alice", result["overall"]["by_profile"])
        self.assertIn("bob", result["overall"]["by_profile"])

    def test_clean_model_value_rejects_markup_and_spoofing(self):
        self.assertEqual(usage.clean_model_value("gemini-3.8-flash-high"), "gemini-3.8-flash-high")
        self.assertEqual(usage.clean_model_value("strata/qwen3.8-flash-next-strata-iq3-s"),
                         "strata/qwen3.8-flash-next-strata-iq3-s")
        for bad in ("`evil`", "[link](https://example.invalid)", "has space",
                    "line\nbreak", "", None, 42, "x" * 129, "-leading-dash"):
            self.assertEqual(usage.clean_model_value(bad), "unknown", repr(bad))
        self.assertEqual(usage.model_key("`bridge-acp`", "model-A"), "unknown/model-A")
        self.assertEqual(usage.model_key("provider", "[x](y)"), "provider/unknown")
        # A slash in the provider would spoof the bridge segment on split.
        self.assertEqual(usage.model_key("bridge-acp/not-a-bridge", "gpt-4"), "unknown/gpt-4")
        self.assertEqual(usage.clean_provider_value("bridge-acp"), "bridge-acp")
        self.assertEqual(usage.clean_model_value("qwen2.5:7b"), "qwen2.5:7b")

    def test_parse_until_date_only_covers_final_day_and_offsets(self):
        from datetime import datetime, timedelta, timezone
        day = datetime.strptime("2026-10-12", "%Y-%m-%d")
        start = int(day.timestamp())
        # Date-only until = last second of that day, not its midnight.
        self.assertEqual(usage.parse_until("2026-10-12"),
                         int((day + timedelta(days=1)).timestamp()) - 1)
        self.assertEqual(usage.parse_since("2026-10-12"), start)
        # Explicit offsets are honoured (naive forms stay local).
        aware = datetime(2026, 10, 12, 12, 0, tzinfo=timezone(timedelta(hours=9)))
        self.assertEqual(usage.parse_since("2026-10-12T12:00:00+09:00"), int(aware.timestamp()))
        self.assertEqual(usage.parse_until("2026-10-12T12:00:00Z"),
                         int(datetime(2026, 10, 12, 12, 0, tzinfo=timezone.utc).timestamp()))

if __name__ == "__main__":
    unittest.main()
