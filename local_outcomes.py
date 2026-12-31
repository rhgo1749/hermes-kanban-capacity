"""Bounded read-only structured outcome metrics for Hermes Kanban.

Reuses ``local_usage.py``'s read-only SQLite helpers, scope validation, and
session deduplication rules without altering the byte-pinned
``kanban-usage-read-v3`` report.

Reads only structured columns and stock ``task_events.kind`` literals — never
task titles, bodies, results, run summaries, error prose, or event payloads.
Missing columns, missing session links, and zero-observation aggregates render
as ``null`` (unavailable), never fabricated zeroes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any

SCHEMA_ID = "kanban-outcomes-read-v1"
MAX_EVENTS_PER_BOARD = 20_000
MAX_REPORT_BYTES = 56 * 1024

STATUS_ALLOWLIST = frozenset({
    "done",
    "completed",
    "blocked",
    "crashed",
    "running",
    "failed",
    "timed_out",
    "cancelled",
})
OUTCOME_ALLOWLIST = frozenset({
    "completed",
    "done",
    "blocked",
    "crashed",
    "changes_requested",
    "failed",
    "timed_out",
    "cancelled",
})
EVENT_KINDS = (
    "changes_requested",
    "review_reopened",
    "blocked",
    "crashed",
    "worker_lost",
    "protocol_violation",
    "block_loop_detected",
)

_USAGE_MODULE = "hermes_kanban_capacity_local_usage"
_USAGE_FILE = Path(__file__).resolve().parent / "local_usage.py"


def _load_usage():
    cached = sys.modules.get(_USAGE_MODULE)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_USAGE_MODULE, _USAGE_FILE)
    if spec is None or spec.loader is None:
        raise RuntimeError("usage engine module unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_USAGE_MODULE] = module
    spec.loader.exec_module(module)
    return module


def _is_int(value: object) -> bool:
    return type(value) is int


def _is_nonneg_int(value: object) -> bool:
    return type(value) is int and value >= 0


def _bucket_label(raw: object, allowlist: frozenset[str]) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        return "other"
    norm = raw.strip().lower()
    if not norm:
        return None
    return norm if norm in allowlist else "other"


def _parse_since(value: str) -> int:
    return _load_usage().parse_since(value)


def _parse_until(value: str) -> int:
    return _load_usage().parse_until(value)


parse_since = _parse_since
parse_until = _parse_until


def _board_re():
    return _load_usage().BOARD_RE


def _profile_re():
    return _load_usage().PROFILE_RE


class _LazyRegex:
    def __init__(self, loader):
        self._loader = loader

    def fullmatch(self, value: str):
        return self._loader().fullmatch(value)


BOARD_RE = _LazyRegex(_board_re)
PROFILE_RE = _LazyRegex(_profile_re)


def read_runs_outcomes(
    path: Path,
    since: int | None = None,
    until: int | None = None,
    profile: str | None = None,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Read bounded structured ``task_runs`` columns in read-only mode."""
    usage = _load_usage()
    with closing(usage.connect(path)) as db:
        available = usage.columns(db, "task_runs")
        if not {"id", "profile", "metadata"}.issubset(available):
            raise ValueError("task_runs telemetry schema unavailable")
        names = ("id", "profile", "metadata", "status", "outcome", "started_at", "ended_at")
        where_parts: list[str] = []
        params: list[Any] = []
        if profile is not None:
            where_parts.append("profile = ?")
            params.append(profile)
        if since is not None or until is not None:
            if not {"started_at", "ended_at"}.issubset(available):
                raise ValueError("run time range unavailable; refusing an unfiltered report")
        if since is not None:
            where_parts.append(
                "((typeof(started_at)='integer' AND started_at >= ?)"
                " OR (typeof(started_at)<>'integer'"
                " AND typeof(ended_at)='integer' AND ended_at >= ?))"
            )
            params.extend((since, since))
        if until is not None:
            where_parts.append(
                "((typeof(started_at)='integer' AND started_at <= ?)"
                " OR (typeof(started_at)<>'integer'"
                " AND typeof(ended_at)='integer' AND ended_at <= ?))"
            )
            params.extend((until, until))
        where = " WHERE " + " AND ".join(where_parts) if where_parts else ""
        sql = (
            "SELECT "
            + usage.projection(available, names)
            + " FROM task_runs"
            + where
            + " ORDER BY id LIMIT ?"
        )
        rows = db.execute(sql, (*params, usage.MAX_RUNS_PER_BOARD + 1)).fetchall()
        if len(rows) > usage.MAX_RUNS_PER_BOARD:
            raise ValueError("run count exceeds limit; refusing partial report")
        return [dict(row) for row in rows], available


def read_event_counts(
    path: Path,
    since: int | None = None,
    until: int | None = None,
) -> dict[str, int] | None:
    """Count stock ``task_events.kind`` rows; returns ``None`` if unavailable."""
    usage = _load_usage()
    with closing(usage.connect(path)) as db:
        available = usage.columns(db, "task_events")
        if "kind" not in available:
            return None
        where_parts: list[str] = []
        params: list[Any] = []
        if since is not None or until is not None:
            if "created_at" not in available:
                raise ValueError("event time range unavailable; refusing an unfiltered report")
        if since is not None:
            where_parts.append("typeof(created_at)='integer' AND created_at >= ?")
            params.append(since)
        if until is not None:
            where_parts.append("typeof(created_at)='integer' AND created_at <= ?")
            params.append(until)
        placeholders = ",".join("?" for _ in EVENT_KINDS)
        where_parts.append(f"kind IN ({placeholders})")
        params.extend(EVENT_KINDS)
        where = " WHERE " + " AND ".join(where_parts)
        total_row = db.execute(
            f"SELECT COUNT(*) FROM task_events{where}",
            params,
        ).fetchone()
        total = total_row[0] if total_row is not None else 0
        if total > MAX_EVENTS_PER_BOARD:
            raise ValueError("event count exceeds limit; refusing partial report")
        rows = db.execute(
            f"SELECT kind, COUNT(*) AS cnt FROM task_events{where} GROUP BY kind",
            params,
        ).fetchall()
        counts = {kind: 0 for kind in EVENT_KINDS}
        for row in rows:
            kind = row["kind"]
            if kind in counts and _is_nonneg_int(row["cnt"]):
                counts[kind] = row["cnt"]
        return counts


def read_session_metrics(
    profiles_root: Path,
    profile: str,
    session_id: str,
) -> tuple[dict[str, Any] | None, str]:
    """Read structured model/provider/tool_call_count columns from profile state.db."""
    usage = _load_usage()
    if not usage.PROFILE_RE.fullmatch(profile):
        return None, "invalid_profile"
    path = profiles_root / profile / "state.db"
    try:
        with closing(usage.connect(path)) as db:
            available = usage.columns(db, "sessions")
            if "id" not in available:
                return None, "session_schema_unavailable"
            fields = ("id", "model", "billing_provider", "tool_call_count")
            sql = "SELECT " + usage.projection(available, fields) + " FROM sessions WHERE id=? LIMIT 1"
            row = db.execute(sql, (session_id,)).fetchone()
            if row is None:
                return None, "session_not_found"
            return dict(row), "ok"
    except (OSError, sqlite3.Error, ValueError):
        return None, "session_db_unavailable"


def _new_counter_bucket(has_status: bool, has_outcome: bool) -> dict[str, Any]:
    return {
        "runs": 0,
        "linked_runs": 0,
        "status_observed": has_status,
        "outcome_observed": has_outcome,
        "status_counts": Counter(),
        "outcome_counts": Counter(),
        "duration_runs": 0,
        "duration_seconds": 0,
        "tool_call_runs": 0,
        "tool_call_total": 0,
        "missing_reasons": Counter(),
    }


def _new_scope_bucket(has_status: bool, has_outcome: bool) -> dict[str, Any]:
    base = _new_counter_bucket(has_status, has_outcome)
    base["by_profile"] = {}
    base["by_model"] = {}
    return base


def _record_run(
    target: dict[str, Any],
    *,
    status_label: str | None,
    outcome_label: str | None,
    has_status: bool,
    has_outcome: bool,
    duration_sec: int | None,
    linked: bool,
    missing_reason: str | None,
    tool_calls: int | None,
) -> None:
    target["runs"] += 1
    if has_status:
        target["status_observed"] = True
        if status_label is not None:
            target["status_counts"][status_label] += 1
    if has_outcome:
        target["outcome_observed"] = True
        if outcome_label is not None:
            target["outcome_counts"][outcome_label] += 1
    if duration_sec is not None:
        target["duration_runs"] += 1
        target["duration_seconds"] += duration_sec
    if linked:
        target["linked_runs"] += 1
    elif missing_reason is not None:
        target["missing_reasons"][missing_reason] += 1
    if tool_calls is not None:
        target["tool_call_runs"] += 1
        target["tool_call_total"] += tool_calls


def _finish_metrics(b: dict[str, Any]) -> dict[str, Any]:
    runs = b["runs"]
    linked = b["linked_runs"]
    dur_runs = b["duration_runs"]
    tc_runs = b["tool_call_runs"]
    return {
        "runs": runs,
        "linked_runs": linked,
        "unlinked_runs": runs - linked,
        "coverage": "known" if runs and linked == runs else "partial" if linked else "unavailable",
        "status_counts": dict(sorted(b["status_counts"].items())) if b["status_observed"] else None,
        "outcome_counts": dict(sorted(b["outcome_counts"].items())) if b["outcome_observed"] else None,
        "duration": {
            "observed_runs": dur_runs,
            "total_seconds": b["duration_seconds"] if dur_runs else None,
            "avg_seconds": round(b["duration_seconds"] / dur_runs, 1) if dur_runs else None,
        },
        "tool_calls": {
            "observed_runs": tc_runs,
            "total": b["tool_call_total"] if tc_runs else None,
            "avg": round(b["tool_call_total"] / tc_runs, 1) if tc_runs else None,
        },
        "missing_reasons": dict(sorted(b["missing_reasons"].items())),
    }


def _finish_scope(b: dict[str, Any], events: dict[str, int] | None, events_reason: str | None) -> dict[str, Any]:
    out = _finish_metrics(b)
    out["events"] = events
    if events_reason is not None:
        out["events_unobserved_reason"] = events_reason
    out["by_profile"] = {
        k: _finish_metrics(v) for k, v in sorted(b["by_profile"].items())
    }
    out["by_model"] = {}
    for k, v in sorted(b["by_model"].items()):
        entry = _finish_metrics(v)
        entry["provider"] = v["provider"]
        entry["model"] = v["model"]
        out["by_model"][k] = entry
    return out


def _model_key(usage, provider: object, model: object) -> tuple[str, str, str]:
    clean_p = usage.clean_provider_value(provider)
    clean_m = usage.clean_model_value(model)
    key = f"{clean_p}/{clean_m}" if clean_p else clean_m
    return key, clean_p, clean_m


def summarise(
    home: Path,
    selected_board: str | None = None,
    since: int | None = None,
    until: int | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    """Return bounded read-only structured outcome metrics across non-archived boards."""
    usage = _load_usage()
    for name, value in (("since", since), ("until", until)):
        if value is not None and (not _is_int(value) or value < 0):
            raise ValueError("invalid " + name + " time bound")
    if since is not None and until is not None and since > until:
        raise ValueError("since must not be greater than until")
    profiles_root = home / "profiles"
    inventory = usage.boards(home)
    if selected_board is not None:
        if not usage.BOARD_RE.fullmatch(selected_board):
            raise ValueError("invalid board name")
        inventory = [item for item in inventory if item[0] == selected_board]
        if not inventory:
            raise ValueError("board not found")
    if profile is not None and not usage.PROFILE_RE.fullmatch(profile):
        raise ValueError("invalid profile name")

    overall = _new_scope_bucket(False, False)
    overall_events: dict[str, int] | None = None
    overall_events_reason: str | None = "profile_filter_unsupported" if profile is not None else None
    events_unavailable_boards = 0
    by_board: dict[str, Any] = {}
    counted_sessions: set[tuple[str, str]] = set()

    for slug, path in inventory:
        rows, available = read_runs_outcomes(path, since, until, profile)
        has_status = "status" in available
        has_outcome = "outcome" in available
        board_bucket = _new_scope_bucket(has_status, has_outcome)
        if has_status:
            overall["status_observed"] = True
        if has_outcome:
            overall["outcome_observed"] = True

        if profile is not None:
            board_events = None
            board_events_reason = "profile_filter_unsupported"
        else:
            board_events = read_event_counts(path, since, until)
            board_events_reason = None if board_events is not None else "task_events_unavailable"
            if board_events is not None:
                if overall_events is None:
                    overall_events = {kind: 0 for kind in EVENT_KINDS}
                for kind, cnt in board_events.items():
                    overall_events[kind] += cnt
            else:
                events_unavailable_boards += 1
                if overall_events is None and overall_events_reason is None:
                    overall_events_reason = "task_events_unavailable"

        for run in rows:
            raw_profile = str(run.get("profile") or "")
            display_profile = raw_profile if usage.PROFILE_RE.fullmatch(raw_profile) else "unknown"
            status_label = _bucket_label(run.get("status"), STATUS_ALLOWLIST) if has_status else None
            outcome_label = _bucket_label(run.get("outcome"), OUTCOME_ALLOWLIST) if has_outcome else None
            s_at = run.get("started_at")
            e_at = run.get("ended_at")
            duration_sec = (
                e_at - s_at
                if _is_int(s_at) and _is_int(e_at) and s_at >= 0 and e_at >= s_at
                else None
            )

            try:
                meta = json.loads(run.get("metadata") or "{}")
                if not isinstance(meta, dict):
                    meta = {}
            except (ValueError, TypeError):
                meta = {}
            sid = meta.get("worker_session_id")
            session: dict[str, Any] | None = None
            missing_reason: str | None = None
            if not isinstance(sid, str) or not 1 <= len(sid) <= 256 or any(ord(c) < 32 for c in sid):
                missing_reason = "worker_session_id_missing"
            elif (raw_profile, sid) in counted_sessions:
                missing_reason = "duplicate_worker_session"
            else:
                counted_sessions.add((raw_profile, sid))
                session, read_reason = read_session_metrics(profiles_root, raw_profile, sid)
                if session is None:
                    missing_reason = read_reason

            linked = session is not None
            tool_calls: int | None = None
            if session is not None:
                raw_tc = session.get("tool_call_count")
                if _is_nonneg_int(raw_tc):
                    tool_calls = raw_tc

            for target in (board_bucket, overall):
                _record_run(
                    target,
                    status_label=status_label,
                    outcome_label=outcome_label,
                    has_status=has_status,
                    has_outcome=has_outcome,
                    duration_sec=duration_sec,
                    linked=linked,
                    missing_reason=missing_reason,
                    tool_calls=tool_calls,
                )
                pb = target["by_profile"].setdefault(
                    display_profile, _new_counter_bucket(has_status, has_outcome)
                )
                _record_run(
                    pb,
                    status_label=status_label,
                    outcome_label=outcome_label,
                    has_status=has_status,
                    has_outcome=has_outcome,
                    duration_sec=duration_sec,
                    linked=linked,
                    missing_reason=missing_reason,
                    tool_calls=tool_calls,
                )
                if session is not None:
                    mkey, prov, model = _model_key(
                        usage, session.get("billing_provider"), session.get("model")
                    )
                    mb = target["by_model"].get(mkey)
                    if mb is None:
                        mb = _new_counter_bucket(has_status, has_outcome)
                        mb["provider"] = prov
                        mb["model"] = model
                        target["by_model"][mkey] = mb
                    _record_run(
                        mb,
                        status_label=status_label,
                        outcome_label=outcome_label,
                        has_status=has_status,
                        has_outcome=has_outcome,
                        duration_sec=duration_sec,
                        linked=True,
                        missing_reason=None,
                        tool_calls=tool_calls,
                    )

        by_board[slug] = _finish_scope(board_bucket, board_events, board_events_reason)

    if overall_events is not None:
        overall_events_reason = "partial_task_events" if events_unavailable_boards else None
    overall_summary = _finish_scope(overall, overall_events, overall_events_reason)
    status = "measured" if overall_summary["runs"] > 0 else "unavailable"
    result: dict[str, Any] = {
        "schema_id": SCHEMA_ID,
        "read_only": True,
        "generated_at": int(time.time()),
        "usage_since": since,
        "usage_until": until,
        "board_filter": selected_board,
        "profile_filter": profile,
        "status": status,
        "coverage": overall_summary["coverage"],
        "coverage_note": (
            "Structured task_runs columns, stock task_events.kind counts, and "
            "linked session tool_call_count only; task prose is never parsed, "
            "and unavailable observations are null rather than zero."
        ),
        "overall": overall_summary,
        "boards": by_board,
    }
    if len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("report exceeds size limit")
    return result


def unavailable_report(
    reason: str = "report_source_unavailable",
    selected_board: str | None = None,
    since: int | None = None,
    until: int | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    """Return a typed no-data outcome report without fabricating zeroes."""
    return {
        "schema_id": SCHEMA_ID,
        "read_only": True,
        "generated_at": int(time.time()),
        "usage_since": since,
        "usage_until": until,
        "board_filter": selected_board,
        "profile_filter": profile,
        "status": "unavailable",
        "reason": reason,
        "coverage_note": "The report source was unavailable; missing data is not zero.",
        "overall": {
            "runs": None,
            "linked_runs": None,
            "unlinked_runs": None,
            "coverage": "unavailable",
            "status_counts": None,
            "outcome_counts": None,
            "duration": {"observed_runs": 0, "total_seconds": None, "avg_seconds": None},
            "tool_calls": {"observed_runs": 0, "total": None, "avg": None},
            "missing_reasons": {},
            "events": None,
            "by_profile": {},
            "by_model": {},
        },
        "boards": {},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--board")
    parser.add_argument("--profile")
    parser.add_argument("--since")
    parser.add_argument("--until")
    args = parser.parse_args(argv)
    home = Path(os.environ.get("HERMES_HOME", "").strip() or str(Path.home() / ".hermes"))
    if home.parent.name == "profiles":
        home = home.parent.parent
    try:
        since = parse_since(args.since) if args.since else None
        until = parse_until(args.until) if args.until else None
        result = summarise(home, args.board, since, until, args.profile)
        payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(payload.encode("utf-8")) > MAX_REPORT_BYTES:
            raise ValueError("report exceeds size limit")
        print(payload)
        return 0
    except (ValueError, OSError, sqlite3.Error) as exc:
        print("local outcomes read unavailable: " + str(exc)[:160], file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
