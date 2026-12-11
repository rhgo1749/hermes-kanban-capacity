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
reference set is therefore built from ALL runs, while the purge target is the
time/profile-scoped subset. Dry-run is the default: it reports the counts that
WOULD be deleted and touches nothing.
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

SCHEMA_ID = "kanban-usage-purge-v1"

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


def _connect_write(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise ValueError("source database unavailable: " + str(path))
    db = sqlite3.connect(path.resolve(), timeout=5)
    db.row_factory = sqlite3.Row
    return db


def _columns(db: sqlite3.Connection, name: str) -> set[str]:
    return {str(row[1]) for row in db.execute("PRAGMA table_info(" + name + ")")}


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
    """Read every run in scope's boards once.

    Returns ``(inventory, target_by_board, references)`` where ``references``
    maps ``(profile, session_id)`` to the set of ``(board, run_id)`` keys that
    reference it across ALL runs, and ``target_by_board`` holds the purge-target
    run ids per board (time + profile scoped).
    """
    usage = _usage()
    inventory = usage.boards(home)
    if board is not None:
        inventory = [item for item in inventory if item[0] == board]
        if not inventory:
            raise ValueError("board not found")

    target_by_board: dict[str, set[int]] = {}
    references: dict[tuple[str, str], set[tuple[str, int]]] = {}
    cap = usage.MAX_RUNS_PER_BOARD
    for slug, path in inventory:
        with closing(_connect_write(path)) as db:
            available = _columns(db, "task_runs")
            if not {"id", "profile", "metadata", "started_at", "ended_at"}.issubset(available):
                raise ValueError("task_runs telemetry schema unavailable")
            rows = db.execute(
                "SELECT id, profile, metadata, started_at, ended_at FROM task_runs ORDER BY id"
            ).fetchall()
        if len(rows) > cap:
            raise ValueError("run count exceeds limit; refusing partial purge")
        targets: set[int] = set()
        for row in rows:
            run_id = row["id"]
            raw_profile = str(row["profile"] or "")
            key = (slug, run_id)
            sid = _run_session_id(row["metadata"])
            if sid is not None:
                references.setdefault((raw_profile, sid), set()).add(key)
            in_time = _matches_time(row["started_at"], row["ended_at"], since, until)
            in_profile = profile is None or raw_profile == profile
            if in_time and in_profile:
                targets.add(run_id)
        if targets:
            target_by_board[slug] = targets
    return inventory, target_by_board, references


def _deletable_sessions(references, target_by_board) -> dict[str, list[str]]:
    target_keys = {(slug, rid) for slug, ids in target_by_board.items() for rid in ids}
    deletable: dict[str, list[str]] = {}
    for (prof, sid), keys in references.items():
        if keys and keys.issubset(target_keys):
            deletable.setdefault(prof, []).append(sid)
    return deletable


def plan(home: Path, board: str | None = None, profile: str | None = None,
         since: int | None = None, until: int | None = None) -> dict[str, Any]:
    """Compute what a purge would delete, without touching any database."""
    usage = _usage()
    for name, value in (("since", since), ("until", until)):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("invalid " + name + " time bound")
    if since is not None and until is not None and since > until:
        raise ValueError("since must not be greater than until")
    if board is not None and not usage.BOARD_RE.fullmatch(board):
        raise ValueError("invalid board name")
    if profile is not None and not usage.PROFILE_RE.fullmatch(profile):
        raise ValueError("invalid profile name")

    _inventory, target_by_board, references = _scan(home, board, profile, since, until)
    deletable = _deletable_sessions(references, target_by_board)

    sessions_count = 0
    model_usage_count = 0
    profiles_purged: list[str] = []
    profiles_root = home / "profiles"
    for prof, sids in sorted(deletable.items()):
        state_db = profiles_root / prof / "state.db"
        if not state_db.is_file():
            continue
        with closing(_connect_write(state_db)) as db:
            if "id" not in _columns(db, "sessions"):
                continue
            placeholders = ",".join("?" for _ in sids)
            sessions_count += db.execute(
                "SELECT COUNT(*) FROM sessions WHERE id IN (" + placeholders + ")", sids
            ).fetchone()[0]
            if {"session_id"}.issubset(_columns(db, "session_model_usage")):
                model_usage_count += db.execute(
                    "SELECT COUNT(*) FROM session_model_usage WHERE session_id IN ("
                    + placeholders + ")", sids
                ).fetchone()[0]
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
    """Dry-run by default; ``commit=True`` performs the deletes."""
    result = plan(home, board, profile, since, until)
    if not commit:
        return result

    errors: list[str] = []
    _inventory, target_by_board, references = _scan(home, board, profile, since, until)
    deletable = _deletable_sessions(references, target_by_board)
    inventory = dict(_inventory)

    for slug, ids in target_by_board.items():
        try:
            with closing(_connect_write(inventory[slug])) as db, db:
                placeholders = ",".join("?" for _ in ids)
                db.execute(
                    "DELETE FROM task_runs WHERE id IN (" + placeholders + ")", sorted(ids)
                )
        except (OSError, sqlite3.Error) as exc:
            errors.append(f"{slug}: {type(exc).__name__}: {exc}")

    profiles_root = home / "profiles"
    for prof, sids in sorted(deletable.items()):
        state_db = profiles_root / prof / "state.db"
        if not state_db.is_file():
            continue
        try:
            with closing(_connect_write(state_db)) as db, db:
                placeholders = ",".join("?" for _ in sids)
                if {"session_id"}.issubset(_columns(db, "session_model_usage")):
                    db.execute(
                        "DELETE FROM session_model_usage WHERE session_id IN ("
                        + placeholders + ")", sids
                    )
                db.execute("DELETE FROM sessions WHERE id IN (" + placeholders + ")", sids)
        except (OSError, sqlite3.Error) as exc:
            errors.append(f"{prof}: {type(exc).__name__}: {exc}")

    result["commit"] = True
    result["errors"] = errors
    return result