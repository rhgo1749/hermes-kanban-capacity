"""Kanban Capacity plugin: dashboard tab + /kanban-usage command + usage surface.

One plugin, two control/observation surfaces (merged 2026-11-29 from the
former `kanban-usage` plugin by maintainer decision):

* the capacity dashboard (``dashboard/manifest.json`` + ``plugin_api.py`` +
  prebuilt ``dist/``) — loaded by the dashboard plugin system from this
  directory while the plugin is in ``plugins.enabled``; its API is mounted
  at ``/api/plugins/hermes-kanban-capacity/``;
* the ``/kanban-usage`` direct gateway command (zero LLM turns: Core replies
  with the handler's string directly; renamed from ``/overview`` by explicit
  maintainer decision 2026-11-29);
* the ``kanban_usage_summary`` conversational tool;
* the ``usage-report`` skill contract.

``admission.py`` ships alongside as the pure pool-membership/usage semantics
the dashboard renders ``kanban.worker_resources`` with. The plugin installs
nothing into Core at runtime (Hermes Plugin Catalog rule: no core override,
issue #36); pool enforcement is delegated to an optional host-side gateway
adapter and observed read-only via docs/ENFORCEMENT_MARKER.md.

The engine module is imported lazily on first use so a broken engine copy
never hides the ``/kanban-usage`` command registration; the command and the
tool each fail visibly instead. No Kanban writes, no config changes, no
fabrication on failure.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from . import commands


def _usage() -> Any:
    from . import local_usage

    return local_usage


def _purge() -> Any:
    from . import purge

    return purge


def _overview_handler(ctx: Any):
    """Build the zero-LLM command handler bound to this plugin's context.

    The bridge-provider declaration is read per invocation through the
    official plugin-settings surface (``ctx.get_config``), so a host can
    declare or retire a bridge without a code change here.
    """

    def handler(args: str) -> str:
        return commands.handle_overview(
            args,
            summarise=lambda home, board, since, until: _usage().summarise(home, board, since, until),
            bridge_providers=_bridge_providers(ctx),
        )

    return handler


def _bridge_providers(ctx: Any) -> frozenset[str]:
    """Provider names the host declares as local-transport cloud bridges.

    Malformed or absent settings yield the empty set: no model row is
    marked as an estimate unless the host declared the provider.
    """
    raw = ctx.get_config("bridge_providers", []) or []
    if not isinstance(raw, (list, tuple)):
        return frozenset()
    return frozenset(
        str(v).strip().lower() for v in raw if isinstance(v, str) and str(v).strip()
    )


def _usage_summary(args: dict[str, Any]) -> str:
    """Return only the shared bounded report; never accept a path or SQL."""
    if not isinstance(args, dict) or set(args) - {"read_only", "board", "since", "until"}:
        raise ValueError("unsupported usage report arguments")
    if args.get("read_only") is not True:
        raise ValueError("read_only must be true")
    usage = _usage()
    board = args.get("board")
    if board is not None and (not isinstance(board, str) or not usage.BOARD_RE.fullmatch(board)):
        raise ValueError("invalid board scope")

    bounds: list[int | None] = []
    for key in ("since", "until"):
        value = args.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError("time bounds must be epoch or date strings")
        bounds.append(usage.parse_since(value) if value is not None else None)
    since, until = bounds
    home = commands.aggregation_home()
    try:
        report = usage.summarise(home, board, since, until)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        reason = "report_exceeds_size_limit" if "size limit" in str(exc) else "report_source_unavailable"
        report = usage.unavailable_report(reason, board, since, until)
    return json.dumps(report, ensure_ascii=False, separators=(",", ":"))


def _purge_summary(args: dict[str, Any]) -> str:
    """Write-path usage purge: dry-run unless ``confirm`` is true.

    Deletes kanban ``task_runs`` rows for an explicit scope (board/profile/time);
    session rows are never touched. A FULL purge (empty scope) with ``confirm``
    also moves the aggregation watermark to now, matching the slash command.
    Returns the purge result as JSON.
    """
    if not isinstance(args, dict) or set(args) - {"board", "profile", "since", "until", "confirm"}:
        raise ValueError("unsupported purge arguments")
    usage = _usage()
    board = args.get("board")
    if board is not None and (not isinstance(board, str) or not usage.BOARD_RE.fullmatch(board)):
        raise ValueError("invalid board scope")
    profile = args.get("profile")
    if profile is not None and (not isinstance(profile, str) or not usage.PROFILE_RE.fullmatch(profile)):
        raise ValueError("invalid profile scope")
    bounds: list[int | None] = []
    for key in ("since", "until"):
        value = args.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError("time bounds must be epoch or date strings")
        bounds.append(usage.parse_since(value) if value is not None else None)
    since, until = bounds
    confirm = args.get("confirm") is True
    result = _purge().purge(
        commands.aggregation_home(), board, profile, since, until, commit=confirm
    )
    # 리셋 규칙은 watermark.should_reset이 한 곳에서 판정한다(조건식 복제 제거).
    if confirm and commands._watermark().should_reset(
        {"board": board, "profile": profile, "since": since, "until": until}, result):
        try:
            commands._watermark().store(commands.hermes_home(), int(time.time()))
        except OSError:
            pass
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def register(ctx: Any) -> None:
    """Register the zero-LLM command and the read-only usage surface."""
    ctx.register_command(
        "kanban-usage",
        handler=_overview_handler(ctx),
        description="Read-only Kanban worker token usage by profile and model (--reset=move the aggregation watermark, --full=entire history, --since/--until=bounded window, --purge=delete usage data, dry-run unless --yes)",
        args_hint="[board] [--full|--reset|--json] [--since t] [--until t] | --purge [board] [--profile p] [--since t] [--until t] [--yes]",
    )

    name = "kanban_usage_summary"
    description = (
        "Return bounded, read-only Kanban worker token usage by board/profile/model. "
        "Unavailable observations are not zero; this tool never returns raw sessions or task text."
    )
    ctx.register_tool(
        name=name,
        toolset="kanban_usage",
        handler=_usage_summary,
        description=description,
        schema={
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    "read_only": {"type": "boolean", "const": True},
                    "board": {"type": "string", "description": "Optional exact board slug."},
                    "since": {"type": "string", "description": "Optional inclusive lower time bound (epoch seconds or YYYY-MM-DD)."},
                    "until": {"type": "string", "description": "Optional inclusive upper time bound (epoch seconds or YYYY-MM-DD)."},
                },
                "required": ["read_only"],
                "additionalProperties": False,
            },
        },
        emoji="📊",
    )

    purge_name = "kanban_usage_purge"
    purge_description = (
        "Delete Kanban worker usage run history (task_runs) for an explicit scope "
        "(board/profile/time). Dry-run by default; confirm:true commits. Session rows "
        "are never touched. A full purge (no scope) with confirm also resets the "
        "aggregation watermark to now."
    )
    ctx.register_tool(
        name=purge_name,
        toolset="kanban_usage",
        handler=_purge_summary,
        description=purge_description,
        schema={
            "name": purge_name,
            "description": purge_description,
            "parameters": {
                "type": "object",
                "properties": {
                    "board": {"type": "string", "description": "Optional exact board slug."},
                    "profile": {"type": "string", "description": "Optional exact profile name."},
                    "since": {"type": "string", "description": "Optional inclusive lower time bound (epoch seconds, YYYY-MM-DD, or datetime-local)."},
                    "until": {"type": "string", "description": "Optional inclusive upper time bound (epoch seconds, YYYY-MM-DD, or datetime-local)."},
                    "confirm": {"type": "boolean", "description": "true commits the deletion; omitted or false is a dry-run that returns counts only."},
                },
                "additionalProperties": False,
            },
        },
        emoji="🧹",
    )
    ctx.register_skill(
        "usage-report",
        Path(__file__).parent / "skills" / "usage-report" / "SKILL.md",
        description="Read-only Kanban worker token usage and uncertainty semantics.",
    )


__all__ = ["register"]
