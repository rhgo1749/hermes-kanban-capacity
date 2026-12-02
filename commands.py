"""Handler body for /kanban-usage (direct gateway command).

Stdlib only. The data read is the plugin's own single usage engine
(``local_usage.summarise``), injected by ``register()`` — the exact same
call the ``kanban_usage_summary`` tool makes; on any failure we return the
failure text, never an estimate. Hermes Core dispatches a registered plugin
command by replying with the handler's string directly (no model turn).

Runtime watermark state lives under ``plugin-data/``, outside the deployed
plugin tree, so reinstalls never overwrite it. Home resolution prefers the
official Core resolver; the env-var fallback keeps this stdlib-only module
loadable in minimal environments (and testable standalone).
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

MAX_REPLY_CHARS = 3800


def hermes_home() -> Path:
    """Resolve the active Hermes home (``HERMES_HOME`` → platform default).

    Prefers the official Core resolver when importable; the env-var fallback
    keeps this stdlib-only handler working in minimal environments. Only the
    import is swallowed — an official resolver that raises propagates rather
    than silently reading a different home's baseline.
    """
    try:
        from hermes_constants import get_hermes_home
    except ImportError:
        env = os.environ.get("HERMES_HOME", "").strip()
        if env:
            return Path(os.path.expanduser(os.path.expandvars(env)))
        return Path.home() / ".hermes"
    return Path(get_hermes_home())


def aggregation_home() -> Path:
    """The home whose boards and profile state DBs the usage engine reads.

    Boards live at the home root, so a profile-scoped process
    (``HERMES_HOME=<home>/profiles/<p>``) aggregates the parent home.
    """
    home = hermes_home()
    if home.parent.name == "profiles":
        return home.parent.parent
    return home


def _tokens(n) -> str:
    if not isinstance(n, int):
        return "-"
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.0f}K"
    return str(n)


def _clock(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%m-%d %H:%M")
    except (TypeError, ValueError):
        return "-"


def _clip(text: str) -> str:
    if len(text) <= MAX_REPLY_CHARS:
        return text
    return text[:MAX_REPLY_CHARS - 20] + "\n…(output truncated)"


# --- /kanban-usage -----------------------------------------------------------

def _parse_board(tokens: list[str]) -> tuple[str | None, bool, bool, bool, str | None]:
    """Returns (board, want_json, want_full, want_reset, usage_error)."""
    board, want_json, want_full, want_reset = None, False, False, False
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--json":
            want_json = True
        elif tok == "--full":
            want_full = True
        elif tok == "--reset":
            want_reset = True
        elif tok == "--board":
            if i + 1 >= len(tokens):
                return None, False, False, False, "Usage: /kanban-usage [board] [--full | --reset | --json]"
            board = tokens[i + 1]
            i += 1
        elif not tok.startswith("-") and board is None:
            board = tok
        else:
            return None, False, False, False, "Usage: /kanban-usage [board] [--full | --reset | --json]"
        i += 1
    return board, want_json, want_full, want_reset, None


def _baseline_file(home: Path) -> Path:
    # Historical storage key: named after the retired `kanban-usage` plugin
    # ID before the 2026-11-29 single-plugin merge. Existing watermarks live
    # here; the literal is load-bearing data identity, not a stale name.
    return home / "plugin-data" / "kanban-usage" / "usage-baseline.json"


def _load_baseline(home: Path) -> int | None:
    """Read the watermark. A corrupt or missing file yields None (a
    full-history read), never a silent partial guess."""
    return _read_baseline_since(_baseline_file(home))


def _read_baseline_since(path: Path) -> int | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        since = data.get("since")
        return since if isinstance(since, int) and since > 0 else None
    except (OSError, ValueError, AttributeError):
        return None


def _save_baseline(home: Path, since: int) -> None:
    path = _baseline_file(home)
    payload = {"since": since, "set_at": datetime.now().isoformat(timespec="seconds")}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _exact_tokens(value) -> str:
    # type(x) is int, never isinstance: a bool must never price a token bucket
    # (mirrors the engine's valid_token guard in local_usage.py).
    return f"{value:,}" if type(value) is int else "unobserved"


def _label(value: str) -> str:
    # Keep identifiers intact while preventing data from opening Markdown fences.
    return value.replace("`", "\\`").replace("\n", " ").replace("\r", " ")


def _read_sort_key(item: tuple[str, dict]) -> int:
    """Read-side token counts sort numerically; unknown counts stay last, never as zero."""
    for key in ("read_tokens", "known_only_read_tokens"):
        value = item[1].get(key)
        if type(value) is int:
            return value
    total = item[1].get("total_tokens")
    if total is None:
        total = item[1].get("known_only_total_tokens")
    return total if type(total) is int else -1


def _cache_hit_text(bucket: dict, is_bridge: bool) -> str:
    """Cache-hit share is claimable only from provider-reported cache buckets.

    A bridge row's cache counter is legacy residue or absent, never a
    measured split; a zero bucket cannot distinguish "no cache used" from
    "no cache accounting". Both render as unknown — a measured 0% claim
    would be unsupported (unknown is never zero).
    """
    if is_bridge:
        return "cache hit unknown"
    read = bucket.get("read_tokens")
    cache_read = bucket.get("cache_read_tokens")
    if (type(read) is not int or read <= 0
            or type(cache_read) is not int or cache_read <= 0):
        return "cache hit unknown"
    share = round(cache_read * 100 / read)
    if share == 0:
        # A positive cache mass that rounds below one percent must not render
        # as a measured 0% — that would read as "no cache used".
        return "cache hit <1%"
    return f"cache hit {share}%"


def _render_overview(data: dict, board: str | None,
                     bridge_providers: frozenset[str] = frozenset()) -> str:
    overall = data.get("overall") or {}
    stamp = _clock(data.get("generated_at_iso") or "")
    if stamp == "-" and type(data.get("generated_at")) is int:
        stamp = datetime.fromtimestamp(data["generated_at"]).strftime("%m-%d %H:%M")
    since = data.get("usage_since")
    period = ("since " + datetime.fromtimestamp(since).strftime("%m-%d %H:%M")
              if type(since) is int and since > 0 else "full history")
    scope = f"board {_label(board)}" if board else "all boards"
    read = overall.get("known_only_read_tokens")
    write = overall.get("known_only_output_tokens")
    processed = read + write if type(read) is int and type(write) is int else None
    lines = ["**📊 Kanban token usage**", f"{scope} · {period}", f"queried {stamp}", "",
             f"**Processed tokens {_exact_tokens(processed)}**",
             f"read {_exact_tokens(read)} · write {_exact_tokens(write)}"]
    runs = overall.get("runs", 0) or 0
    known = overall.get("known_runs", 0) or 0
    unknown = overall.get("unknown_runs", 0) or 0
    lines.append(f"runs {runs:,} · observed {known:,} · unobserved {unknown:,}")
    if unknown or overall.get("coverage") in ("partial", "unavailable"):
        lines += ["", "**⚠️ Partial aggregation: unobserved usage is not zero.**" if runs
                  else "**No runs in the aggregation period**"]
    missing = overall.get("missing_reasons") or {}
    reason_labels = {"worker_session_id_missing": "worker session id missing"}
    for reason, count in sorted(missing.items(), key=lambda kv: kv[1], reverse=True):
        lines.append(f"Unobserved reason: {reason_labels.get(reason, _label(reason))} {count:,}")

    by_profile = overall.get("by_profile") or {}
    if by_profile:
        lines += ["", "**👤 By profile · ranked by read tokens**"]
        for name, bucket in sorted(by_profile.items(), key=_read_sort_key, reverse=True):
            lines += [f"→ **{_label(name)}**",
                      f"   read {_exact_tokens(bucket.get('read_tokens'))} · "
                      f"write {_exact_tokens(bucket.get('write_tokens'))} · "
                      f"runs {bucket.get('runs', 0):,}"]

    by_model = overall.get("by_model") or {}
    if by_model:
        ranked = sorted(by_model.items(), key=_read_sort_key, reverse=True)
        lines += ["", f"**🤖 By model · top {min(10, len(ranked))} by read tokens**",
                  "observations may differ from run counts"]
        for name, bucket in ranked[:10]:
            provider, sep, model = name.partition("/")
            # Bridge-provider usage rows reach state.db as adapter-local token
            # estimates via the core accounting path; they are not provider-
            # measured splits, so the row must never read as a measured count.
            # Which providers are bridges is a host declaration
            # (``bridge_providers`` plugin setting), never a built-in name.
            is_bridge = provider.strip().lower() in bridge_providers
            estimate_text = " (estimate)" if is_bridge else ""
            lines += [f"→ **{_label(model if sep else name)}**",
                      f"   {_label(provider) + ' · ' if sep else ''}"
                      f"read {_exact_tokens(bucket.get('read_tokens'))} · "
                      f"write {_exact_tokens(bucket.get('write_tokens'))} · "
                      f"{_cache_hit_text(bucket, is_bridge)}{estimate_text} · "
                      f"{bucket.get('observations', 0):,} observations"]
        if len(ranked) > 10:
            lines.append(f"plus {len(ranked) - 10} more models omitted from this list")
        lines += ["read = full context consumed per model call, cache included · "
                  "cache hit = cache_read/read; 'unknown' when the provider reports "
                  "no cache split or the row is a bridge estimate"]

    boards = data.get("boards") or {}
    if len(boards) > 1:
        lines += ["", "**📋 By board · ranked by read tokens**"]
        inactive = []
        for slug in sorted(boards, key=lambda s: _read_sort_key((s, boards[s])), reverse=True):
            bucket = boards[slug]
            if bucket.get("runs") == 0:
                inactive.append(_label(slug))
                continue
            lines += [f"→ **{_label(slug)}**",
                      f"   read {_exact_tokens(bucket.get('known_only_read_tokens'))} · "
                      f"write {_exact_tokens(bucket.get('known_only_output_tokens'))} · "
                      f"observed {bucket.get('known_runs', 0):,} / runs {bucket.get('runs', 0):,}"]
        if inactive:
            lines += [f"No runs: {', '.join(inactive)}"]
    return "\n".join(lines)


def handle_overview(args: str, *, summarise: Callable[..., dict[str, Any]],
                    bridge_providers: frozenset[str] = frozenset()) -> str:
    """Render /kanban-usage from the plugin's single usage engine.

    ``summarise(home, board, since, until)`` is ``local_usage.summarise`` —
    the same bounded read-only aggregation the tool uses. Any engine failure
    returns visible failure text; a report is never fabricated or zeroed.
    The old subprocess deadline is gone with the subprocess: the in-process
    read is bounded by the engine's own caps (boards, runs, payload size),
    which is what the deadline was defending. ``bridge_providers`` is the
    host-declared set of adapter-bridge provider names (plugin setting);
    their model rows render as estimates, never as provider-measured counts.
    """
    board, want_json, want_full, want_reset, usage = _parse_board(args.split())
    if usage:
        return "❌ " + usage
    # Watermark: the active home (a profile-scoped gateway keeps its own
    # watermark). Report: the shared aggregation root — a profile-scoped
    # process still reads the parent home's boards, exactly as the tool does.
    home = hermes_home()
    since = None
    if want_reset:
        since = int(time.time())
        try:
            _save_baseline(home, since)
        except OSError as exc:
            return "❌ failed to save the aggregation watermark: " + str(exc)[:150]
    elif not want_full:
        since = _load_baseline(home)
    try:
        data = summarise(aggregation_home(), board, since, None)
    except (ImportError, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        return "❌ kanban-usage read failed: " + str(exc)[:300]
    if want_json:
        return _clip("```json\n" + json.dumps(data, ensure_ascii=False) + "\n```")
    note = ""
    if want_reset:
        note = ("🔄 Aggregation watermark reset just now ("
                + datetime.now().strftime("%m-%d %H:%M")
                + ") — runs accumulate from here on\n\n")
    return _clip(note + _render_overview(data, board, bridge_providers))
