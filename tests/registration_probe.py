"""Registration probe: the official Hermes loader must load the capacity
plugin exactly once against a disposable HERMES_HOME (stock Core only,
no other plugins, no credentials in the environment).

Executed as a subprocess by tests/test_registration_stock_hermes.py so the
loader's process-global state stays out of the pytest process.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> int:
    home = Path(os.environ["HERMES_HOME"]).resolve()
    repo = Path(__file__).resolve().parents[1]
    if not home.is_dir():
        raise AssertionError(f"disposable home missing: {home}")

    # Deploy the single plugin the same way `hermes plugins install
    # <owner>/<repo>` publishes the repository root (copy only, minus
    # repository-only trees; no config writes beyond the disposable enable
    # list).
    src = repo
    dst = home / "plugins" / "hermes-kanban-capacity"
    dst.parent.mkdir(parents=True, exist_ok=True)
    skip_roots = {".git", ".github", "tests", "docs"}
    for path in sorted(src.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(src)
        if rel.parts and rel.parts[0] in skip_roots:
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())

    (home / "config.yaml").write_text(
        "plugins:\n  enabled:\n    - hermes-kanban-capacity\n",
        encoding="utf-8",
    )

    from hermes_cli.plugins import PluginManager, get_plugin_commands

    manager = PluginManager()
    manager.discover_and_load()
    entries = {entry["key"]: entry for entry in manager.list_plugins()}
    if "kanban-usage" in entries:
        raise AssertionError("retired plugin ID kanban-usage must not load")
    for key in ("hermes-kanban-capacity",):
        entry = entries.get(key)
        if entry is None:
            raise AssertionError(f"plugin not discovered: {key} in {sorted(entries)}")
        if entry.get("error"):
            raise AssertionError(f"plugin load error {key}: {entry['error']}")

    commands = get_plugin_commands()
    usage_cmd = commands.get("kanban-usage")
    if usage_cmd is None:
        raise AssertionError(f"/kanban-usage not registered: {sorted(commands)}")
    if usage_cmd["plugin_key"] != "hermes-kanban-capacity":
        raise AssertionError(f"/kanban-usage owned by {usage_cmd['plugin_key']!r}")
    providers = [name for name, entry in commands.items()
                 if name == "kanban-usage" and entry["plugin_key"] == "hermes-kanban-capacity"]
    if len(providers) != 1:
        raise AssertionError("duplicate /kanban-usage registration")
    if "overview" in commands:
        raise AssertionError("/overview must not survive the rename: the watermark "
                             "has exactly one command writer")

    from tools.registry import registry
    tool_names = set(registry.get_tool_names_for_toolset("kanban_usage"))
    if "kanban_usage_summary" not in tool_names:
        raise AssertionError(f"usage tool not registered in toolset: {sorted(tool_names)}")

    # Catalog rule "no core override" (issue #36): loading the plugin must
    # leave Core's claim boundary untouched. Pool enforcement belongs to an
    # optional host-side adapter; the plugin ships no runtime patching.
    from hermes_cli import kanban_db as kb
    for attr in ("claim_task", "claim_review_task"):
        fn = getattr(kb, attr)
        owner = getattr(fn, "__module__", "") or ""
        if getattr(fn, "_kanban_pool_admission_installed", False) \
                or not owner.startswith("hermes_cli"):
            raise AssertionError(
                f"plugin load rebound core hermes_cli.kanban_db.{attr} "
                f"(module={owner!r}) — runtime Core overrides are not allowed"
            )

    print(json.dumps({
        "plugins": {key: bool(entries[key].get("enabled", True)) for key in
                    ("hermes-kanban-capacity",)},
        "usage_command_plugin_key": usage_cmd["plugin_key"],
        "usage_tool_registered": True,
        "core_claim_boundary_unpatched": True,
            }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
