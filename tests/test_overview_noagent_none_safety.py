"""The registered no-agent /kanban-usage renderer must survive v3 None buckets.

The kanban-usage local-usage engine (kanban-usage-read-v2) emits
``total_tokens: None`` for unobserved profile/model buckets. The
/kanban-usage gateway plugin command sorts these buckets, so a None-vs-int
comparison crash would silently degrade the no-agent command into a model
turn (2026-10-19 incident). This test pins the contract.
"""
import importlib.util
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[1]
COMMANDS = REPO / "commands.py"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def v3_shape() -> dict:
    return {
        "usage_since": 1791777600,
        "generated_at": 1791864000,
        "overall": {
            "runs": 4, "known_runs": 2, "unknown_runs": 2, "coverage": "partial",
            "known_only_total_tokens": 100,
            "known_only_input_tokens": 90, "known_only_output_tokens": 10,
            "by_profile": {
                "kanban-main": {"runs": 2, "total_tokens": 100},
                "unknown": {"runs": 2, "total_tokens": None},
            },
            "by_model": {
                "strata/qwen": {"observations": 2, "total_tokens": 100},
                "unknown/gemini": {"observations": 2, "total_tokens": None},
            },
            "missing_reasons": {"worker_session_id_missing": 2},
        },
        "boards": {
            "board-a": {"runs": 2, "known_runs": 1, "known_only_total_tokens": 100,
                    "by_profile": {"kanban-main": {"runs": 1, "total_tokens": 100},
                                   "unknown": {"runs": 1, "total_tokens": None}}},
            "quiet": {"runs": 2, "known_runs": 0, "known_only_total_tokens": None},
        },
    }


class OverviewNoneSafetyTests(unittest.TestCase):
    def test_plugin_renderer_survives_none_buckets(self):
        m = load("capacity_quick_cmds_contract", COMMANDS)
        text = m._render_overview(v3_shape(), None)
        self.assertLess(text.index("kanban-main"), text.index("unknown"))
        self.assertIn("unobserved", text)


if __name__ == "__main__":
    unittest.main()
