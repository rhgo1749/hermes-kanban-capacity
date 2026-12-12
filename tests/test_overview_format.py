"""Offline formatting and unchanged command-contract regressions."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "quick_commands",
    Path(__file__).resolve().parents[1] / "commands.py",
)
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


def fixture():
    return {
        "usage_since": 1791777600,
        "generated_at": 1791864000,
        "overall": {
            "runs": 3, "known_runs": 2, "unknown_runs": 1, "coverage": "partial",
            "known_only_total_tokens": 1234567,
            "known_only_input_tokens": 1200000, "known_only_output_tokens": 34567,
            "known_only_read_tokens": 9200000, "known_only_cache_read_tokens": 8000000,
            "by_profile": {"kanban-developer": {"runs": 2, "total_tokens": 1234567,
                                                "read_tokens": 9200000, "write_tokens": 34567}},
            "by_model": {"strata/qwen3.8-flash-next-strata-iq3-s": {
                "observations": 4, "total_tokens": 1234567,
                "read_tokens": 9200000, "write_tokens": 34567,
                "cache_read_tokens": 8000000}},
            "missing_reasons": {"worker_session_id_missing": 1},
        },
        "boards": {
            "active": {"runs": 3, "known_runs": 2, "known_only_total_tokens": 1234567,
                       "known_only_read_tokens": 9200000, "known_only_output_tokens": 34567},
            "unknown": {"runs": 1, "known_runs": 0, "known_only_total_tokens": None},
            "empty": {"runs": 0, "known_runs": 0, "known_only_total_tokens": None},
        },
    }


class OverviewFormatTests(unittest.TestCase):
    def test_mobile_no_table_or_name_truncation(self):
        text = m._render_overview(fixture(), None)
        self.assertNotIn("```", text)
        self.assertNotIn("...", text)
        self.assertIn("qwen3.8-flash-next-strata-iq3-s", text)
        self.assertIn("kanban-developer", text)

    def test_exact_numbers_and_observation_semantics(self):
        text = m._render_overview(fixture(), None)
        self.assertIn("Processed tokens 9,234,567", text)
        self.assertIn("read 9,200,000 · write 34,567", text)
        self.assertIn("4 observations", text)
        self.assertIn("observations may differ from run counts", text)

    def test_measured_cache_split_renders_as_percentage(self):
        text = m._render_overview(fixture(), None)
        self.assertIn("cache hit 87%", text)

    def test_zero_cache_bucket_is_unknown_not_zero_percent(self):
        # A zero cache counter cannot distinguish "no cache used" from
        # "no cache accounting"; it must never render as a measured 0%.
        data = fixture()
        data["overall"]["by_model"]["strata/qwen3.8-flash-next-strata-iq3-s"]["cache_read_tokens"] = 0
        text = m._render_overview(data, None)
        self.assertIn("cache hit unknown", text)
        self.assertNotIn("cache hit 0%", text)

    def test_positive_cache_share_below_one_percent_never_renders_zero(self):
        data = fixture()
        strata = data["overall"]["by_model"]["strata/qwen3.8-flash-next-strata-iq3-s"]
        strata["read_tokens"] = 1_000_000
        strata["cache_read_tokens"] = 100
        text = m._render_overview(data, None)
        self.assertIn("cache hit <1%", text)
        self.assertNotIn("cache hit 0%", text)

    def test_bool_cache_counter_is_unknown_not_a_percentage(self):
        # Numeric guards use type(x) is int (mirroring the engine's
        # valid_token), so a bool can never price a token bucket.
        data = fixture()
        strata = data["overall"]["by_model"]["strata/qwen3.8-flash-next-strata-iq3-s"]
        strata["cache_read_tokens"] = True
        text = m._render_overview(data, None)
        self.assertIn("cache hit unknown", text)

    def test_host_declared_bridge_model_row_is_marked_as_estimate(self):
        # Bridge-provider usage rows are adapter-local estimates routed through
        # the core accounting path; a provider the host declared in the
        # bridge_providers setting renders with the (estimate) marker while
        # undeclared provider rows stay unmarked. The plugin names no
        # third-party adapter itself — the fixture name is arbitrary data.
        # A nonzero cache counter on a bridge row is legacy residue, never a
        # measured split, so the cache hit must still read as unknown.
        data = fixture()
        data["overall"]["by_model"]["mux-bridge/gemini-4-hydrogen-xhigh"] = {
            "observations": 2, "total_tokens": 500000,
            "read_tokens": 450000, "write_tokens": 50000, "cache_read_tokens": 300000,
        }
        text = m._render_overview(data, None, frozenset({"mux-bridge"}))
        self.assertIn("read 450,000 · write 50,000 · cache hit unknown (estimate) · 2 observations", text)
        self.assertIn("cache hit 87%", text)
        self.assertEqual(text.count("(estimate)"), 1)

    def test_removed_bridge_bucket_fields_are_never_rendered(self):
        data = fixture()
        data["overall"]["known_only_acp_tokens"] = 999999999
        data["boards"]["active"]["known_only_acp_tokens"] = 555
        text = m._render_overview(data, None)
        self.assertNotIn("999,999,999", text)
        self.assertNotIn("999999999", text)
        self.assertNotIn("555", text)
        self.assertIn("Processed tokens 9,234,567", text)

    def test_warning_precedes_detail_even_without_reasons(self):
        data = fixture()
        data["overall"]["missing_reasons"] = {}
        text = m._render_overview(data, None)
        self.assertLess(text.index("not zero"), text.index("By profile"))

    def test_unknown_is_not_zero_and_empty_boards_separate(self):
        text = m._render_overview(fixture(), None)
        self.assertIn("read unobserved · write unobserved · observed 0 / runs 1", text)
        self.assertIn("No runs: empty", text)
        self.assertIn("worker session id missing 1", text)

    def test_empty_and_full_scope(self):
        data = {"overall": {"runs": 0, "coverage": "unavailable"}}
        text = m._render_overview(data, None)
        self.assertIn("full history", text)
        self.assertIn("No runs in the aggregation period", text)
        self.assertNotIn("Partial aggregation", text)

    def test_since_board_scope_and_no_input_mutation(self):
        data = fixture()
        before = copy.deepcopy(data)
        text = m._render_overview(data, "active")
        self.assertIn("board active", text)
        self.assertIn("since", text)
        self.assertEqual(data, before)

    def test_unknown_profile_and_model_tokens_sort_after_known(self):
        data = fixture()
        data["overall"]["by_profile"]["unknown-profile"] = {"runs": 1, "total_tokens": None}
        data["overall"]["by_model"]["unknown-modelz"] = {"observations": 1, "total_tokens": None}
        text = m._render_overview(data, None)
        self.assertLess(text.index("kanban-developer"), text.index("unknown-profile"))
        self.assertLess(text.index("qwen3.8-flash-next-strata-iq3-s"), text.index("unknown-modelz"))
        self.assertIn("unobserved", text)

    def test_model_limit_reported(self):
        data = fixture()
        data["overall"]["by_model"] = {f"p/model-{i}": {"observations": 1, "total_tokens": i} for i in range(12)}
        text = m._render_overview(data, None)
        self.assertIn("top 10 by read tokens", text)
        self.assertIn("plus 2 more models omitted", text)
        self.assertEqual(text.count("→ **model-"), 10)

    def test_unknown_reason_retained(self):
        data = fixture()
        data["overall"]["missing_reasons"] = {"new_reason": 1}
        self.assertIn("new_reason 1", m._render_overview(data, None))

    def test_handler_readonly_and_json_unchanged(self):
        data = fixture()
        calls = []

        def summarise(home, board, since, until):
            calls.append((board, since, until))
            return data

        wm = m._watermark()
        with patch.object(wm, "read", return_value={"since": 123, "set_at": None}), \
             patch.object(wm, "store") as save:
            reply = m.handle_overview("active --json", summarise=summarise)
        self.assertEqual(json.loads(reply.removeprefix("```json\n").removesuffix("\n```")), data)
        self.assertEqual(calls, [("active", 123, None)])
        save.assert_not_called()

    def test_full_and_failure_contracts(self):
        def failing(home, board, since, until):
            raise ValueError("reader refused")

        wm = m._watermark()
        with patch.object(wm, "read") as load, \
             patch.object(wm, "store") as save:
            self.assertEqual(
                m.handle_overview("--full", summarise=failing),
                "❌ kanban-usage read failed: reader refused",
            )
        load.assert_not_called()
        save.assert_not_called()

    def test_reset_moves_watermark_then_default_read_starts_there(self):
        # End-to-end through handle_overview with the real watermark file:
        # --reset writes the watermark AND reports from it; the next default
        # read must query from the same saved timestamp (not None/full).
        calls = []

        def summarise(home, board, since, until):
            calls.append(since)
            return fixture()

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(m, "hermes_home", return_value=Path(tmp)), \
             patch.object(m.time, "time", return_value=1791777600):
            reply = m.handle_overview("--reset", summarise=summarise)
            self.assertIn("Aggregation watermark reset", reply)
            self.assertIn("Processed tokens 9,234,567", reply)
            watermark = Path(tmp) / "plugin-data" / "kanban-usage" / "usage-baseline.json"
            self.assertEqual(json.loads(watermark.read_text(encoding="utf-8"))["since"], 1791777600)
            m.handle_overview("", summarise=summarise)
        self.assertEqual(calls, [1791777600, 1791777600])

    def test_warning_survives_existing_reply_limit(self):
        data = fixture()
        data["overall"]["by_profile"] = {"long-profile-" + str(i): {"runs": 1, "total_tokens": i} for i in range(100)}
        text = m._clip(m._render_overview(data, None))
        self.assertLessEqual(len(text), m.MAX_REPLY_CHARS)
        self.assertIn("not zero", text)
        self.assertIn("truncated", text)

    def test_quota_surface_fully_separated_from_repo_plugin(self):
        # /quota was separated to a Hermes-home plugin; this repo plugin must
        # never re-register it.
        plugin_dir = Path(__file__).resolve().parents[1]
        self.assertNotIn("handle_quota", (plugin_dir / "commands.py").read_text(encoding="utf-8"))
        init_src = (plugin_dir / "__init__.py").read_text(encoding="utf-8")
        self.assertNotIn('"quota"', init_src)
        self.assertNotIn("handle_quota", init_src)


if __name__ == "__main__":
    unittest.main()
