"""Stock-Hermes registration: the capacity plugin loads through the official
loader exactly once, with no other plugins installed and no credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]


def test_registration_probe_under_disposable_home(tmp_path):
    env = {
        **os.environ,
        "HERMES_HOME": str(tmp_path),
        "HOME": str(tmp_path),
    }
    for key in ("HERMES_KANBAN_HOME", "HERMES_KANBAN_DB", "HERMES_KANBAN_BOARD",
                "GITHUB_TOKEN", "GH_TOKEN"):
        env.pop(key, None)
    done = subprocess.run(
        [sys.executable, str(REPO / "tests" / "registration_probe.py")],
        capture_output=True, text=True, env=env, timeout=180,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert report["usage_command_plugin_key"] == "hermes-kanban-capacity"
    assert report["usage_tool_registered"] is True
    assert report["plugins"]["hermes-kanban-capacity"] is True
    # Catalog rule "no core override" (issue #36): the stock-loader load
    # left hermes_cli.kanban_db's claim functions untouched.
    assert report["core_claim_boundary_unpatched"] is True
