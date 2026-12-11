#!/usr/bin/env python3
"""Bounded, scoped purge of Kanban worker usage data — the write path.

The read engine (``local_usage.py``) is strictly read-only; this module is the
plugin's single DELETE path. It removes the two layers a usage report is
derived from for an explicit scope:

* kanban ``task_runs`` rows (run history) in the selected board(s), and
* profile ``sessions`` / ``session_model_usage`` rows (token counts) that the
  purged runs referenced.

A session is deleted only when EVERY run referencing it is itself purged, so a
surviving run never loses its token attribution to a shared session. The
reference set is therefore built from ALL boards' runs (a board-scoped purge
must not strip a session another board still references), while the purge
target is the board/time/profile-scoped subset. Dry-run is the default and
opens every database read-only; ``commit=True`` performs the deletes and
returns the rows actually removed.
"""
from __future__ import annotations

import importlib.util
import json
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


def _count_in(db: sqlite3.Connection, table: str, column: str, ids: list) -> int:
    total = 0
    for chunk in _chunks(ids):
        placeholders = ",".join("?" for _ in chunk)
        total += db.execute(
            "SELECT COUNT(*) FROM " + table + " WHERE " + column + " IN (" + placeholders + ")",
            chunk,
        ).fetchone()[0]
    return total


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


def _matches_time(started: object, ended: object,
                  since: int | None, until: int | None) -> bool:
    """Mirror the read engine's started_at/ended_at window predicate in Python.

    ``started_at`` is primary; ``ended_at`` is the fallback only when
    ``started_at`` is not an integer. A bound of None is unrestricted.
    """
    def side(value: object, bound: int | None, le: bool) -> bool:
        if bound is None:
            return True
        if type(value) is int:
            return value <= bound if le else value >= bound
        return False

    if type(started) is int:
        lo, hi = side(started, since, False), side(started, until, True)
    elif type(ended) is int:
        lo, hi = side(ended, since, False), side(ended, until, True)
    else:
        lo = hi = since is None and until is None
    return lo and hi


def _run_session_id(metadata: object) -> str | None:
    try:
        meta = json.loads(metadata or "{}")
    except (ValueError, TypeError):
        return None
    if not isinstance(meta, dict):
        return None
    sid = meta.get("worker_session_id")
    if isinstance(sid, str) and 1 <= len(sid) <= 256 and not any(ord(c) < 32 for c in sid):
        return sid
    return None


def _scan(home: Path, board: str | None, profile: str | None,
          since: int | None, until: int | None):
    """Read every board's runs once, read-only.

    Returns ``(target_by_board, references, board_paths)``. ``references`` maps
    ``(profile, session_id)`` to the ``(board, run_id)`` keys referencing it
    across ALL boards, so a board-scoped purge never strips a session another
    board still references. ``target_by_board`` holds the purge-target run ids
    per board (board + time + profile scoped).
    """
    usage = _usage()
    inventory = usage.boards(home)
    if board is not None:
        if not usage.BOARD_RE.fullmatch(board):
            raise ValueError("invalid board name")
        if board not in {slug for slug, _ in inventory}:
            raise ValueError("board not found")

    target_by_board: dict[str, set[int]] = {}
    references: dict[tuple[str, str], set[tuple[str, int]]] = {}
    board_paths: dict[str, Path] = {}
    cap = usage.MAX_RUNS_PER_BOARD
    for slug, path in inventory:
        board_paths[slug] = path
        with closing(_connect_read(path)) as db:
            available = _columns(db, "task_runs")
            if not {"id", "profile", "metadata", "started_at", "ended_at"}.issubset(available):
                raise ValueError("task_runs telemetry schema unavailable")
            rows = db.execute(
                "SELECT id, profile, metadata, started_at, ended_at FROM task_runs ORDER BY id"
            ).fetchall()
        if len(rows) > cap:
            raise ValueError("run count exceeds limit; refusing partial purge")
        for row in rows:
            raw_profile = str(row["profile"] or "")
            key = (slug, row["id"])
            sid = _run_session_id(row["metadata"])
            if sid is not None:
                references.setdefault((raw_profile, sid), set()).add(key)
        if board is not None and slug != board:
            continue
        targets: set[int] = set()
        for row in rows:
            raw_profile = str(row["profile"] or "")
            if _matches_time(row["started_at"], row["ended_at"], since, until) \
                    and (profile is None or raw_profile == profile):
                targets.add(row["id"])
        if targets:
            target_by_board[slug] = targets
    return target_by_board, references, board_paths


def _deletable_sessions(references, target_by_board) -> dict[str, list[str]]:
    target_keys = {(slug, rid) for slug, ids in target_by_board.items() for rid in ids}
    deletable: dict[str, list[str]] = {}
    for (prof, sid), keys in references.items():
        if keys and keys.issubset(target_keys):
            deletable.setdefault(prof, []).append(sid)
    return deletable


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
    target_by_board, references, _board_paths = _scan(home, board, profile, since, until)
    deletable = _deletable_sessions(references, target_by_board)

    sessions_count = 0
    model_usage_count = 0
    profiles_purged: list[str] = []
    profiles_root = home / "profiles"
    for prof, sids in sorted(deletable.items()):
        if not usage.PROFILE_RE.fullmatch(prof):
            continue
        state_db = profiles_root / prof / "state.db"
        if not state_db.is_file():
            continue
        with closing(_connect_read(state_db)) as db:
            if "id" not in _columns(db, "sessions"):
                continue
            sessions_count += _count_in(db, "sessions", "id", sids)
            if {"session_id"}.issubset(_columns(db, "session_model_usage")):
                model_usage_count += _count_in(db, "session_model_usage", "session_id", sids)
        profiles_purged.append(prof)

    return {
        "schema_id": SCHEMA_ID,
        "commit": False,
        "scope": {"board": board, "profile": profile, "since": since, "until": until},
        "boards": sorted(target_by_board),
        "task_runs": sum(len(ids) for ids in target_by_board.values()),
        "sessions": sessions_count,
        "session_model_usage_rows": model_usage_count,
        "profiles": profiles_purged,
        "errors": [],
    }


def purge(home: Path, board: str | None = None, profile: str | None = None,
          since: int | None = None, until: int | None = None,
          commit: bool = False) -> dict[str, Any]:
    """Dry-run by default; ``commit=True`` performs the deletes.

    On commit the returned counts are the rows ACTUALLY removed (summed
    ``cursor.rowcount``), not the dry-run estimate. A board whose
    ``DELETE FROM task_runs`` fails has its run ids dropped from the target set
    before sessions are recomputed, so a partially-failed purge never orphans a
    session that a surviving run still references.
    """
    usage = _usage()
    _validate_scope(usage, board, profile, since, until)
    result = plan(home, board, profile, since, until)
    if not commit:
        return result

    errors: list[str] = []
    target_by_board, references, board_paths = _scan(home, board, profile, since, until)

    deleted_runs = 0
    for slug in sorted(target_by_board):
        ids = sorted(target_by_board[slug])
        try:
            with closing(_connect_write(board_paths[slug])) as db, db:
                deleted_runs += _delete_in(db, "task_runs", "id", ids)
        except (OSError, sqlite3.Error) as exc:
            errors.append(f"{slug}: {type(exc).__name__}: {exc}")
            # This board's runs survived; drop them so its sessions are not purged.
            del target_by_board[slug]

    deletable = _deletable_sessions(references, target_by_board)
    deleted_sessions = 0
    deleted_model_rows = 0
    profiles_root = home / "profiles"
    for prof, sids in sorted(deletable.items()):
        if not usage.PROFILE_RE.fullmatch(prof):
            continue
        state_db = profiles_root / prof / "state.db"
        if not state_db.is_file():
            continue
        try:
            with closing(_connect_write(state_db)) as db, db:
                if {"session_id"}.issubset(_columns(db, "session_model_usage")):
                    deleted_model_rows += _delete_in(db, "session_model_usage", "session_id", sids)
                deleted_sessions += _delete_in(db, "sessions", "id", sids)
        except (OSError, sqlite3.Error) as exc:
            errors.append(f"{prof}: {type(exc).__name__}: {exc}")

    result["commit"] = True
    result["task_runs"] = deleted_runs
    result["sessions"] = deleted_sessions
    result["session_model_usage_rows"] = deleted_model_rows
    result["errors"] = errors
    return result