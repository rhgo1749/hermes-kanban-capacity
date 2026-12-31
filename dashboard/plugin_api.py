"""hermes-kanban-capacity — Kanban worker-concurrency control surface (Issue #60).

This backend exposes two endpoints on the core dashboard plugin mount
(``/api/plugins/hermes-kanban-capacity/``):

* ``GET  /limits`` — per-key ``{key, saved, effective, restart_required,
  reason}`` plus usage (per pool, per backend class, per profile, global
  total) computed from the claim-time running-task classification, plus an
  ``enforcement`` block: pool-adapter marker observation (never inferred
  from config — see docs/ENFORCEMENT_MARKER.md).
* ``PATCH /limits`` — one ``{key, value}`` write, whitelist-enforced, through
  the canonical ``hermes_cli.config`` writer chain.

Two independent enforcement layers must never be conflated:

1. Pool capacity (``kanban.worker_resources.<pool>.capacity``): stock Hermes
   Core has no reader for the key, and this plugin ships no runtime Core
   patching (Hermes Plugin Catalog rule: no core override, issue #36).
   Enforcement belongs to an optional host-side admission
   adapter installed outside this repository. The dashboard derives the
   enforcement state (``verified`` / ``degraded`` / ``disabled`` /
   ``unverified``) ONLY from adapter instance markers
   (``<HERMES_HOME>[/profiles/<p>]/plugin-data/kanban-pool-admission/
   instances/*.json``, contract in docs/ENFORCEMENT_MARKER.md) probed for
   process liveness via ``/proc`` — never from the saved YAML. Pool usage
   DISPLAY counts running tasks with this plugin's pool membership semantics
   (``admission.py``: running tasks across every board DB, classified by
   glob + active-model backend — the same rules an adapter applies), never
   from saved YAML or raw process counts; local/cloud pools may deliberately
   share assignee globs and are split by backend classification, not by
   summing to the global cap.
2. Core gateway dispatcher settings
   (``gateway/kanban_watchers_dispatcher.py``). The three concurrency caps
   changed regime in Hermes Agent v0.23.6 (core commit e1040f3c07, tracked
   as NousResearch/hermes-agent#162108; v1.0.0 inherits it): the dispatcher
   re-reads ``kanban.max_in_progress``, ``kanban.max_in_progress_per_profile``
   and ``kanban.max_spawn`` on every tick (``_KanbanDispatcher.refresh_caps``
   consuming ``_LIVE_CAP_PARSERS``), so a saved cap is enforced from the next
   tick on without a gateway restart. ``_live_caps_supported`` gates which
   regime the RUNNING core has and fails closed to the boot-loaded regime on
   any unknown identity: v0.23.6+ publishes the saved cap as ``effective``
   with ``restart_required = false``; the supported floor (v0.23.5)
   boot-loads all six keys once and there is NO public seam to the
   boot-loaded values (verified negative), so ``effective`` stays ``null``
   with ``restart_required = true`` unless the dispatcher lock holder's boot
   copy proves identical to the saved section (the ``boot_fresh``
   observation). The three dispatcher-timing keys stay boot-loaded in every
   supported version. An effective value is never fabricated from the saved
   YAML in either regime.

Writes go only through the public ``hermes_cli.config.save_config``
writer (``merge_existing=True``), which acquires Core's config lock, enforces
managed-key handling, deep-merges under the existing ``config.yaml``, and
performs an atomic replace, guarded by a strict whitelist and existing-pool
check. Rejected writes touch the config file zero times.

The core identity gate (host -> cookie/token -> enabled middleware)
authenticates but does not authorize mutation, so ``PATCH`` re-asserts a
verified identity within that existing local-operator boundary. No new
tokens, headers, credential surfaces, schedulers, polling loops or shadow
settings stores are introduced. Local + cloud pool capacity never overrides
the global boot cap: the layers stay independent in every response.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional

from fastapi import APIRouter, Body, HTTPException, Request

router = APIRouter()

# ---------------------------------------------------------------------------
# Whitelist + per-key semantics (Issue #60 binding decisions)
# ---------------------------------------------------------------------------

#: Core gateway dispatcher keys. Under Hermes Agent < v0.23.6 all six land in
#: the boot-loaded ``_DispatcherSettings`` and saved != effective until a
#: restart; v0.23.6+ re-reads the three concurrency caps every dispatcher
#: tick (``_LIVE_CAP_PARSERS`` consumed by ``_KanbanDispatcher.refresh_caps``,
#: NousResearch/hermes-agent#162108) while the three timing keys stay
#: boot-loaded. ``_live_caps_supported`` decides which regime applies.
GLOBAL_LIMIT_KEYS: tuple[str, ...] = (
    "kanban.max_in_progress",
    "kanban.max_in_progress_per_profile",
    "kanban.max_spawn",
    "kanban.dispatch_interval_seconds",
    "kanban.failure_limit",
    "kanban.dispatch_stale_timeout_seconds",
)

#: The three concurrency caps a v0.23.6+ dispatcher re-reads every tick.
#: Exactly the keys of Core's ``_LIVE_CAP_PARSERS`` — the timing keys are
#: deliberately absent (they need a restart in every supported version).
LIVE_CAP_KEYS: frozenset = frozenset({
    "kanban.max_in_progress",
    "kanban.max_in_progress_per_profile",
    "kanban.max_spawn",
})

#: Minimum running-core version with the per-tick cap re-read: introduced in
#: Hermes Agent v0.23.6 (core commit e1040f3c07, 2026-11-12; tracked as
#: NousResearch/hermes-agent#162108). v0.23.5 — the plugin's compatibility
#: floor — still boot-loads the caps, so the boundary is the floor + 1.
LIVE_CAP_MIN_VERSION = "0.23.6"

# Per-key minimums for whitelisted writes. ``dispatch_stale_timeout_seconds``
# is the only key where 0 is a meaningful value (Core: "0 disables stale
# detection", kanban_db_dispatch._find_stale_tasks); every other whitelisted
# key must be >= 1. Note all three timing keys carry concrete values in
# Core's DEFAULT_CONFIG (60 / 2 / 14400), which ``load_config()`` merges —
# so their ``saved`` is never None and no unset-default machinery is needed.
KEY_MINIMUMS: dict[str, int] = {"kanban.dispatch_stale_timeout_seconds": 0}

# Per-key maximums for whitelisted writes: an unbounded integer would
# effectively disable the bound the setting exists to enforce. Global caps
# and pool capacities share a generous 1000 ceiling (orders of magnitude
# above any sane fleet); timing keys get domain ceilings.
KEY_MAXIMUMS: dict[str, int] = {
    "kanban.dispatch_interval_seconds": 3600,        # 1 hour
    "kanban.failure_limit": 100,
    "kanban.dispatch_stale_timeout_seconds": 604800,  # 1 week
}
DEFAULT_KEY_MAXIMUM = 1000

BOOT_LOADED_REASON = (
    "core gateway reads this key once at boot into _DispatcherSettings "
    "(gateway/kanban_watchers_dispatcher.py); no public seam exposes the live "
    "boot-loaded value, so effective is unknown here and a gateway restart is "
    "required before the saved value takes effect"
)

LIVE_CAP_REASON = (
    "core gateway re-reads this cap on every dispatcher tick "
    "(gateway/kanban_watchers_dispatcher.py, _KanbanDispatcher.refresh_caps; "
    "Hermes Agent v0.23.6+, NousResearch/hermes-agent#162108), so the saved "
    "value is enforced from the next tick on and no gateway restart is "
    "required"
)

POOL_EFFECTIVE_VERIFIED_REASON = (
    "a live gateway-side admission marker is observed; the adapter re-reads "
    "this config at claim time, so the saved value is what it applies now"
)

BOOT_APPLIED_REASON = (
    "the dispatcher lock holder for this kanban boot-loaded a kanban section "
    "identical to the saved one (observed via /proc and Core's last-known-good "
    "config copies), so the saved values are what it enforces now"
)

POOL_ENFORCEMENT_REASON = (
    "enforcement requires a gateway-side admission adapter; this dashboard "
    "process cannot observe the gateway dispatcher, so effective is unknown "
    "here — see the pool enforcement status (docs/ENFORCEMENT_MARKER.md)"
)


def _live_caps_supported() -> bool:
    """True when the RUNNING Hermes re-reads the concurrency caps every tick.

    The live-cap regime is claimed only for a provable version
    (``>= LIVE_CAP_MIN_VERSION``), judged with the same canonical comparator
    that validates ``requires_hermes`` (``hermes_cli.plugins_manifest``).
    Everything else fails CLOSED to the boot-loaded regime: an unknown or
    non-version runtime identity, or any resolution failure, must never claim
    a restart-free application the core does not perform — that would strand
    an operator's edit behind a restart the UI denied.
    """
    try:
        from hermes_cli.plugins_manifest import running_hermes_version, version_satisfies

        current = running_hermes_version()
        if not current or not current.strip().lstrip("v")[:1].isdigit():
            return False  # "unknown" provenance or a non-version identity
        return version_satisfies(f">={LIVE_CAP_MIN_VERSION}", current)
    except Exception:
        return False

#: ``kanban.worker_resources.<existing-pool>.capacity`` — unknown pool names
#: are rejected; a write must never CREATE a pool.
POOL_CAPACITY_RE = re.compile(
    r"^kanban\.worker_resources\.([A-Za-z0-9][A-Za-z0-9._-]{0,63})\.capacity$"
)

#: The plugin's pool membership/usage module. The dashboard uses only its
#: pure membership and counting helpers — it never installs or mutates
#: anything (and since issue #36 neither does the plugin at load time).
_ADMISSION_FILE = Path(__file__).resolve().parent.parent / "admission.py"
_ADMISSION_MODULE = "hermes_kanban_capacity_admission"


def _short_key(key: str) -> str:
    """``kanban.max_spawn`` -> ``max_spawn`` inside the kanban section."""
    return key[len("kanban."):] if key.startswith("kanban.") else key


def _runtime_config() -> dict[str, Any]:
    from hermes_cli.config import load_config

    cfg = load_config() or {}
    return cfg if isinstance(cfg, dict) else {}


def _kanban_section(cfg: Mapping[str, Any]) -> Mapping[str, Any]:
    section = cfg.get("kanban")
    return section if isinstance(section, Mapping) else {}


def _pool_specs(kanban: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    raw = kanban.get("worker_resources")
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(name): spec
        for name, spec in raw.items()
        if isinstance(spec, Mapping)
    }


def _pool_limit_entry(
    name: str, spec: Mapping[str, Any], *, enforcement_verified: bool
) -> dict[str, Any]:
    capacity = spec.get("capacity")
    # effective is only ever published when a LIVE gateway-side admission
    # marker is observed: the adapter re-reads this config at claim time, so
    # a verified marker genuinely means "saved is what it applies now".
    # Without a marker, effective stays null — never fabricated from YAML.
    # restart_required is None (unknown) while unverified: adapter presence
    # itself is unconfirmed.
    return {
        "key": f"kanban.worker_resources.{name}.capacity",
        "pool": name,
        # Config-declared backend travels with the limit so the purpose hint
        # (local=hardware, cloud=quota/cost) renders even when pool USAGE is
        # unavailable.
        "backend": spec.get("backend"),
        "saved": capacity,
        "effective": capacity if enforcement_verified else None,
        "reason": POOL_EFFECTIVE_VERIFIED_REASON if enforcement_verified else POOL_ENFORCEMENT_REASON,
        "restart_required": False if enforcement_verified else None,
    }


def _global_limit_entry(key: str, kanban: Mapping[str, Any], *, boot_fresh: bool = False,
                        live_caps: bool = False) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "key": key,
        "saved": kanban.get(_short_key(key)),
        # Verified negative: there is no public seam to the gateway's
        # boot-loaded _DispatcherSettings. Never fabricate from saved YAML.
        "effective": None,
        "reason": BOOT_LOADED_REASON,
        "restart_required": True,
    }
    if key in LIVE_CAP_KEYS and live_caps:
        # Live-cap regime (source-verified): the dispatcher re-reads this cap
        # every tick, so the saved value is what gets enforced from the next
        # tick on — no restart claim and no boot-copy observation needed.
        # Unset (None) keeps effective null: the boot meaning / derived
        # default applies, never a fabricated number.
        entry["reason"] = LIVE_CAP_REASON
        entry["restart_required"] = False
        if entry["saved"] is not None:
            entry["effective"] = entry["saved"]
    elif boot_fresh:
        # Observed, not fabricated: the process enforcing these caps loaded
        # this exact config file at boot and nothing has been written since,
        # so the boot-loaded value IS the saved value.
        entry["reason"] = BOOT_APPLIED_REASON
        entry["restart_required"] = False
        if entry["saved"] is not None:
            entry["effective"] = entry["saved"]
    if key == "kanban.max_in_progress" and entry["saved"] is None:
        # Unset does NOT mean unlimited: Core applies the public
        # memory-derived default (kanban_db_dispatch.derive_default_max_in_progress).
        # This is the default-for-unset value, not the live boot value.
        try:
            from hermes_cli import kanban_db_dispatch as kbd

            derived = kbd.derive_default_max_in_progress()
        except Exception:
            derived = None
        entry["default_when_unset"] = derived
    return entry


def _load_admission():
    """Load the plugin's admission module by path (idempotent)."""
    existing = sys.modules.get(_ADMISSION_MODULE)
    if existing is not None and Path(getattr(existing, "__file__", "")).resolve() == _ADMISSION_FILE:
        return existing
    spec = importlib.util.spec_from_file_location(_ADMISSION_MODULE, _ADMISSION_FILE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load admission module: {_ADMISSION_FILE}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_ADMISSION_MODULE] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(_ADMISSION_MODULE, None)
        raise
    return module


# ---------------------------------------------------------------------------
# Usage — claim-time running-task classification only
# ---------------------------------------------------------------------------

def _read_only_connect(path: Path, *, timeout: float = 2.0) -> sqlite3.Connection:
    """Read-only connection via a percent-encoded URI (never creates a DB)."""
    if not path.is_file():
        raise ValueError("source database unavailable")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def _board_conn(board: Optional[str]) -> sqlite3.Connection:
    from hermes_cli import kanban_db as kb

    path = kb.kanban_db_path(board=board)
    return _read_only_connect(Path(path))


def _board_db_paths_by_resolved(current_board: Optional[str]) -> dict[str, Path]:
    """Every enumerable board DB, deduped by resolved path."""
    from hermes_cli import kanban_db as kb

    paths: dict[str, Path] = {}
    try:
        current = kb.kanban_db_path(board=current_board).expanduser().resolve()
        paths[str(current)] = current
    except Exception:
        pass
    try:
        boards = kb.list_boards(include_archived=False)
    except Exception:
        return paths
    for meta in boards:
        slug = meta.get("slug") or kb.DEFAULT_BOARD
        try:
            path = kb.kanban_db_path(board=slug).expanduser()
            if not path.exists():
                continue
            paths[str(path.resolve())] = path
        except Exception:
            continue
    return paths


def _global_usage(current_board: Optional[str]) -> dict[str, Any]:
    """Global-layer used: the same running-task counts the core dispatcher
    bounds (current board + sibling boards), never a pool sum."""
    from hermes_cli import kanban_db_dispatch as kbd

    conn = _board_conn(current_board)
    try:
        own = kbd.count_running_tasks(conn)
    finally:
        conn.close()
    other = kbd.count_running_tasks_other_boards(board=current_board)
    return {"used": own + other}


def _per_profile_usage(current_board: Optional[str]) -> dict[str, dict[str, int]]:
    """Per-profile running + waiting counts. ``waiting`` is the statuses that
    consume the dispatcher spawn budget (ready, review) — ``todo``/``triage``
    are not dispatchable yet and are deliberately excluded."""
    counts: dict[str, dict[str, int]] = {}

    def bucket(profile: str) -> dict[str, int]:
        return counts.setdefault(profile, {"used": 0, "waiting": 0})

    for path in _board_db_paths_by_resolved(current_board).values():
        try:
            conn = _read_only_connect(path)
            try:
                rows = conn.execute(
                    "SELECT COALESCE(NULLIF(assignee, ''), '(unassigned)') AS profile, "
                    "status, COUNT(*) AS n FROM tasks "
                    "WHERE status IN ('running', 'ready', 'review') "
                    "GROUP BY profile, status"
                ).fetchall()
                for row in rows:
                    entry = bucket(str(row[0]))
                    if row[1] == "running":
                        entry["used"] += int(row[2])
                    else:
                        entry["waiting"] += int(row[2])
            finally:
                conn.close()
        except (sqlite3.Error, ValueError, OSError):
            continue
    return counts


#: Statuses the dispatcher's spawn budget claims from (ready -> running and
#: the review loop share one budget, kanban_db_dispatch). Not "todo": those
#: cards are not dispatchable yet.
BACKLOG_STATUSES = ("ready", "review")


def _backlog_usage(current_board: Optional[str]) -> dict[str, int]:
    """Host-scope waiting counts (same board set as ``total.used``)."""
    backlog = {status: 0 for status in BACKLOG_STATUSES}
    for path in _board_db_paths_by_resolved(current_board).values():
        try:
            conn = _read_only_connect(path)
            try:
                rows = conn.execute(
                    "SELECT status, COUNT(*) AS n FROM tasks "
                    "WHERE status IN ('ready', 'review') GROUP BY status"
                ).fetchall()
                for row in rows:
                    if row[0] in backlog:
                        backlog[str(row[0])] += int(row[1])
            finally:
                conn.close()
        except (sqlite3.Error, ValueError, OSError):
            continue
    backlog["total"] = sum(backlog[s] for s in BACKLOG_STATUSES)
    return backlog


def _pool_usage(kanban: Mapping[str, Any], current_board: Optional[str]) -> dict[str, Any]:
    """Per-pool used from the plugin's pool membership semantics: running-task
    counts across every board DB, classified by the same membership rules
    (glob + active-model backend) a gateway-side adapter applies. A board
    that cannot be read raises — undercount is never silently tolerated."""
    adm = _load_admission()
    pools = adm.parse_pools(kanban)  # PoolConfigError -> caller marks unavailable
    counts = adm.running_assignee_counts(adm.board_db_paths())

    entries = []
    for pool in pools:
        entries.append({
            "pool": pool.name,
            "backend": pool.backend,
            "used": adm.pool_used(pool, counts),
            "capacity": pool.capacity,
        })
    # Config-declared pools the parser accepted are exactly `pools`; keep the
    # spec-declared order stable for the UI even if parsing ever reorders.
    declared = list(_pool_specs(kanban).keys())
    entries.sort(key=lambda e: declared.index(e["pool"]) if e["pool"] in declared else 999)

    by_backend: dict[str, dict[str, Any]] = {}
    for entry in entries:
        group = by_backend.setdefault(
            entry["backend"], {"used": 0, "capacity": 0, "pools": [], "partial": False}
        )
        group["used"] += int(entry["used"])
        group["capacity"] += int(entry["capacity"])
        group["pools"].append(entry["pool"])

    return {"pools": entries, "by_backend": by_backend}


# ---------------------------------------------------------------------------
# GET /limits
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Enforcement markers (docs/ENFORCEMENT_MARKER.md) — read-only observation
# ---------------------------------------------------------------------------

#: Directory name (under each home's plugin-data) where a gateway-side
#: admission adapter registers one instance file per gateway boot. This
#: plugin never writes these files; absence means enforcement is
#: UNVERIFIED — never "off by design", never "enforced".
_MARKER_DIR = Path("plugin-data") / "kanban-pool-admission" / "instances"


def _dashboard_home() -> Path:
    """The active Hermes home, via Core's canonical resolver."""
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        env = os.environ.get("HERMES_HOME", "").strip()
        return Path(env) if env else Path.home() / ".hermes"


def _proc_start_ticks(pid: int) -> Optional[int]:
    """``starttime`` (field 22) of ``/proc/<pid>/stat`` — defeats PID reuse.

    ``comm`` may contain spaces/parentheses, so the split point is the LAST
    ``)``; ``starttime`` is then the 20th token of the remainder.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        return int(stat[stat.rindex(")") + 2:].split()[19])
    except Exception:
        return None


def _lock_holder_pid(lock_path: Path) -> Optional[int]:
    """PID holding the WRITE ``flock`` on ``lock_path``, via ``/proc/locks``.

    ``/proc/locks`` rows carry ``major:minor:inode``; matching the file's own
    dev/ino identifies the holder without guessing. None when unheld or
    anything is unreadable.
    """
    try:
        st = lock_path.stat()
    except OSError:
        return None
    major = (st.st_dev >> 8) & 0xFFF
    minor = (st.st_dev & 0xFF) | ((st.st_dev >> 12) & 0xFFF00)
    target = f"{major:02x}:{minor:02x}:{st.st_ino}"
    try:
        for line in Path("/proc/locks").read_text(encoding="utf-8", errors="replace").splitlines():
            fields = line.split()
            if len(fields) >= 6 and fields[1] == "FLOCK" and fields[3] == "WRITE" and fields[5] == target:
                try:
                    return int(fields[4])
                except ValueError:
                    return None
    except OSError:
        return None
    return None


def _candidate_homes(home: Path) -> list[Path]:
    """Main home plus every profile home: each gateway owns one of these."""
    homes = [home]
    profiles = home / "profiles"
    try:
        if profiles.is_dir():
            homes.extend(p for p in sorted(profiles.iterdir()) if p.is_dir())
    except OSError:
        pass
    return homes


def _read_json_dict(path: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _home_matches_process(candidate: Path, pid: int, ticks: int) -> bool:
    """True when ``candidate`` holds a live identity or marker record for ``(pid, ticks)``."""
    marker_dir = candidate / _MARKER_DIR
    try:
        if marker_dir.is_dir():
            for marker in sorted(marker_dir.glob("*.json")):
                data = _read_json_dict(marker)
                if data is None:
                    continue
                if (
                    type(data.get("gateway_pid")) is int
                    and data["gateway_pid"] == pid
                    and type(data.get("proc_start_ticks")) is int
                    and data["proc_start_ticks"] == ticks
                ):
                    return True
    except OSError:
        pass

    try:
        candidate_resolved = candidate.resolve()
    except OSError:
        candidate_resolved = candidate

    for name in ("gateway.pid", "gateway_state.json"):
        data = _read_json_dict(candidate / name)
        if data is None:
            continue
        if (
            type(data.get("pid")) is not int
            or data["pid"] != pid
            or type(data.get("start_time")) is not int
            or data["start_time"] != ticks
        ):
            continue
        rec_home = data.get("hermes_home")
        if isinstance(rec_home, str) and rec_home.strip():
            try:
                rec_path = Path(rec_home).expanduser()
                if rec_path.exists() and rec_path.resolve() != candidate_resolved:
                    continue
            except OSError:
                continue
        return True
    return False


def _process_hermes_home(pid: int) -> Optional[Path]:
    """Match a live process ``pid`` against the homes ``_marker_roots`` lists.

    Never reads ``/proc`` process environments. Uses ``/proc/<pid>/stat`` starttime
    together with each candidate home's own gateway identity files
    (``gateway.pid``, ``gateway_state.json``) and live admission markers.
    Returns ``None`` unless a single unambiguous home matches so callers fail
    closed to ``restart_required``.
    """
    ticks = _proc_start_ticks(pid)
    if ticks is None:
        return None
    seen: dict[Path, Path] = {}
    for candidate in _candidate_homes(_dashboard_home()):
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        seen.setdefault(resolved, candidate)
    matches = [
        candidate
        for candidate in seen.values()
        if _home_matches_process(candidate, pid, ticks)
    ]
    return matches[0] if len(matches) == 1 else None


# A last-known-good copy counts as the holder's own boot read when it lands in
# [start - 60s, start + 600s]: processes parse the config within seconds of
# boot, and 60s absorbs clock/rounding skew.
_BOOT_COPY_EARLY_S = 60.0
_BOOT_COPY_LATE_S = 600.0


def _dispatcher_boot_fresh(kanban_root: Path) -> bool:
    """True only when the dispatcher lock holder demonstrably boot-loaded the
    CURRENT ``kanban.*`` section.

    Core's singleton ``kanban/.dispatcher.lock`` serialises every gateway's
    dispatcher, so its holder is the one process enforcing the boot-loaded
    ``kanban.*`` caps. Comparing the holder's start against the config file's
    mtime is useless: Core rewrites the config during boot and normalisation,
    so the mtime is always newer than the boot. Compare CONTENT instead.
    Every process that successfully parses the active config leaves a
    last-known-good copy in ``backups/config/config.yaml.good.*`` (skipped
    only when byte-identical to the newest copy), so the content the holder
    loaded is either its own boot copy (the earliest copy inside the boot
    window) or, when that copy was deduped, the newest copy predating boot.
    Boot content is fresh only when BOTH snapshots' kanban sections equal the
    current file's — conservative in every direction: a save after boot that
    no boot copy reflects, or a pre-boot save the boot copy cannot be
    distinguished from, both report stale rather than falsely fresh. Every
    unknown (no holder, unreadable proc, missing config or copies) fails
    closed to False, which keeps the honest restart_required reporting.
    """
    try:
        pid = _lock_holder_pid(kanban_root / "kanban" / ".dispatcher.lock")
        if pid is None:
            return False
        ticks = _proc_start_ticks(pid)
        home = _process_hermes_home(pid)
        if ticks is None or home is None:
            return False
        uptime = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
        start_epoch = (time.time() - uptime) + ticks / os.sysconf("SC_CLK_TCK")

        from hermes_cli.config_backend import read_config_doc

        current = _kanban_section(read_config_doc(home / "config.yaml"))
        copies: list[tuple[float, Path]] = []
        backups = home / "backups" / "config"
        try:
            for path in backups.glob("config.yaml.good.*"):
                try:
                    copies.append((path.stat().st_mtime, path))
                except OSError:
                    continue
        except OSError:
            return False
        copies.sort()
        prior = [c for c in copies if c[0] < start_epoch - _BOOT_COPY_EARLY_S]
        window = [
            c
            for c in copies
            if start_epoch - _BOOT_COPY_EARLY_S <= c[0] <= start_epoch + _BOOT_COPY_LATE_S
        ]
        if not window and not prior:
            return False
        if window and _kanban_section(read_config_doc(window[0][1])) != current:
            return False
        if prior and _kanban_section(read_config_doc(prior[-1][1])) != current:
            return False
        return True
    except Exception:
        return False


def _marker_roots(home: Path) -> list[Path]:
    """Main home plus every profile home: each gateway writes under ITS home."""
    return [candidate / _MARKER_DIR for candidate in _candidate_homes(home)]


def _enforcement_status(home: Path) -> dict[str, Any]:
    """Aggregate adapter instance markers into an honest enforcement state.

    Liveness is a process probe (pid + /proc starttime match), never marker
    freshness — a months-old boot is live while its gateway runs. State
    precedence over LIVE instances: disabled > degraded > verified; no live
    instance (absent or all-dead markers) is ``unverified``.
    """
    live: list[dict[str, Any]] = []
    stale = 0
    errors: list[str] = []
    for root in _marker_roots(home):
        try:
            if not root.is_dir():
                continue
            markers = sorted(root.glob("*.json"))
        except OSError as exc:
            errors.append(f"marker root unreadable: {type(exc).__name__}")
            continue
        for marker in markers:
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
            except Exception as exc:
                errors.append(f"{marker.name}: malformed marker ({type(exc).__name__})")
                continue
            if not isinstance(data, dict):
                errors.append(f"{marker.name}: malformed marker (not an object)")
                continue
            pid = data.get("gateway_pid")
            start = data.get("proc_start_ticks")
            ticks = _proc_start_ticks(pid) if isinstance(pid, int) else None
            alive = ticks is not None and isinstance(start, int) and ticks == start
            if alive:
                live.append({
                    "profile": data.get("profile"),
                    "gateway_pid": pid,
                    "adapter_version": data.get("adapter_version"),
                    "core_version": data.get("core_version"),
                    "state": data.get("state") if data.get("state") in (
                        "ok", "degraded", "disabled") else "degraded",
                    "installed_at": data.get("installed_at"),
                })
            else:
                stale += 1
    if any(i["state"] == "disabled" for i in live):
        state = "disabled"
    elif any(i["state"] == "degraded" for i in live):
        state = "degraded"
    elif live:
        state = "verified"
    else:
        state = "unverified"
    return {
        "state": state,
        "live_instances": live,
        "stale_markers": stale,
        "errors": errors,
    }


@router.get("/limits")
def get_limits() -> dict[str, Any]:
    cfg = _runtime_config()
    kanban = _kanban_section(cfg)

    try:
        enforcement = _enforcement_status(_dashboard_home())
    except Exception as exc:  # read fail-open: absence of data is unverified
        enforcement = {
            "state": "unverified",
            "live_instances": [],
            "stale_markers": 0,
            "errors": [f"enforcement marker scan failed: {type(exc).__name__}"],
        }

    try:
        from hermes_cli import kanban_db as kb

        boot_fresh = _dispatcher_boot_fresh(Path(kb.kanban_home()))
    except Exception:
        boot_fresh = False
    # Regime gate (issue #15): v0.23.6+ re-reads the three concurrency caps
    # every dispatcher tick; boot_fresh keeps deciding the boot-loaded timing
    # keys in every regime. ``caps_ready`` is when the saved cap value is what
    # gets enforced (live re-read from the next tick on, or a proven boot copy).
    live_caps = _live_caps_supported()
    caps_ready = live_caps or boot_fresh

    entries = [
        _global_limit_entry(key, kanban, boot_fresh=boot_fresh, live_caps=live_caps)
        for key in GLOBAL_LIMIT_KEYS
    ]
    entries.extend(
        _pool_limit_entry(name, spec, enforcement_verified=enforcement["state"] == "verified")
        for name, spec in _pool_specs(kanban).items()
    )

    current_board = (os.environ.get("HERMES_KANBAN_BOARD") or "").strip() or None
    usage_errors: list[str] = []
    usage: dict[str, Any] = {"pools": [], "by_backend": {}, "per_profile": []}
    try:
        usage.update(_pool_usage(kanban, current_board))
    except Exception as exc:  # fail open for reads, never fabricate numbers
        usage["pools_available"] = False
        usage_errors.append(f"pool usage unavailable: {type(exc).__name__}")
    try:
        total = _global_usage(current_board)
        total["capacity"] = kanban.get("max_in_progress")
        total["capacity_effective"] = total["capacity"] if caps_ready else None
        total["restart_required"] = not caps_ready
        usage["total"] = total
    except Exception as exc:
        usage_errors.append(f"total usage unavailable: {type(exc).__name__}")
    try:
        per_profile_cap = kanban.get("max_in_progress_per_profile")
        usage["per_profile"] = [
            {
                "profile": profile,
                "used": counts["used"],
                "waiting": counts["waiting"],
                "capacity": per_profile_cap,
                "capacity_effective": per_profile_cap if caps_ready else None,
                "restart_required": not caps_ready,
            }
            for profile, counts in sorted(_per_profile_usage(current_board).items())
        ]
    except Exception as exc:
        usage_errors.append(f"per-profile usage unavailable: {type(exc).__name__}")
    try:
        usage["backlog"] = _backlog_usage(current_board)
    except Exception as exc:
        usage_errors.append(f"backlog usage unavailable: {type(exc).__name__}")

    return {
        "limits": entries,
        "usage": usage,
        # Two independent enforcement layers: pool capacity grouping is never
        # summed to claim the global boot cap, and vice versa.
        "layers_independent": True,
        "usage_errors": usage_errors,
        # Observed ONLY from gateway-side adapter markers, never from config.
        "enforcement": enforcement,
        # The running core's cap regime (issue #15): true when the dispatcher
        # re-reads the three concurrency caps every tick (Hermes >= v0.23.6),
        # false when they are boot-loaded and a restart applies. Consumers
        # (the dashboard save-note copy) branch on this, never on a single
        # row's pre-write chip state.
        "live_caps": live_caps,
    }


# ---------------------------------------------------------------------------
# GET /usage — read-only token usage report (same engine as /kanban-usage)
# ---------------------------------------------------------------------------

#: The plugin's single usage engine. The dashboard is a third consumer of
#: ``local_usage.summarise`` (after the slash command and the tool); it never
#: re-implements aggregation and never writes watermark state.
_USAGE_FILE = Path(__file__).resolve().parent.parent / "local_usage.py"
_USAGE_MODULE = "hermes_kanban_capacity_local_usage"


def _load_usage():
    cached = sys.modules.get(_USAGE_MODULE)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_USAGE_MODULE, _USAGE_FILE)
    if spec is None or spec.loader is None:
        raise RuntimeError("usage engine module unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_OUTCOMES_FILE = Path(__file__).resolve().parent.parent / "local_outcomes.py"
_OUTCOMES_MODULE = "hermes_kanban_capacity_local_outcomes"


def _load_outcomes():
    cached = sys.modules.get(_OUTCOMES_MODULE)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_OUTCOMES_MODULE, _OUTCOMES_FILE)
    if spec is None or spec.loader is None:
        raise RuntimeError("outcomes engine module unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


#: The plugin's purge write path, shipped beside the read engine. The dashboard
#: is its only HTTP consumer; dry-run by default, ``confirm`` commits.
_PURGE_FILE = Path(__file__).resolve().parent.parent / "purge.py"
_PURGE_MODULE = "hermes_kanban_capacity_purge"


def _load_purge():
    cached = sys.modules.get(_PURGE_MODULE)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_PURGE_MODULE, _PURGE_FILE)
    if spec is None or spec.loader is None:
        raise RuntimeError("purge module unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_PURGE_MODULE] = module
    spec.loader.exec_module(module)
    return module


def _aggregation_home(home: Path) -> Path:
    # Boards live at the home root, so a profile-scoped dashboard process
    # aggregates the parent home — the same rule commands.aggregation_home
    # applies to the slash command and the tool.
    if home.parent.name == "profiles":
        return home.parent.parent
    return home


#: 집계 워터마크의 단일 소유자 — 읽기/저장/리셋 판정은 전부 watermark.py가 owns한다.
#: 대시보드 라우터는 그 표면을 통과만 한다: 경로 리터럴·검증 규율·전체-퍼지 리셋 규칙의
#: 두 번째 사본이 사라진다(키 규칙은 형제 모듈 관례와 동일해 캐시가 공유된다).
_WATERMARK_FILE = Path(__file__).resolve().parent.parent / "watermark.py"
_WATERMARK_MODULE = "hermes_kanban_capacity_watermark"


def _load_watermark():
    cached = sys.modules.get(_WATERMARK_MODULE)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_WATERMARK_MODULE, _WATERMARK_FILE)
    if spec is None or spec.loader is None:
        raise RuntimeError("watermark module unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_WATERMARK_MODULE] = module
    spec.loader.exec_module(module)
    return module


def _bridge_providers(cfg: Mapping[str, Any]) -> list[str]:
    # The host-declared bridge-provider set the slash renderer receives via
    # ctx.get_config; the dashboard reads the same settings surface from the
    # runtime config. Malformed or absent settings yield an empty list: no
    # model row is treated as a bridge estimate unless the host declared it.
    settings: Mapping[str, Any] = {}
    entries = cfg.get("plugins")
    if isinstance(entries, Mapping):
        plugin_entries = entries.get("entries")
        if isinstance(plugin_entries, Mapping):
            own = plugin_entries.get("hermes-kanban-capacity")
            if isinstance(own, Mapping) and isinstance(own.get("settings"), Mapping):
                settings = own["settings"]
    raw = settings.get("bridge_providers")
    if not isinstance(raw, (list, tuple)):
        return []
    return sorted({str(v).strip().lower() for v in raw if isinstance(v, str) and str(v).strip()})


@router.get("/usage")
def get_usage(
    since: Optional[str] = None,
    until: Optional[str] = None,
    board: Optional[str] = None,
    # 프로필 스코프 필터는 usage_profile로 받는다 — 게이트웨이가 ?profile=를
    # 플러그인 요청의 프로필 스코프 선택기로 쓰기 때문에(보조 프로필 고르면 그
    # 스코프로 hijack돼 user 플러그인이 PLG-3상 거부됨 → 404 "Plugin not found"),
    # 리포트 조회의 프로필 인수는 예약어 profile을 피해 별도 키로 받는다.
    usage_profile: Optional[str] = None,
) -> dict[str, Any]:
    home = _dashboard_home()
    watermark = _load_watermark().read(home)
    bridge = _bridge_providers(_runtime_config())
    try:
        usage = _load_usage()
        # 스코프 검증 실패는 읽기 실패(fail-open 에너벨롭)가 아니라 클라이언트
        # 오류다 — post_usage_purge와 같은 스타일로 400을 던지고 아래 except가
        # 삼키지 못하게 HTTPException을 먼저 다시 올린다.
        if board is not None and (not isinstance(board, str) or not usage.BOARD_RE.fullmatch(board)):
            raise HTTPException(status_code=400, detail="invalid board scope")
        if usage_profile is not None and (not isinstance(usage_profile, str) or not usage.PROFILE_RE.fullmatch(usage_profile)):
            raise HTTPException(status_code=400, detail="invalid profile scope")
        # An explicit ?since/?until overrides the watermark window for a bounded
        # read; the watermark itself is never moved by a read. An explicit upper
        # bound with no lower bound reads full history capped at ``until`` — the
        # watermark is never applied as a hidden lower bound that could exceed it.
        upper = usage.parse_until(until) if until is not None else None
        if since is not None:
            lower = usage.parse_since(since)
        elif upper is not None:
            lower = None
        else:
            lower = watermark["since"]
        report = usage.summarise(_aggregation_home(home), board, lower, upper, usage_profile)
    except HTTPException:
        raise
    except Exception as exc:  # read fail-open: a report is never fabricated or zeroed
        return {
            "watermark": watermark,
            "bridge_providers": bridge,
            "report": None,
            "error": type(exc).__name__,
        }
    return {"watermark": watermark, "bridge_providers": bridge, "report": report, "error": None}


@router.get("/outcomes")
def get_outcomes(
    since: Optional[str] = None,
    until: Optional[str] = None,
    board: Optional[str] = None,
    usage_profile: Optional[str] = None,
) -> dict[str, Any]:
    home = _dashboard_home()
    try:
        outcomes = _load_outcomes()
        if board is not None and (not isinstance(board, str) or not outcomes.BOARD_RE.fullmatch(board)):
            raise HTTPException(status_code=400, detail="invalid board scope")
        if usage_profile is not None and (not isinstance(usage_profile, str) or not outcomes.PROFILE_RE.fullmatch(usage_profile)):
            raise HTTPException(status_code=400, detail="invalid profile scope")
        upper = outcomes.parse_until(until) if until is not None else None
        lower = outcomes.parse_since(since) if since is not None else None
        report = outcomes.summarise(_aggregation_home(home), board, lower, upper, usage_profile)
    except HTTPException:
        raise
    except Exception as exc:  # read fail-open: a report is never fabricated or zeroed
        return {"report": None, "error": type(exc).__name__}
    return {"report": report, "error": None}


@router.post("/usage/purge")
def post_usage_purge(request: Request, payload: Any = Body(...)) -> dict[str, Any]:
    """Delete usage data for a scope. Dry-run unless ``confirm`` is true.

    Body: ``{board?, profile?, since?, until?, confirm?}``. Time bounds are
    epoch-second or date strings parsed by the engine. A mutation, so it
    re-asserts the verified dashboard identity like ``PATCH /limits``.
    """
    _require_write_operator(request)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="body must be an object")
    home = _dashboard_home()
    usage = _load_usage()
    board = payload.get("board")
    profile = payload.get("profile")
    if board is not None and (not isinstance(board, str) or not usage.BOARD_RE.fullmatch(board)):
        raise HTTPException(status_code=400, detail="invalid board scope")
    if profile is not None and (not isinstance(profile, str) or not usage.PROFILE_RE.fullmatch(profile)):
        raise HTTPException(status_code=400, detail="invalid profile scope")
    bounds: list[int | None] = []
    for key in ("since", "until"):
        value = payload.get(key)
        if value is not None and not isinstance(value, str):
            raise HTTPException(status_code=400, detail="time bounds must be epoch or date strings")
        try:
            bounds.append(
                (usage.parse_until(value) if key == "until" else usage.parse_since(value))
                if value is not None else None
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)[:200]) from exc
    since, until = bounds
    confirm = payload.get("confirm") is True
    try:
        result = _load_purge().purge(
            _aggregation_home(home), board, profile, since, until, commit=confirm
        )
    except ValueError as exc:
        # since > until, board not found, bad scope — a client error, not a server fault.
        raise HTTPException(status_code=400, detail=str(exc)[:200]) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"purge failed: {type(exc).__name__}"
        ) from exc
    # 리셋 규칙은 watermark.should_reset이 한 곳에서 판정한다(조건식 복제 제거).
    if confirm and _load_watermark().should_reset(
        {"board": board, "profile": profile, "since": since, "until": until}, result):
        try:
            _load_watermark().store(home, int(time.time()))
        except OSError:
            pass
    return result


@router.get("/usage/scopes")
def get_usage_scopes() -> dict[str, Any]:
    """Board slugs and profile names for the Usage tab's purge scope dropdowns.

    Read-only and best-effort: an unreadable board set or profiles dir yields an
    empty list, never an error — the dropdowns simply offer no options.
    """
    home = _aggregation_home(_dashboard_home())
    boards: list[str] = []
    profiles: list[str] = []
    try:
        usage = _load_usage()
        boards = [slug for slug, _path in usage.boards(home)]
    except Exception:
        usage = None
    if usage is not None:
        # Only PROFILE_RE-matching names: a hidden/odd directory must not enter
        # the dropdown and later trigger a 400 when chosen as a purge scope.
        try:
            profiles_root = home / "profiles"
            if profiles_root.is_dir():
                profiles = sorted(p.name for p in profiles_root.iterdir()
                                  if p.is_dir() and usage.PROFILE_RE.fullmatch(p.name))
        except OSError:
            profiles = []
    return {"boards": boards, "profiles": profiles}


# ---------------------------------------------------------------------------
# PATCH /limits — canonical writer, strict whitelist, fail-closed
# ---------------------------------------------------------------------------

def _require_write_operator(request: Request) -> None:
    """Capability check inside the existing local-operator auth boundary.

    The core dashboard gate (legacy ``auth_middleware`` / OAuth
    ``gated_auth_middleware``) authenticates every ``/api/*`` request and
    records the verified identity as ``request.state.session`` or
    ``request.state.token_authenticated`` — authentication alone is not
    mutation authority, so this route re-asserts a verified identity before
    writing. When no gate is active the boundary is the loopback/--insecure
    local operator, the same boundary the core dashboard's own write routes
    use. No new credential or token surface is introduced (identity gate
    unchanged, no auth broadening).
    """
    if not bool(getattr(request.app.state, "auth_required", False)):
        return
    if getattr(request.state, "token_authenticated", False):
        return
    if getattr(request.state, "session", None) is not None:
        return
    raise HTTPException(
        status_code=403,
        detail="limit mutation requires the verified dashboard identity",
    )


def _validate_patch(payload: Any) -> tuple[str, int]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="body must be {key, value}")
    key = payload.get("key")
    value = payload.get("value")
    if not isinstance(key, str) or not key.strip():
        raise HTTPException(status_code=400, detail="key must be a non-empty string")

    allowed = key in GLOBAL_LIMIT_KEYS or POOL_CAPACITY_RE.match(key) is not None
    if not allowed:
        raise HTTPException(
            status_code=400,
            detail=(
                "key not whitelisted: only kanban.max_in_progress, "
                "kanban.max_in_progress_per_profile, kanban.max_spawn, "
                "kanban.dispatch_interval_seconds, kanban.failure_limit, "
                "kanban.dispatch_stale_timeout_seconds and "
                "capacity of existing kanban.worker_resources pools may be written"
            ),
        )

    # bool is an int subclass and Hermes core coerces True -> 1: reject it.
    # Reject 0/negative, floats (even integral), and every string form.
    if isinstance(value, bool) or not isinstance(value, int):
        raise HTTPException(
            status_code=400,
            detail="value must be a JSON integer (bool, float and string forms are rejected)",
        )
    minimum = KEY_MINIMUMS.get(key, 1)
    if value < minimum:
        raise HTTPException(status_code=400, detail=f"value must be >= {minimum}")
    maximum = KEY_MAXIMUMS.get(key, DEFAULT_KEY_MAXIMUM)
    if value > maximum:
        raise HTTPException(status_code=400, detail=f"value must be <= {maximum}")
    return key, value


def _canonical_write(key: str, value: int) -> dict[str, Any]:
    """Write a single whitelisted ``kanban.*`` integer via ``save_config``.

    Pre-validates against a fail-closed raw read (``require_readable_config_before_write``)
    so unknown pools and non-mapping parents reject with 400 before touching disk,
    then delegates the locked, managed-key-aware, deep-merged atomic write to the
    public ``hermes_cli.config.save_config({"kanban": ...}, merge_existing=True)``.
    """
    from hermes_cli import config as hconfig

    if hconfig.is_managed():
        raise HTTPException(
            status_code=503,
            detail="configuration is externally managed; refusing config.yaml writes",
        )

    config_path = hconfig.get_config_path()
    try:
        raw = hconfig.require_readable_config_before_write(config_path)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"config.yaml refused write (fail closed): {type(exc).__name__}",
        ) from exc

    kanban_raw = raw.get("kanban")
    if kanban_raw is not None and not isinstance(kanban_raw, dict):
        raise HTTPException(
            status_code=400,
            detail="config path rejected: kanban section is not a mapping",
        )

    match = POOL_CAPACITY_RE.match(key)
    if match is not None:
        pool = match.group(1)
        pools = kanban_raw.get("worker_resources") if isinstance(kanban_raw, dict) else None
        if not isinstance(pools, dict) or pool not in pools:
            raise HTTPException(
                status_code=400,
                detail=f"unknown worker resource pool {pool!r}: writes only target existing pools, never create one",
            )
        if pools[pool] is not None and not isinstance(pools[pool], dict):
            raise HTTPException(
                status_code=400,
                detail=f"config path rejected: kanban.worker_resources.{pool} is not a mapping",
            )
        kanban_patch: dict[str, Any] = {"worker_resources": {pool: {"capacity": value}}}
    else:
        kanban_patch = {_short_key(key): value}

    key_path = tuple(key.split("."))
    try:
        hconfig.save_config(
            {"kanban": kanban_patch},
            merge_existing=True,
            preserve_keys={key_path},
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"config.yaml refused write (fail closed): {type(exc).__name__}",
        ) from exc
    return {"path": str(config_path)}


@router.patch("/limits")
def patch_limit(request: Request, payload: Any = Body(...)) -> dict[str, Any]:
    _require_write_operator(request)
    key, value = _validate_patch(payload)
    write_info = _canonical_write(key, value)

    cfg = _runtime_config()
    kanban = _kanban_section(cfg)
    match = POOL_CAPACITY_RE.match(key)
    if match is not None:
        # The whitelist guarantees the pool existed before this write.
        spec = _pool_specs(kanban).get(match.group(1)) or {}
        try:
            enf_state = _enforcement_status(_dashboard_home())["state"]
        except Exception:
            enf_state = "unverified"
        entry = _pool_limit_entry(match.group(1), spec,
                                  enforcement_verified=enf_state == "verified")
    else:
        # The post-write entry carries the running regime's semantics: a
        # live-regime cap write is effective from the next tick (no restart);
        # a boot-loaded regime still requires one.
        entry = _global_limit_entry(key, kanban, live_caps=_live_caps_supported())
    return {"changed": True, "written_to": write_info["path"], "limit": entry}