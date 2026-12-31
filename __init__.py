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
* the ``kanban_usage_purge`` conversational tool — a preview-only deletion
  planner: it counts what a scoped delete would remove and never deletes (a
  tool argument is not user approval; commits live in the command/dashboard);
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
from pathlib import Path
from typing import Any

from . import commands


def _usage() -> Any:
    from . import local_usage

    return local_usage


def _outcomes() -> Any:
    from . import local_outcomes

    return local_outcomes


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
        bounds.append(
            (usage.parse_until(value) if key == "until" else usage.parse_since(value))
            if value is not None else None
        )
    since, until = bounds
    home = commands.aggregation_home()
    try:
        report = usage.summarise(home, board, since, until)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        reason = "report_exceeds_size_limit" if "size limit" in str(exc) else "report_source_unavailable"
        report = usage.unavailable_report(reason, board, since, until)
    return json.dumps(report, ensure_ascii=False, separators=(",", ":"))


def _outcomes_summary(args: dict[str, Any]) -> str:
    """Return bounded structured outcome metrics; never accept a path or SQL."""
    if not isinstance(args, dict) or set(args) - {"read_only", "board", "profile", "since", "until"}:
        raise ValueError("unsupported outcome report arguments")
    if args.get("read_only") is not True:
        raise ValueError("read_only must be true")
    outcomes = _outcomes()
    board = args.get("board")
    if board is not None and (not isinstance(board, str) or not outcomes.BOARD_RE.fullmatch(board)):
        raise ValueError("invalid board scope")
    profile = args.get("profile")
    if profile is not None and (not isinstance(profile, str) or not outcomes.PROFILE_RE.fullmatch(profile)):
        raise ValueError("invalid profile scope")

    bounds: list[int | None] = []
    for key in ("since", "until"):
        value = args.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError("time bounds must be epoch or date strings")
        bounds.append(
            (outcomes.parse_until(value) if key == "until" else outcomes.parse_since(value))
            if value is not None else None
        )
    since, until = bounds
    home = commands.aggregation_home()
    try:
        report = outcomes.summarise(home, board, since, until, profile)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        reason = "report_exceeds_size_limit" if "size limit" in str(exc) else "report_source_unavailable"
        report = outcomes.unavailable_report(reason, board, since, until, profile)
    return json.dumps(report, ensure_ascii=False, separators=(",", ":"))


def _purge_summary(args: dict[str, Any]) -> str:
    """Preview-only usage purge planner — this tool never deletes anything.

    Returns what a scoped deletion of kanban ``task_runs`` rows would remove
    (board/profile/time scope); session rows are never in scope anywhere. A
    tool argument is not user approval (upstream review, hermes-agent#168633):
    ``confirm`` never commits — an explicit truthy value is rejected with
    guidance instead of a silent preview — and the aggregation watermark is
    never moved from this tool. Deletion belongs to the user-driven paths
    only: ``/kanban-usage --purge <scope> --yes`` or the dashboard Usage tab
    purge controls, which keep their own confirm-gated commits and full-purge
    watermark reset. Returns the plan (or the rejection) as JSON.
    """
    if not isinstance(args, dict) or set(args) - {"board", "profile", "since", "until", "confirm"}:
        raise ValueError("unsupported purge arguments")
    confirm = args.get("confirm")
    if confirm is not None and confirm is not False:
        # Refuse the commit attempt outright — no database connection, no scan,
        # no watermark write. Echo the requested scope so the caller sees what
        # was asked for next to where deletion actually lives.
        return json.dumps({
            "schema_id": _purge().SCHEMA_ID,
            "commit": False,
            "scope": {"board": args.get("board"), "profile": args.get("profile"),
                      "since": args.get("since"), "until": args.get("until")},
            "boards": [],
            "task_runs": 0,
            "profiles": [],
            "errors": ["confirm is not user approval: kanban_usage_purge is preview-only and never deletes"],
            "guidance": ("Dry-run preview: call again with confirm omitted. Deletion is user-driven only — "
                         "/kanban-usage --purge <scope> --yes, or the dashboard Usage tab purge controls."),
        }, ensure_ascii=False, separators=(",", ":"))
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
        bounds.append(
            (usage.parse_until(value) if key == "until" else usage.parse_since(value))
            if value is not None else None
        )
    since, until = bounds
    # Always dry-run: ``commit`` is unreachable from the tool path — deletion
    # is reserved for the user-driven command and dashboard surfaces.
    result = _purge().purge(
        commands.aggregation_home(), board, profile, since, until, commit=False
    )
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

    outcomes_name = "kanban_outcomes_summary"
    outcomes_description = (
        "Return bounded, read-only Kanban structured outcome metrics (status/outcome counts, "
        "durations, linked session tool_call_count, and stock task_events.kind counts) by "
        "board/profile/model. Task prose is never parsed; unavailable observations are null."
    )
    ctx.register_tool(
        name=outcomes_name,
        toolset="kanban_usage",
        handler=_outcomes_summary,
        description=outcomes_description,
        schema={
            "name": outcomes_name,
            "description": outcomes_description,
            "parameters": {
                "type": "object",
                "properties": {
                    "read_only": {"type": "boolean", "const": True},
                    "board": {"type": "string", "description": "Optional exact board slug."},
                    "profile": {"type": "string", "description": "Optional exact profile name."},
                    "since": {"type": "string", "description": "Optional inclusive lower time bound (epoch seconds or YYYY-MM-DD)."},
                    "until": {"type": "string", "description": "Optional inclusive upper time bound (epoch seconds or YYYY-MM-DD)."},
                },
                "required": ["read_only"],
                "additionalProperties": False,
            },
        },
        emoji="📈",
    )

    purge_name = "kanban_usage_purge"
    purge_description = (
        "Preview-only planner for a scoped deletion of Kanban worker usage run "
        "history (task_runs): returns what the deletion would remove for an "
        "explicit board/profile/time scope and deletes nothing. A tool argument "
        "is never user approval — confirm does not commit (an explicit truthy "
        "confirm is rejected with guidance), and the aggregation watermark is "
        "never moved from this tool. Deletion is user-driven only: "
        "/kanban-usage --purge <scope> --yes or the dashboard Usage tab purge "
        "controls. Session rows are never touched."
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
                    "confirm": {"type": "boolean", "description": "Never commits — this tool is preview-only. A truthy value (e.g. true) is rejected with a guidance message because a tool argument is not user approval; omit it or pass false to receive the dry-run counts."},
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
