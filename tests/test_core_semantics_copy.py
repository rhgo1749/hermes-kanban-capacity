"""Bind the dashboard's cap copy to the pinned Core source.

The dashboard labels/hints for ``kanban.max_spawn`` and
``kanban.max_in_progress`` assert what the Core dispatcher enforces.
Core's ``_tick_spawn_budget`` docstring is the authority (Issue #10):
``max_spawn`` is a live per-board concurrency cap, explicitly NOT a
per-tick budget, and ``max_in_progress`` is a host-level cap across all
boards. Issue #14's fix asserted the opposite in the UI ("Per-tick spawn
cap", "batch size", "across all profiles") and the jsdom suite pinned the
wrong strings — a test that passes while the claim it checks is false.

This test is a tripwire against the known regressions and the locale scope
tokens, not a full semantic-equivalence proof: it cannot detect every wrong
paraphrase (the jsdom suite independently pins the rendered English copy).
It fails when either side moves: if Core's semantics change, the docstring
assertions fail and the copy must be re-verified against the new docstring;
if the copy regresses to a tick/batch/profile reading, the locale assertions
fail. The Core symbol is a test-only dependency against the CI-pinned
checkout, never imported by shipped code.
"""
import inspect
import re
from pathlib import Path

from hermes_cli import kanban_db_dispatch

ROOT = Path(__file__).resolve().parents[1]
INDEX_JS = (ROOT / "dashboard" / "dist" / "index.js").read_text(encoding="utf-8")

# "board" written in each shipped locale (en, ko, zh, ja).
BOARD_TOKENS = ("board", "보드", "看板", "ボード")
# A cap label must never describe a tick/poll interval.
TICK_TOKENS = ("tick", "틱", "轮询", "ティック")
# max_in_progress is host-level across boards; profiles are a different key.
PROFILE_TOKENS = ("profile", "프로필", "配置档", "プロファイル")


def _locale_strings(key: str) -> list[str]:
    found = re.findall(rf'\b{key}: "([^"]*)"', INDEX_JS)
    assert len(found) == 4, f"{key} must exist in all four locales, found {len(found)}"
    return found


def _contains_any(text: str, tokens: tuple[str, ...]) -> bool:
    return any(token in text for token in tokens)


def test_pinned_core_spawn_cap_is_per_board_concurrency():
    doc = inspect.getdoc(kanban_db_dispatch._tick_spawn_budget) or ""
    assert "per-board concurrency cap" in doc, (
        "Core's max_spawn semantics moved; re-verify the dashboard copy "
        "against this docstring before touching either side"
    )
    assert "not a per-tick budget" in doc


def test_spawn_cap_label_names_the_board_scope_in_every_locale():
    for label in _locale_strings("settingSpawn"):
        assert _contains_any(label, BOARD_TOKENS), label
        assert not _contains_any(label, TICK_TOKENS), label


def test_spawn_hint_names_the_board_scope_in_every_locale():
    # The wrong copy described a dispatch tick/poll batch and never
    # mentioned the board; naming the board is the minimum honest claim.
    for hint in _locale_strings("spawnHint"):
        assert _contains_any(hint, BOARD_TOKENS), hint


def test_global_cap_hint_scopes_to_boards_not_profiles_in_every_locale():
    for hint in _locale_strings("globalHint"):
        assert _contains_any(hint, BOARD_TOKENS), hint
        assert not _contains_any(hint, PROFILE_TOKENS), hint


def test_english_hint_states_running_contribution_and_host_aggregation():
    # The historical wrong copy claimed per-tick batching and per-profile
    # aggregation in English; pin the two load-bearing English phrases so a
    # paraphrase back toward those readings fails here, not only in jsdom.
    # (Locale blocks are declared en, ko, zh, ja — en is index 0.)
    spawn_hint = _locale_strings("spawnHint")[0].lower()
    assert "already running" in spawn_hint, spawn_hint
    assert "not a per-tick" in spawn_hint, spawn_hint
    global_hint = _locale_strings("globalHint")[0].lower()
    assert "host" in global_hint, global_hint


def test_core_per_tick_cap_reread_covers_exactly_the_three_caps():
    """Tripwire for the live-cap regime (introduced in Hermes Agent v0.23.6,
    core commit e1040f3c07; NousResearch/hermes-agent#162108, issue #15):
    when the baseline under test re-reads concurrency caps every
    dispatcher tick, the parser table must cover EXACTLY the three keys the
    plugin labels live; when it does not, the attribute must stay absent so
    the boot-loaded labelling remains the only regime. Test-only dependency
    against the checked-out Core, never imported by shipped code."""
    from gateway import kanban_watchers_dispatcher as kwd

    parsers = getattr(kwd, "_LIVE_CAP_PARSERS", None)
    if parsers is None:
        assert not hasattr(kwd._KanbanDispatcher, "refresh_caps"), (
            "the dispatcher refreshes caps without the parser table; "
            "re-verify the live-cap regime before trusting either side"
        )
        return
    assert set(parsers) == {"max_spawn", "max_in_progress", "max_in_progress_per_profile"}
    assert hasattr(kwd._KanbanDispatcher, "refresh_caps")


def test_live_cap_save_note_names_the_tick_in_every_locale():
    # The post-save note for a live-cap core must describe the per-tick
    # application (the regime the note exists for); a regression toward
    # restart or pool copy fails the jsdom render pin and this locale pin.
    for note in _locale_strings("saveLiveCapSuccess"):
        assert _contains_any(note, ("tick", "틱", "ティック")), note
