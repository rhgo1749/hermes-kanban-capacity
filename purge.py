#!/usr/bin/env python3
"""Scoped purge of Kanban worker run history — the write path.

The read engine (``local_usage.py``) is strictly read-only; this module is the
plugin's single DELETE path. It removes kanban ``task_runs`` rows (run history)
for an explicit scope: board, profile, and/or time range.

Session/token rows are deliberately left alone. The usage report is derived by
joining ``task_runs`` to profile sessions, so removing the runs empties the
report on its own; the profile ``state.db`` sessions carry gateway runtime
ledger rows that a Core delete guard (``sessions_runtime_ledger_delete_guard``)
protects, and this kanban wrapper must not bypass that guard. Dry-run is the
default and opens every database read-only; ``commit=True`` performs the
deletes and returns the rows actually removed.
"""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any, Iterator

SCHEMA_ID = "kanban-usage-purge-v1"

#: SQLite binds at most SQLITE_MAX_VARIABLE_NUMBER placeholders per statement
#: (999 on modern builds); chunk IN-lists well below that.
IN_CHUNK = 500

#: The read engine ships beside this module; load it by path so purge works
#: whether this file is imported as a package member or standalone (the same
#: path-load the dashboard backend uses for local_usage).
_USAGE_FILE = Path(__file__).resolve().parent / "local_usage.py"
_USAGE_MODULE = "hermes_kanban_capacity_local_usage_for_purge"


def _usage():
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


def _connect_read(path: Path) -> sqlite3.Connection:
    """Read-only connection: a dry-run must not create WAL/SHM or touch bytes."""
    if not path.is_file():
        raise ValueError("source database unavailable: " + str(path))
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def _connect_write(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise ValueError("source database unavailable: " + str(path))
    db = sqlite3.connect(path.resolve(), timeout=5)
    db.row_factory = sqlite3.Row
    return db


def _columns(db: sqlite3.Connection, name: str) -> set[str]:
    return {str(row[1]) for row in db.execute("PRAGMA table_info(" + name + ")")}


def _chunks(items: list, size: int = IN_CHUNK) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _delete_in(db: sqlite3.Connection, table: str, column: str, ids: list) -> int:
    total = 0
    for chunk in _chunks(ids):
        placeholders = ",".join("?" for _ in chunk)
        cursor = db.execute(
            "DELETE FROM " + table + " WHERE " + column + " IN (" + placeholders + ")", chunk
        )
        if cursor.rowcount and cursor.rowcount > 0:
            total += cursor.rowcount
    return total


def _time_where(since: int | None, until: int | None) -> tuple[str, list[int]]:
    """SQL window predicate mirroring ``local_usage.read_runs``: ``started_at``
    is primary; ``ended_at`` is the fallback only when ``started_at`` is not
    an integer. Returns ``("", [])`` when unbounded."""
    parts: list[str] = []
    params: list[int] = []
    if since is not None:
        parts.append(
            "((typeof(started_at)='integer' AND started_at >= ?)"
            " OR (typeof(started_at)<>'integer'"
            " AND typeof(ended_at)='integer' AND ended_at >= ?))"
        )
        params.extend((since, since))
    if until is not None:
        parts.append(
            "((typeof(started_at)='integer' AND started_at <= ?)"
            " OR (typeof(started_at)<>'integer'"
            " AND typeof(ended_at)='integer' AND ended_at <= ?))"
        )
        params.extend((until, until))
    return (" WHERE " + " AND ".join(parts) if parts else ""), params


def _scan(home: Path, board: str | None, profile: str | None,
          since: int | None, until: int | None):
    """Read the scoped boards' runs once, read-only.

    Returns ``(target_by_board, board_paths, profiles)``. ``target_by_board``
    holds the purge-target run ids per board (board + time + profile scoped) and
    ``profiles`` the distinct profiles those targets belong to. Only the scoped
    boards are read — a board-scoped purge no longer needs cross-board session
    references because it never touches sessions.
    """
    usage = _usage()
    inventory = usage.boards(home)
    if board is not None:
        if not usage.BOARD_RE.fullmatch(board):
            raise ValueError("invalid board name")
        inventory = [item for item in inventory if item[0] == board]
        if not inventory:
            raise ValueError("board not found")

    target_by_board: dict[str, set[int]] = {}
    board_paths: dict[str, Path] = {}
    profiles: set[str] = set()
    cap = usage.MAX_RUNS_PER_BOARD
    where, params = _time_where(since, until)
    if profile is not None:
        where = where + (" AND " if where else " WHERE ") + "profile = ?"
        params.append(profile)
    for slug, path in inventory:
        board_paths[slug] = path
        with closing(_connect_read(path)) as db:
            available = _columns(db, "task_runs")
            if not {"id", "profile", "started_at", "ended_at"}.issubset(available):
                raise ValueError("task_runs telemetry schema unavailable")
            rows = db.execute(
                "SELECT id, profile FROM task_runs" + where + " ORDER BY id LIMIT ?",
                (*params, cap + 1),
            ).fetchall()
        # The cap bounds the *matching* set (filters pushed into SQL), so a
        # board over the cap can still be trimmed by a narrow scope; an
        # unbounded match over the cap still refuses a partial purge.
        if len(rows) > cap:
            raise ValueError("run count exceeds limit; refusing partial purge")
        targets: set[int] = set()
        for row in rows:
            targets.add(row["id"])
            raw_profile = str(row["profile"] or "")
            if raw_profile:
                profiles.add(raw_profile)
        if targets:
            target_by_board[slug] = targets
    return target_by_board, board_paths, profiles


def _validate_scope(usage, board, profile, since, until) -> None:
    for name, value in (("since", since), ("until", until)):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("invalid " + name + " time bound")
    if since is not None and until is not None and since > until:
        raise ValueError("since must not be greater than until")
    if board is not None and not usage.BOARD_RE.fullmatch(board):
        raise ValueError("invalid board name")
    if profile is not None and not usage.PROFILE_RE.fullmatch(profile):
        raise ValueError("invalid profile name")


def plan(home: Path, board: str | None = None, profile: str | None = None,
         since: int | None = None, until: int | None = None) -> dict[str, Any]:
    """Compute what a purge would delete, without touching any database."""
    usage = _usage()
    _validate_scope(usage, board, profile, since, until)
    target_by_board, _board_paths, profiles = _scan(home, board, profile, since, until)
    return {
        "schema_id": SCHEMA_ID,
        "commit": False,
        "scope": {"board": board, "profile": profile, "since": since, "until": until},
        "boards": sorted(target_by_board),
        "task_runs": sum(len(ids) for ids in target_by_board.values()),
        "profiles": sorted(profiles),
        "errors": [],
    }


def purge(home: Path, board: str | None = None, profile: str | None = None,
          since: int | None = None, until: int | None = None,
          commit: bool = False) -> dict[str, Any]:
    """Dry-run by default; ``commit=True`` performs the deletes.

    On commit the returned ``task_runs`` count is the rows ACTUALLY removed
    (summed ``cursor.rowcount``), not the dry-run estimate. Sessions are never
    touched — see the module docstring. One scan per call; in a committed purge
    a board whose DELETE failed is dropped from ``boards`` so it is not reported
    as purged.
    """
    usage = _usage()
    _validate_scope(usage, board, profile, since, until)
    if not commit:
        return plan(home, board, profile, since, until)

    errors: list[str] = []
    target_by_board, board_paths, profiles = _scan(home, board, profile, since, until)
    deleted_runs = 0
    for slug in sorted(target_by_board):
        ids = sorted(target_by_board[slug])
        try:
            with closing(_connect_write(board_paths[slug])) as db, db:
                deleted_runs += _delete_in(db, "task_runs", "id", ids)
        except (OSError, sqlite3.Error) as exc:
            errors.append(f"{slug}: {type(exc).__name__}: {exc}")
            del target_by_board[slug]
    return {
        "schema_id": SCHEMA_ID,
        "commit": True,
        "scope": {"board": board, "profile": profile, "since": since, "until": until},
        "boards": sorted(target_by_board),
        "task_runs": deleted_runs,
        "profiles": sorted(profiles),
        "errors": errors,
    }