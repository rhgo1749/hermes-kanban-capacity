#!/usr/bin/env python3
"""Bounded, credential-free, read-only Kanban worker token report.

Shared by the authenticated dashboard overview, plugin skill/tool, and fixed
broker command. Never exports task text, metadata, session ids, or raw DB rows.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any

BOARD_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z")
PROFILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
MAX_BOARDS = 100
MAX_RUNS_PER_BOARD = 1500
FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")


def connect(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise ValueError("source database unavailable")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def columns(db: sqlite3.Connection, name: str) -> set[str]:
    return {str(row[1]) for row in db.execute("PRAGMA table_info(" + name + ")")}


def projection(available: set[str], names: tuple[str, ...]) -> str:
    return ", ".join('"' + key + '"' if key in available else 'NULL AS "' + key + '"' for key in names)


def boards(home: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    if (home / "kanban.db").is_file():
        found.append(("default", home / "kanban.db"))
    root = home / "kanban" / "boards"
    if root.is_dir():
        for directory in sorted(root.iterdir()):
            if not directory.is_dir() or not BOARD_RE.fullmatch(directory.name):
                continue
            marker = directory / "board.json"
            if not marker.is_file():
                continue
            try:
                metadata = json.loads(marker.read_text(encoding="utf-8-sig"))
                if not isinstance(metadata, dict):
                    raise ValueError("invalid board metadata")
            except (OSError, ValueError) as exc:
                raise ValueError("invalid board metadata: " + directory.name) from exc
            if metadata.get("archived") is True:
                continue
            db_path = directory / "kanban.db"
            if not db_path.is_file():
                continue
            found.append((directory.name, db_path))
    if len(found) > MAX_BOARDS:
        raise ValueError("board count exceeds limit; refusing partial report")
    return found


def read_runs(
    path: Path,
    since: int | None = None,
    until: int | None = None,
    profile: str | None = None,
) -> list[dict[str, Any]]:
    with closing(connect(path)) as db:
        available = columns(db, "task_runs")
        if not {"id", "profile", "metadata"}.issubset(available):
            raise ValueError("task_runs telemetry schema unavailable")
        names = ("id", "profile", "metadata")
        where_parts = []
        params: list = []
        if profile is not None:
            # Profile scope is pushed into SQL (like the time window) so the
            # 1,500-run cap bounds the *matching* set: a board over the cap
            # still reports when the scope matches few runs.
            where_parts.append("profile = ?")
            params.append(profile)
        if since is not None or until is not None:
            if not {"started_at", "ended_at"}.issubset(available):
                raise ValueError("run time range unavailable; refusing an unfiltered report")
        if since is not None:
            # Watermark: only runs started (or, failing that, ended) at/after
            # ``since``. typeof() guards dirty rows like started_at='   '.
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
        sql = "SELECT " + projection(available, names) + " FROM task_runs" + where + " ORDER BY id LIMIT ?"
        rows = db.execute(sql, (*params, MAX_RUNS_PER_BOARD + 1)).fetchall()
        if len(rows) > MAX_RUNS_PER_BOARD:
            raise ValueError("run count exceeds limit; refusing partial report")
        return [dict(row) for row in rows]


def read_session(
    root: Path,
    profile: str,
    session_id: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str]:
    if not PROFILE_RE.fullmatch(profile):
        return None, [], "invalid_profile"
    path = root / profile / "state.db"
    try:
        with closing(connect(path)) as db:
            available = columns(db, "sessions")
            if "id" not in available:
                return None, [], "session_schema_unavailable"
            fields = ("id", "model", "billing_provider", *FIELDS)
            sql = "SELECT " + projection(available, fields) + " FROM sessions WHERE id=? LIMIT 1"
            row = db.execute(sql, (session_id,)).fetchone()
            if row is None:
                return None, [], "session_not_found"
            model_rows: list[dict[str, Any]] = []
            mcols = columns(db, "session_model_usage")
            if {"session_id", "model"}.issubset(mcols):
                mfields = ("model", "billing_provider", *FIELDS)
                model_rows = [dict(r) for r in db.execute(
                    "SELECT " + projection(mcols, mfields) +
                    " FROM session_model_usage WHERE session_id=? ORDER BY model,billing_provider",
                    (session_id,),
                )]
            return dict(row), model_rows, "ok"
    except (OSError, sqlite3.Error, ValueError):
        return None, [], "session_db_unavailable"


def valid_token(value: object) -> bool:
    return type(value) is int and value >= 0


def token_status(row: dict[str, Any]) -> tuple[str, str | None]:
    """Classify persisted token values using token completeness and provider nullability."""
    input_tokens, output_tokens = row.get("input_tokens"), row.get("output_tokens")
    provider = row.get("billing_provider")
    both_zero = (
        valid_token(input_tokens) and input_tokens == 0
        and valid_token(output_tokens) and output_tokens == 0
    )
    both_missing = input_tokens is None and output_tokens is None
    if not valid_token(input_tokens) or not valid_token(output_tokens):
        reason = "usage_metadata_missing" if both_missing else "incomplete_token_fields"
        return "unavailable", reason
    if both_zero:
        if provider is None:
            return "unavailable", "zero_usage_unattributed"
        return "measured", "zero_usage_attributed"
    return "measured", None


def context_occupancy() -> dict[str, Any]:
    """Context occupancy is not persisted in the session usage rows this reader owns."""
    return {
        "status": "unavailable",
        "availability": "unavailable",
        "used": None,
        "size": None,
        "observations": 0,
        "known_observations": 0,
        "reason": "response_level_context_telemetry_not_persisted",
    }


def cache_bucket(row: dict[str, Any]) -> tuple[int, int]:
    """Cache buckets are optional per provider; an absent or invalid bucket
    contributes nothing to a sum.  Whether a zero means "no cache used" or
    "no cache accounting" is NOT decidable from the stored rows — consumers
    must render that case as unknown, never as a measured zero."""
    def one(value: object) -> int:
        return value if type(value) is int and value >= 0 else 0
    return one(row.get("cache_read_tokens")), one(row.get("cache_write_tokens"))


def bucket() -> dict[str, Any]:
    return {"runs": 0, "known_runs": 0, "input_tokens": 0, "output_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0,
            "split_known_runs": 0,
            "by_profile": {}, "by_model": {}, "missing_reasons": Counter(),
            "usage_provenance": Counter()}


def model_key(provider: object, model: object) -> str:
    return clean_provider_value(provider) + "/" + clean_model_value(model)


#: Provider identifiers must not contain "/" — renderers split keys on the
#: first slash, so a slash in the provider segment would let a DB value
#: spoof a bridge provider (``bridge-acp/not-a-bridge`` renders as bridge).
PROVIDER_VALUE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+:@-]{0,127}\Z")
#: Model identifiers may contain "/" (nested ids) and ":" (Ollama tags).
MODEL_VALUE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+/@:-]{0,127}\Z")


def _clean_identifier(value: object, pattern: re.Pattern) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        return "unknown"
    return value


def clean_provider_value(value: object) -> str:
    """Reduce a DB-supplied provider value to a safe, slash-free identifier."""
    return _clean_identifier(value, PROVIDER_VALUE_RE)


def clean_model_value(value: object) -> str:
    """Reduce a DB-supplied model value to a safe identifier.

    Values render into Markdown and ``provider/model`` keys, so anything
    outside the identifier allowlist (backticks, brackets, whitespace,
    controls, ...) collapses to ``unknown`` instead of breaking fences,
    forging links, or spoofing a bridge-provider row.
    """
    return _clean_identifier(value, MODEL_VALUE_RE)


def summarise(
    home: Path,
    selected_board: str | None = None,
    since: int | None = None,
    until: int | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    for name, value in (("since", since), ("until", until)):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("invalid " + name + " time bound")
    if since is not None and until is not None and since > until:
        raise ValueError("since must not be greater than until")
    profiles = home / "profiles"
    inventory = boards(home)
    if selected_board is not None:
        if not BOARD_RE.fullmatch(selected_board):
            raise ValueError("invalid board name")
        inventory = [item for item in inventory if item[0] == selected_board]
        if not inventory:
            raise ValueError("board not found")
    # 프로필 스코프는 보드 검증과 같은 스타일로 입력을 거부한다(읽기 전용 필터).
    if profile is not None and not PROFILE_RE.fullmatch(profile):
        raise ValueError("invalid profile name")
    overall = bucket()
    by_board = {}
    counted_sessions: set[tuple[str, str]] = set()
    for slug, path in inventory:
        board = bucket()
        for run in read_runs(path, since, until, profile):
            raw_profile = str(run.get("profile") or "")
            # Display bucket key only — never rebind the `profile` parameter:
            # it is the scope passed to read_runs for every board.
            display_profile = raw_profile if PROFILE_RE.fullmatch(raw_profile) else "unknown"
            session, models = None, []
            try:
                meta = json.loads(run.get("metadata") or "{}")
                if not isinstance(meta, dict):
                    meta = {}
            except (ValueError, TypeError):
                meta = {}
            sid = meta.get("worker_session_id")
            if not isinstance(sid, str) or not 1 <= len(sid) <= 256 or any(ord(c) < 32 for c in sid):
                reason = "worker_session_id_missing"
            elif (raw_profile, sid) in counted_sessions:
                reason = "duplicate_worker_session"
            else:
                # A session may be referenced by multiple runs; never charge it twice.
                counted_sessions.add((raw_profile, sid))
                session, models, reason = read_session(profiles, raw_profile, sid)
                if session is not None:
                    status, usage_reason = token_status(session)
                    if status == "measured":
                        reason = None
                    else:
                        reason = usage_reason or "incomplete_token_fields"
            for target in (board, overall):
                target["runs"] += 1
                profile_bucket = target["by_profile"].setdefault(display_profile, {
                    "runs": 0, "known_runs": 0, "total_tokens": 0,
                    "read_tokens": 0, "write_tokens": 0,
                    "split_known_runs": 0,
                    "missing_reasons": Counter(),
                })
                profile_bucket["runs"] += 1
                if session is not None and reason is None:
                    target["known_runs"] += 1
                    profile_bucket["known_runs"] += 1
                    tokens = session["input_tokens"] + session["output_tokens"]
                    target["split_known_runs"] += 1
                    profile_bucket["split_known_runs"] += 1
                    target["input_tokens"] += session["input_tokens"]
                    target["output_tokens"] += session["output_tokens"]
                    profile_bucket["total_tokens"] += tokens
                    session_cache_read, session_cache_write = cache_bucket(session)
                    target["cache_read_tokens"] += session_cache_read
                    target["cache_write_tokens"] += session_cache_write
                    profile_bucket["read_tokens"] += (
                        session["input_tokens"] + session_cache_read + session_cache_write)
                    profile_bucket["write_tokens"] += session["output_tokens"]
                else:
                    target["missing_reasons"][reason] += 1
                    profile_bucket["missing_reasons"][reason] += 1
                # Source model rows are authoritative when present; do not
                # mislabel an entire mixed-model session as one model.
                sources = models if models else ([session] if session is not None else [])
                for source in sources:
                    status, model_reason = token_status(source)
                    key = model_key(source.get("billing_provider"), source.get("model"))
                    model_bucket = target["by_model"].setdefault(key, {
                        "provider": clean_provider_value(source.get("billing_provider")),
                        "model": clean_model_value(source.get("model")),
                        "observations": 0,
                        "known_observations": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cache_read_tokens": 0,
                        "cache_write_tokens": 0,
                        "split_known_observations": 0,
                        "missing_reasons": Counter(),
                        "usage_provenance": Counter(),
                    })
                    model_bucket["observations"] += 1
                    if model_reason in ("zero_usage_attributed", "zero_usage_unattributed"):
                        target["usage_provenance"][model_reason] += 1
                        model_bucket["usage_provenance"][model_reason] += 1
                    if status == "measured":
                        model_bucket["known_observations"] += 1
                        model_bucket["split_known_observations"] += 1
                        model_bucket["input_tokens"] += source["input_tokens"]
                        model_bucket["output_tokens"] += source["output_tokens"]
                        model_cache_read, model_cache_write = cache_bucket(source)
                        model_bucket["cache_read_tokens"] += model_cache_read
                        model_bucket["cache_write_tokens"] += model_cache_write
                    else:
                        model_bucket["missing_reasons"][model_reason or "incomplete_token_fields"] += 1
        by_board[slug] = finish(board)
    overall_summary = finish(overall)
    coverage_note = (
        "Measured input/output token totals exclude unavailable observations; "
        "unavailable is not zero and context occupancy is separate."
    )
    usage_provenance = overall_summary.get("usage_provenance", {})
    if usage_provenance.get("zero_usage_attributed") or usage_provenance.get("zero_usage_unattributed"):
        coverage_note += (
            " Zero-token observations with non-NULL billing_provider are measured "
            "as attributed zero (zero_usage_attributed); zero-token observations "
            "with NULL billing_provider are unavailable (zero_usage_unattributed)."
        )
    result: dict[str, Any] = {
        "schema_id": "kanban-usage-read-v3",
        "read_only": True,
        "generated_at": int(time.time()),
        "usage_since": since,
        "usage_until": until,
        "board_filter": selected_board,
        "status": overall_summary["status"],
        "coverage": overall_summary["coverage"],
        "coverage_note": coverage_note,
        "context_occupancy": context_occupancy(),
        "overall": overall_summary,
        "boards": by_board,
    }
    report_provenance = {}
    if usage_provenance.get("zero_usage_attributed") or usage_provenance.get("zero_usage_unattributed"):
        report_provenance.update({
            reason: usage_provenance.get(reason, 0)
            for reason in ("zero_usage_attributed", "zero_usage_unattributed")
        })
    if report_provenance:
        result["usage_provenance"] = report_provenance
    if len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 56 * 1024:
        raise ValueError("report exceeds size limit")
    return result


def finish(record: dict[str, Any]) -> dict[str, Any]:
    runs, known = record["runs"], record["known_runs"]
    total_tokens = record["input_tokens"] + record["output_tokens"]
    result: dict[str, Any] = {
        "runs": runs, "known_runs": known, "unknown_runs": runs - known,
        "coverage": "known" if runs and known == runs else "partial" if known else "unavailable",
        "status": "measured" if known else "unavailable",
        "known_only_total_tokens": total_tokens if record["split_known_runs"] else None,
        "known_only_input_tokens": record["input_tokens"] if record["split_known_runs"] else None,
        "known_only_output_tokens": record["output_tokens"] if record["split_known_runs"] else None,
        "known_only_read_tokens": (
            record["input_tokens"] + record["cache_read_tokens"] + record["cache_write_tokens"]
            if record["split_known_runs"] else None),
        "known_only_cache_read_tokens": (
            record["cache_read_tokens"] if record["split_known_runs"] else None),
        "by_profile": {},
        "by_model": {},
        "missing_reasons": dict(sorted(record["missing_reasons"].items())),
        "context_occupancy": context_occupancy(),
    }
    if record["usage_provenance"]:
        result["usage_provenance"] = dict(sorted(record["usage_provenance"].items()))
    for key, value in sorted(record["by_profile"].items()):
        coverage = "known" if value["runs"] and value["known_runs"] == value["runs"] else "partial" if value["known_runs"] else "unavailable"
        result["by_profile"][key] = {
            "runs": value["runs"],
            "known_runs": value["known_runs"],
            "unknown_runs": value["runs"] - value["known_runs"],
            "coverage": coverage,
            "status": "measured" if value["known_runs"] else "unavailable",
            "known_only_total_tokens": value["total_tokens"] if value["split_known_runs"] else None,
            "total_tokens": value["total_tokens"] if value["split_known_runs"] else None,
            "read_tokens": value["read_tokens"] if value["split_known_runs"] else None,
            "write_tokens": value["write_tokens"] if value["split_known_runs"] else None,
            "missing_reasons": dict(sorted(value["missing_reasons"].items())),
        }
    for key, value in sorted(record["by_model"].items()):
        observations, known_observations = value["observations"], value["known_observations"]
        coverage = "known" if observations and known_observations == observations else "partial" if known_observations else "unavailable"
        total = (
            value["input_tokens"] + value["output_tokens"]
            if value["split_known_observations"] else None
        )
        result["by_model"][key] = {
            "provider": value["provider"],
            "model": value["model"],
            "observations": observations,
            "known_observations": known_observations,
            "coverage": coverage,
            "status": "measured" if known_observations else "unavailable",
            "known_only_total_tokens": total,
            "total_tokens": total,
            "read_tokens": (
                value["input_tokens"] + value["cache_read_tokens"] + value["cache_write_tokens"]
                if value["split_known_observations"] else None),
            "write_tokens": value["output_tokens"] if value["split_known_observations"] else None,
            "cache_read_tokens": (
                value["cache_read_tokens"] if value["split_known_observations"] else None),
            "missing_reasons": dict(sorted(value["missing_reasons"].items())),
        }
        if value["usage_provenance"]:
            result["by_model"][key]["usage_provenance"] = dict(
                sorted(value["usage_provenance"].items())
            )
    return result


def unavailable_report(
    reason: str = "report_source_unavailable",
    selected_board: str | None = None,
    since: int | None = None,
    until: int | None = None,
) -> dict[str, Any]:
    """Return a typed no-data report without presenting missing reads as empty totals."""
    occupancy = context_occupancy()
    return {
        "schema_id": "kanban-usage-read-v3",
        "read_only": True,
        "generated_at": int(time.time()),
        "usage_since": since,
        "usage_until": until,
        "board_filter": selected_board,
        "status": "unavailable",
        "reason": reason,
        "coverage_note": "The report source was unavailable; missing data is not zero.",
        "context_occupancy": occupancy,
        "overall": {
            "runs": None,
            "known_runs": None,
            "unknown_runs": None,
            "coverage": "unavailable",
            "status": "unavailable",
            "known_only_total_tokens": None,
            "known_only_input_tokens": None,
            "known_only_output_tokens": None,
            "known_only_read_tokens": None,
            "known_only_cache_read_tokens": None,
            "by_profile": {},
            "by_model": {},
            "missing_reasons": {},
            "context_occupancy": occupancy,
        },
        "boards": {},
    }


def _parse_timestamp(value: str, *, end_of_day: bool) -> int:
    """Parse an epoch / date / datetime bound to epoch seconds.

    Date-only values mean start-of-day for a lower bound and the last
    second of the day for an upper bound (``end_of_day``). Datetime forms
    may carry a timezone offset (``Z`` or ``+HH:MM``); naive values are
    local time, matching the previous ``strptime`` behaviour.
    """
    from datetime import datetime as _dt, timedelta as _td

    value = value.strip()
    if value.isdigit():
        return int(value)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        day = _dt.strptime(value, "%Y-%m-%d")
        if end_of_day:
            day += _td(days=1)
            return int(day.timestamp()) - 1
        return int(day.timestamp())
    try:
        parsed = _dt.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        parsed = None
    if parsed is None:
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
            try:
                parsed = _dt.strptime(value, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        raise ValueError(
            "invalid time bound (epoch seconds, YYYY-MM-DD, or ISO-8601 datetime)"
        )
    return int(parsed.timestamp())


def parse_since(value: str) -> int:
    """Inclusive lower bound: a date-only value means start of that day."""
    return _parse_timestamp(value, end_of_day=False)


def parse_until(value: str) -> int:
    """Inclusive upper bound: a date-only value covers the whole final day."""
    return _parse_timestamp(value, end_of_day=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--board")
    parser.add_argument("--since", help="watermark: only runs started at/after this time (epoch or date)")
    parser.add_argument("--until", help="upper bound: only runs started at/before this time (epoch or date)")
    args = parser.parse_args(argv)
    home = Path(os.environ.get("HERMES_HOME", "").strip() or str(Path.home() / ".hermes"))
    if home.parent.name == "profiles":
        home = home.parent.parent
    try:
        since = parse_since(args.since) if args.since else None
        until = parse_until(args.until) if args.until else None
        result = summarise(home, args.board, since, until)
        payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(payload.encode("utf-8")) > 56 * 1024:
            raise ValueError("report exceeds size limit")
        print(payload)
        return 0
    except (ValueError, OSError, sqlite3.Error) as exc:
        print("local usage read unavailable: " + str(exc)[:160], file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
