"""Executable contract tests for the Hermes Kanban Capacity control surface.

Standalone module: requires only Hermes importable on ``sys.path`` (the
ordinary repo pattern — run with PYTHONPATH at the Hermes checkout) plus
fastapi TestClient, following the core
``tests/plugins/test_kanban_dashboard_plugin.py`` pattern. It deliberately
uses NO worker-confinement fixture helpers: it must run green inside a
Kanban-managed session.

What this module owns:
  * identity — manifest, plugin loader name and API route share one identity
  * saved-vs-effective semantics for the two independent enforcement layers
    (marker-observed pool enforcement vs dispatcher settings) under BOTH cap
    regimes (issue #15): a v0.23.6+ core re-reads the three concurrency caps
    every dispatcher tick (#162108), older baselines boot-load them; the
    enforcement-marker contract of Issue #19
  * the live-cap regime gate — version-proven claims only, fail-closed on
    unknown identities
  * write boundary — strict whitelist, fail-closed validation, canonical
    writer, unrelated config sections byte-preserved, verified-identity gate
  * pool usage — per-pool used counts from the plugin's own admission
    semantics (running tasks across every board DB, classified by glob +
    active-model backend), and honest fail-open on invalid pool config

The pool membership + usage semantics (``admission.py``) are covered by
``tests/test_pool_admission.py``; the no-core-override load boundary is
covered by ``tests/test_registration_stock_hermes.py``.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import time
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

pytest.importorskip("hermes_cli.config")

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_API_PATH = REPO_ROOT / "dashboard" / "plugin_api.py"
PREFIX = "/api/plugins/hermes-kanban-capacity"

FIXTURE_CONFIG = """\
kanban:
  max_in_progress: 16
  max_in_progress_per_profile: 8
  max_spawn: 8
  dispatch_interval_seconds: 30
  failure_limit: 3
  dispatch_stale_timeout_seconds: 900
  worker_resources:
    local-serial-llm:
      capacity: 5
      backend: local
      assignees:
        - tester-*
    cloud-parallel-llm:
      capacity: 12
      backend: cloud
      assignees:
        - tester-*
tools:
  sentinel:
    keep: exact-value-42
custom_providers:
  - name: keep-me
"""


def _load_plugin_api():
    spec = importlib.util.spec_from_file_location("hermes_kanban_capacity_plugin_test", PLUGIN_API_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _config_sha(home: Path) -> str:
    return hashlib.sha256((home / "config.yaml").read_bytes()).hexdigest()


def _core_rereads_caps_per_tick() -> bool:
    """Source-bound oracle: does the baseline under test re-read the three
    concurrency caps on every dispatcher tick (Hermes Agent v0.23.6+,
    NousResearch/hermes-agent#162108)?

    Test-only dependency against the checked-out Core, never imported by
    shipped code (the shipped regime gate is the version check in
    ``plugin_api._live_caps_supported``).
    """
    try:
        from gateway import kanban_watchers_dispatcher as kwd
    except Exception:
        return False
    return hasattr(kwd, "_LIVE_CAP_PARSERS") and hasattr(kwd._KanbanDispatcher, "refresh_caps")


def _expected_cap_regime() -> bool:
    """The regime the running baseline must report, from two independent facts.

    The source oracle says whether the checked-out dispatcher re-reads the
    caps per tick; the runtime version identity says whether the gate is
    allowed to CLAIM it. A provable (tagged/stamped) identity lets the gate
    track the source — every packaged deployment carries an install stamp.
    An unprovable identity (a shallow or tagless checkout — the ordinary CI
    harness shape) must fail CLOSED to the boot-loaded regime, never claim a
    live re-read it cannot version-prove. The regime-branched expectations
    below therefore hold on every baseline shape, and a gate that disagrees
    with this contract on the running baseline fails them — which is exactly
    the misjudgement issue #15 removes.
    """
    if not _core_rereads_caps_per_tick():
        return False
    from hermes_cli.plugins_manifest import running_hermes_version

    try:
        version = running_hermes_version() or ""
    except Exception:
        return False
    return bool(version.strip().lstrip("v")[:1].isdigit())


def _seed_running_tasks(count: int, start: int = 0) -> list[str]:
    from hermes_cli import kanban_db as kb

    ids: list[str] = []
    conn = sqlite3.connect(str(kb.kanban_db_path()))
    conn.row_factory = sqlite3.Row
    try:
        for i in range(count):
            task_id = kb.create_task(
                conn,
                title=f"limits-fixture-task-{start + i}",
                assignee=f"tester-{start + i}",
                created_by="hermes-kanban-capacity-tests",
            )
            conn.execute(
                "UPDATE tasks SET status = 'running', worker_pid = ? WHERE id = ?",
                (str(os.getpid()), task_id),
            )
            conn.commit()
            ids.append(task_id)
    finally:
        conn.close()
    return ids


def _seed_tasks_with_statuses(spec: list[tuple[str, str]]) -> None:
    """Create tasks and force each to ``(status, assignee)`` for backlog reads."""
    from hermes_cli import kanban_db as kb

    conn = sqlite3.connect(str(kb.kanban_db_path()))
    try:
        for i, (status, assignee) in enumerate(spec):
            task_id = kb.create_task(
                conn,
                title=f"limits-backlog-task-{i}",
                assignee=assignee,
                created_by="hermes-kanban-capacity-tests",
            )
            conn.execute(
                "UPDATE tasks SET status = ? WHERE id = ?", (status, task_id)
            )
            conn.commit()
    finally:
        conn.close()


@pytest.fixture
def limits_home(tmp_path, monkeypatch):
    """Isolated HERMES_HOME + kanban home with the fixture pool config.

    ``tester-3`` gets a profile config whose provider classifies as cloud;
    the other tester profiles have no config and classify ``unknown``,
    which the local pool counts fail-closed.
    """
    home = tmp_path / "hermes-home"
    home.mkdir()

    (home / "config.yaml").write_text(FIXTURE_CONFIG, encoding="utf-8")
    cloud_profile = home / "profiles" / "tester-3"
    cloud_profile.mkdir(parents=True)
    (cloud_profile / "config.yaml").write_text(
        "model:\n  provider: openrouter-codex\n  default: some-cloud-model\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    for var in (
        "HERMES_KANBAN_DB",
        "HERMES_KANBAN_BOARD",
        "HERMES_KANBAN_TASK",
        "HERMES_KANBAN_RUN_ID",
        "HERMES_TENANT",
        # The fixture simulates the dispatcher-owning process, not a spawned
        # descendant worker: lift the descendant Kanban-path fence for the
        # isolated root only (the real board lineage stays untouched).
        "HERMES_DELEGATED_CHILD_CONTEXT",
    ):
        monkeypatch.delenv(var, raising=False)
    from hermes_cli import kanban_db_connect as kbc

    kbc.init_db()
    return home


def _make_client(auth_required: bool = False, verified_identity=None) -> TestClient:
    api = _load_plugin_api()
    app = FastAPI()
    app.state.auth_required = auth_required
    if verified_identity is not None:
        @app.middleware("http")
        async def _simulated_core_gate(request, call_next):  # pragma: no cover - shim
            # Simulates the core dashboard gate having already VERIFIED the
            # identity (that is what sets request.state.session upstream).
            request.state.session = verified_identity
            return await call_next(request)
    app.include_router(api.router, prefix=PREFIX)
    return TestClient(app)


# ---------------------------------------------------------------------------
# Identity — manifest, loader name, API route
# ---------------------------------------------------------------------------

def test_plugin_identity_manifest_and_api_route(limits_home):
    """The manifest, plugin loader name and API route share one identity."""
    manifest_path = REPO_ROOT / "dashboard" / "manifest.json"
    plugin_path = REPO_ROOT / "plugin.yaml"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert "name: hermes-kanban-capacity" in plugin_path.read_text(encoding="utf-8")
    assert manifest["name"] == "hermes-kanban-capacity"
    # Display label is human-readable; identity stays in name/tab path.
    assert manifest["label"] == "Kanban Capacity"
    assert manifest["tab"] == {
        "path": "/hermes-kanban-capacity",
        "position": "end",
    }
    assert manifest["icon"] == "Gauge"

    client = _make_client()
    assert client.get(PREFIX + "/limits").status_code == 200
    assert client.get("/api/plugins/capacity-limits/limits").status_code == 404


# ---------------------------------------------------------------------------
# GET /limits — saved-vs-effective semantics
# ---------------------------------------------------------------------------

def test_get_limits_labels_saved_vs_effective_per_layer(limits_home):
    client = _make_client()
    response = client.get(PREFIX + "/limits")
    assert response.status_code == 200
    body = response.json()

    live = _expected_cap_regime()
    # The regime flag the UI save-note copy branches on must agree with the
    # baseline's contract: source truth when the version identity is
    # provable, fail-closed boot-loaded when it is not (CI harness shape).
    assert body["live_caps"] is live

    by_key = {entry["key"]: entry for entry in body["limits"]}
    for key in (
        "kanban.max_in_progress",
        "kanban.max_in_progress_per_profile",
        "kanban.max_spawn",
    ):
        entry = by_key[key]
        assert entry["saved"] is not None, key
        # A configured cap has no "default for unset" to show.
        assert "default_when_unset" not in entry, key
        if live:
            # Live-cap regime (#162108): the dispatcher re-reads every tick,
            # so the saved cap is what gets enforced from the next tick on.
            assert entry["effective"] == entry["saved"], key
            assert entry["restart_required"] is False, key
            assert "tick" in entry["reason"], key
        else:
            # Boot-loaded regime: no public seam exposes the boot-loaded
            # value: it must NOT be fabricated from the saved YAML.
            assert entry["effective"] is None, key
            assert entry["restart_required"] is True, key
            assert "boot" in entry["reason"], key

    for pool in ("local-serial-llm", "cloud-parallel-llm"):
        entry = by_key[f"kanban.worker_resources.{pool}.capacity"]
        # Issue #19: this plugin never enforces pool capacity and cannot
        # observe gateway adapters — effective is never fabricated from the
        # saved YAML, and restart semantics are unknown (None), not asserted.
        assert entry["effective"] is None, pool
        assert entry["restart_required"] is None, pool
        assert "adapter" in entry["reason"], pool
        # Config-declared backend rides with the limit so the purpose hint
        # renders even when pool usage is unavailable.
        assert entry["backend"] == ("local" if pool.startswith("local") else "cloud"), pool

    # Independent layers: the global cap is the boot key, never a pool sum
    # (fixture pool sums to 17, global saved is 16).
    total = body["usage"]["total"]
    assert total["capacity"] == 16
    assert body["layers_independent"] is True


def test_backlog_counts_ready_and_review_and_excludes_todo_triage(limits_home):
    """Queue backlog = the statuses that consume the dispatcher spawn budget.

    ``todo``/``triage`` are not dispatchable yet and must not inflate the
    number (Issue #9).
    """
    _seed_tasks_with_statuses([
        ("ready", "tester-backlog"),
        ("ready", "tester-backlog"),
        ("review", "tester-backlog"),
        ("todo", "tester-backlog"),
        ("triage", "tester-other"),
    ])
    body = _make_client().get(PREFIX + "/limits").json()
    assert body["usage"]["backlog"] == {"ready": 2, "review": 1, "total": 3}

    per = {e["profile"]: e for e in body["usage"]["per_profile"]}
    assert per["tester-backlog"]["waiting"] == 3
    assert per["tester-backlog"]["used"] == 0
    # triage-only profiles never appear as waiting.
    assert "tester-other" not in per


def test_unset_global_cap_reports_memory_derived_default(limits_home):
    """Unset is not unlimited: the public Core memory-derived default must
    surface as ``default_when_unset`` — and never as ``effective``."""
    cfg = limits_home / "config.yaml"
    cfg.write_text(
        FIXTURE_CONFIG.replace("  max_in_progress: 16\n", ""), encoding="utf-8"
    )
    body = _make_client().get(PREFIX + "/limits").json()
    by_key = {e["key"]: e for e in body["limits"]}
    entry = by_key["kanban.max_in_progress"]
    assert entry["saved"] is None
    derived = entry.get("default_when_unset")
    # On Linux: clamp(MemTotal/guard, floor, ceiling). Other platforms may
    # honestly report None; a fabricated or live-value claim is not allowed.
    assert derived is None or (isinstance(derived, int) and not isinstance(derived, bool) and derived >= 1)
    assert entry["effective"] is None
    # Only the unset global cap carries the derived default.
    assert "default_when_unset" not in by_key["kanban.max_spawn"]


def test_boot_fresh_entry_publishes_saved_as_effective_without_restart():
    """When the enforcing dispatcher demonstrably booted the current config,
    the saved value IS the live boot value: publish it and drop the restart
    claim. Unset caps still never publish an effective value."""
    api = _load_plugin_api()
    kanban = {"max_in_progress": 17, "max_spawn": 8}
    fresh = api._global_limit_entry("kanban.max_in_progress", kanban, boot_fresh=True)
    assert fresh["saved"] == 17 and fresh["effective"] == 17
    assert fresh["restart_required"] is False
    assert "identical to the saved one" in fresh["reason"]
    stale = api._global_limit_entry("kanban.max_in_progress", kanban, boot_fresh=False)
    assert stale["effective"] is None and stale["restart_required"] is True
    unset = api._global_limit_entry("kanban.max_in_progress", {}, boot_fresh=True)
    assert unset["effective"] is None
    assert unset["restart_required"] is False
    assert "default_when_unset" in unset


def test_dispatcher_boot_fresh_fails_closed_without_lock(tmp_path):
    api = _load_plugin_api()
    assert api._dispatcher_boot_fresh(tmp_path) is False


def _fake_boot_holder(monkeypatch, api, home: Path, boot_epoch: float):
    """Pin the observation seams: holder pid, its start epoch, its home."""
    import os as _os
    import time as _time

    uptime = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    ticks = (boot_epoch - (_time.time() - uptime)) * _os.sysconf("SC_CLK_TCK")
    monkeypatch.setattr(api, "_lock_holder_pid", lambda p: 4242)
    monkeypatch.setattr(api, "_proc_start_ticks", lambda pid: int(ticks))
    monkeypatch.setattr(api, "_process_hermes_home", lambda pid: home)


def _write_boot_copy(home: Path, name: str, body: str, mtime: float) -> None:
    backups = home / "backups" / "config"
    backups.mkdir(parents=True, exist_ok=True)
    path = backups / name
    path.write_text(body, encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_dispatcher_boot_fresh_compares_boot_copy_content(tmp_path, monkeypatch):
    """Content, not mtime: Core rewrites config.yaml at boot, so freshness is
    decided by the last-known-good copies' kanban sections."""
    api = _load_plugin_api()
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("kanban:\n  max_in_progress: 17\n", encoding="utf-8")
    now = time.time()
    boot_epoch = now - 300.0
    _write_boot_copy(home, "config.yaml.good.20260101-000000",
                     "kanban:\n  max_in_progress: 17\n", now - 200.0)
    _fake_boot_holder(monkeypatch, api, home, boot_epoch)
    assert api._dispatcher_boot_fresh(tmp_path) is True
    # A save after boot that no boot copy reflects is stale, never fresh.
    (home / "config.yaml").write_text("kanban:\n  max_in_progress: 20\n", encoding="utf-8")
    assert api._dispatcher_boot_fresh(tmp_path) is False


def test_dispatcher_boot_fresh_survives_normalisation_rewrite(tmp_path, monkeypatch):
    """A post-boot rewrite outside the kanban section (Core normalisation)
    must not resurrect the restart claim."""
    api = _load_plugin_api()
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(
        "kanban:\n  max_in_progress: 17\nother:\n  touched: true\n", encoding="utf-8"
    )
    now = time.time()
    _write_boot_copy(home, "config.yaml.good.20260101-000000",
                     "kanban:\n  max_in_progress: 17\n", now - 200.0)
    _fake_boot_holder(monkeypatch, api, home, now - 300.0)
    assert api._dispatcher_boot_fresh(tmp_path) is True


def test_dispatcher_boot_fresh_requires_copy_evidence(tmp_path, monkeypatch):
    api = _load_plugin_api()
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("kanban:\n  max_in_progress: 17\n", encoding="utf-8")
    _fake_boot_holder(monkeypatch, api, home, time.time() - 300.0)
    # Holder observed, but no last-known-good copies at all: unobservable.
    assert api._dispatcher_boot_fresh(tmp_path) is False


@pytest.mark.skipif(sys.platform != "linux", reason="requires /proc and flock")
def test_lock_holder_pid_matches_the_real_flock_owner(tmp_path):
    import fcntl

    api = _load_plugin_api()
    lock = tmp_path / ".dispatcher.lock"
    with lock.open("w") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert api._lock_holder_pid(lock) == os.getpid()
    assert api._lock_holder_pid(lock) is None


def test_get_limits_reports_boot_applied_when_holder_is_fresh(limits_home, monkeypatch):
    api = _load_plugin_api()
    monkeypatch.setattr(api, "_dispatcher_boot_fresh", lambda root: True)
    app = FastAPI()
    app.state.auth_required = False
    app.include_router(api.router, prefix=PREFIX)
    body = TestClient(app).get(PREFIX + "/limits").json()
    by_key = {e["key"]: e for e in body["limits"]}
    entry = by_key["kanban.max_in_progress"]
    assert entry["saved"] == 16 and entry["effective"] == 16
    assert entry["restart_required"] is False
    assert body["usage"]["total"]["capacity_effective"] == 16
    assert body["usage"]["total"]["restart_required"] is False
    for row in body["usage"]["per_profile"]:
        assert row["capacity_effective"] == row["capacity"]
        assert row["restart_required"] is False


# ---------------------------------------------------------------------------
# Issue #15 — live-cap regime (per-tick re-read of the three caps, v0.23.6+)
# ---------------------------------------------------------------------------

def test_live_regime_publishes_caps_without_boot_observation(limits_home, monkeypatch):
    """Live-cap regime (#162108): the per-tick re-read makes the saved cap
    effective from the next tick on — no dispatcher-lock/boot-copy
    observation required. The timing keys stay boot-loaded in this regime."""
    api = _load_plugin_api()
    monkeypatch.setattr(api, "_live_caps_supported", lambda: True)
    monkeypatch.setattr(api, "_dispatcher_boot_fresh", lambda root: False)
    app = FastAPI()
    app.state.auth_required = False
    app.include_router(api.router, prefix=PREFIX)
    body = TestClient(app).get(PREFIX + "/limits").json()
    assert body["live_caps"] is True
    by_key = {e["key"]: e for e in body["limits"]}
    for key in ("kanban.max_in_progress", "kanban.max_in_progress_per_profile",
                "kanban.max_spawn"):
        entry = by_key[key]
        assert entry["restart_required"] is False, key
        assert entry["effective"] == entry["saved"], key
        assert "tick" in entry["reason"], key
    for key in ("kanban.dispatch_interval_seconds", "kanban.failure_limit",
                "kanban.dispatch_stale_timeout_seconds"):
        assert by_key[key]["restart_required"] is True, key
        assert by_key[key]["effective"] is None, key
        assert "boot" in by_key[key]["reason"], key
    total = body["usage"]["total"]
    assert total["restart_required"] is False
    assert total["capacity_effective"] == 16
    for row in body["usage"]["per_profile"]:
        assert row["restart_required"] is False
        assert row["capacity_effective"] == row["capacity"]


def test_live_regime_unset_cap_publishes_no_effective_number(limits_home, monkeypatch):
    """Unset never becomes a number: the live dispatcher applies the
    memory-derived default, which rides along as ``default_when_unset``."""
    cfg = limits_home / "config.yaml"
    cfg.write_text(
        FIXTURE_CONFIG.replace("  max_in_progress: 16\n", ""), encoding="utf-8"
    )
    api = _load_plugin_api()
    monkeypatch.setattr(api, "_live_caps_supported", lambda: True)
    app = FastAPI()
    app.state.auth_required = False
    app.include_router(api.router, prefix=PREFIX)
    body = TestClient(app).get(PREFIX + "/limits").json()
    entry = {e["key"]: e for e in body["limits"]}["kanban.max_in_progress"]
    assert entry["saved"] is None
    assert entry["effective"] is None
    assert entry["restart_required"] is False
    assert "default_when_unset" in entry
    assert body["usage"]["total"]["capacity_effective"] is None
    assert body["usage"]["total"]["restart_required"] is False


def test_live_regime_write_response(limits_home, monkeypatch):
    """PATCH under the live gate returns the next-tick semantics regardless
    of the baseline the suite happens to run on."""
    api = _load_plugin_api()
    monkeypatch.setattr(api, "_live_caps_supported", lambda: True)
    app = FastAPI()
    app.state.auth_required = False
    app.include_router(api.router, prefix=PREFIX)
    patched = TestClient(app).patch(
        PREFIX + "/limits", json={"key": "kanban.max_spawn", "value": 4}
    )
    assert patched.status_code == 200
    entry = patched.json()["limit"]
    assert entry["saved"] == 4
    assert entry["effective"] == 4
    assert entry["restart_required"] is False
    assert "tick" in entry["reason"]


def test_live_cap_gate_fails_closed_on_unknown_or_broken_version(monkeypatch):
    """The live-cap claim is earned by a provable version only: unknown
    provenance, a non-version identity, or a resolution failure all keep the
    boot-loaded regime — claiming a restart-free application the core does
    not perform would strand an operator's edit."""
    import hermes_cli.plugins_manifest as pm

    api = _load_plugin_api()
    for broken in ("unknown", "", "git.abcdef0", "v", None):
        monkeypatch.setattr(pm, "running_hermes_version", lambda b=broken: b)
        assert api._live_caps_supported() is False, broken

    def boom():
        raise OSError("install stamp unreadable")

    monkeypatch.setattr(pm, "running_hermes_version", boom)
    assert api._live_caps_supported() is False


def test_live_cap_gate_tracks_the_running_version(monkeypatch):
    """Provable versions flip the gate: >= 0.23.6 live, older boot-loaded."""
    import hermes_cli.plugins_manifest as pm

    api = _load_plugin_api()
    for version, expected in (
        ("1.0.0", True),
        ("0.24.0", True),
        ("0.23.6", True),
        ("0.23.5", False),
    ):
        monkeypatch.setattr(pm, "running_hermes_version", lambda v=version: v)
        assert api._live_caps_supported() is expected, version


def test_ui_live_cap_key_list_matches_the_backend_whitelist():
    """The dashboard save-note copy branches on the live-cap key class; the
    UI's list must stay exactly the backend's LIVE_CAP_KEYS (which the
    Core-source tripwire in test_core_semantics_copy.py binds to Core's
    ``_LIVE_CAP_PARSERS``). A drift would word the wrong note class."""
    import re

    api = _load_plugin_api()
    ui_source = (REPO_ROOT / "dashboard" / "dist" / "index.js").read_text(encoding="utf-8")
    match = re.search(r"const LIVE_CAP_KEYS = \[([^\]]*)\];", ui_source)
    assert match, "the dashboard save-note logic must name the live-cap keys explicitly"
    ui_keys = set(re.findall(r"\"(kanban\.[^\"]+)\"", match.group(1)))
    assert ui_keys == set(api.LIVE_CAP_KEYS), (ui_keys, set(api.LIVE_CAP_KEYS))


def test_dispatcher_timing_keys_are_listed_with_boot_semantics(limits_home):
    """Issue #11: the three dispatcher-timing keys are exposed as boot-loaded
    settings - saved shown, effective honestly unavailable, restart required."""
    body = _make_client().get(PREFIX + "/limits").json()
    by_key = {e["key"]: e for e in body["limits"]}
    for key, saved in (
        ("kanban.dispatch_interval_seconds", 30),
        ("kanban.failure_limit", 3),
        ("kanban.dispatch_stale_timeout_seconds", 900),
    ):
        entry = by_key[key]
        assert entry["saved"] == saved, key
        assert entry["effective"] is None, key
        assert entry["restart_required"] is True, key
        assert "boot" in entry["reason"], key
        assert "default_when_unset" not in entry, key


def test_stale_timeout_zero_is_a_valid_write_and_others_floor_at_one(limits_home):
    """0 is the documented 'disable stale detection' value for
    dispatch_stale_timeout_seconds; the other timing keys reject 0."""
    client = _make_client()
    ok = client.patch(
        PREFIX + "/limits",
        json={"key": "kanban.dispatch_stale_timeout_seconds", "value": 0},
    )
    assert ok.status_code == 200
    assert ok.json()["limit"]["saved"] == 0
    listed = {e["key"]: e for e in client.get(PREFIX + "/limits").json()["limits"]}
    assert listed["kanban.dispatch_stale_timeout_seconds"]["saved"] == 0

    before_sha = _config_sha(limits_home)
    rejected = client.patch(
        PREFIX + "/limits", json={"key": "kanban.dispatch_interval_seconds", "value": 0}
    )
    assert rejected.status_code == 400
    assert ">= 1" in rejected.json()["detail"]
    assert _config_sha(limits_home) == before_sha


def test_unset_dispatcher_timing_keys_report_merged_core_defaults(limits_home):
    """Unset timing keys stay truthful through the merged config: all three
    timing keys carry concrete values in Core's DEFAULT_CONFIG (60 / 2 /
    14400), which load_config() merges, so they surface as saved - the value
    a fresh boot applies - and never as effective."""
    cfg = limits_home / "config.yaml"
    text = cfg.read_text(encoding="utf-8")
    for line in ("  dispatch_interval_seconds: 30\n", "  failure_limit: 3\n",
                 "  dispatch_stale_timeout_seconds: 900\n"):
        text = text.replace(line, "")
    cfg.write_text(text, encoding="utf-8")

    body = _make_client().get(PREFIX + "/limits").json()
    by_key = {e["key"]: e for e in body["limits"]}
    for key, merged_default in (
        ("kanban.dispatch_interval_seconds", 60),      # Core DEFAULT_CONFIG
        ("kanban.failure_limit", 2),                   # Core DEFAULT_CONFIG
        ("kanban.dispatch_stale_timeout_seconds", 14400),  # Core DEFAULT_CONFIG
    ):
        entry = by_key[key]
        assert entry["saved"] == merged_default, key
        assert "default_when_unset" not in entry, key
        assert entry["effective"] is None, key


def test_boot_saved_vs_effective_survives_write(limits_home):
    from gateway.kanban_watchers_dispatcher import _resolve_dispatcher_settings
    from hermes_cli import kanban_db as kb
    from hermes_cli.config import load_config

    live = _expected_cap_regime()
    client = _make_client()
    kanban_cfg = dict(load_config().get("kanban") or {})
    boot = _resolve_dispatcher_settings(kanban_cfg, kb)
    assert boot.max_in_progress == 16

    patched = client.patch(PREFIX + "/limits", json={"key": "kanban.max_in_progress", "value": 20})
    assert patched.status_code == 200
    entry = patched.json()["limit"]
    assert entry["saved"] == 20
    if live:
        # Live regime: the write is what the next dispatcher tick enforces.
        assert entry["effective"] == 20
        assert entry["restart_required"] is False
    else:
        # The endpoint never fabricates 20 as effective until a boot loads it.
        assert entry["effective"] is None
        assert entry["restart_required"] is True

    # The boot snapshot object keeps the OLD value in both regimes: nothing
    # retro-applies the write to an already-resolved settings object (a
    # live-cap dispatcher refreshes its own caps on the next tick; that
    # refresh is core-internal and has no public seam to observe here).
    assert boot.max_in_progress == 16
    listed = {e["key"]: e for e in client.get(PREFIX + "/limits").json()["limits"]}
    assert listed["kanban.max_in_progress"]["saved"] == 20
    if live:
        assert listed["kanban.max_in_progress"]["effective"] == 20
        assert listed["kanban.max_in_progress"]["restart_required"] is False
    else:
        assert listed["kanban.max_in_progress"]["effective"] is None

    # A fresh fixture boot picks up the saved value (boot-load semantics).
    fresh = _resolve_dispatcher_settings(dict(load_config().get("kanban") or {}), kb)
    assert fresh.max_in_progress == 20


# ---------------------------------------------------------------------------
# Denied/malformed writes: rejected + config byte-untouched
# ---------------------------------------------------------------------------

BAD_WRITES = [
    pytest.param({"key": "kanban.max_in_progress", "value": True}, id="bool-true"),
    pytest.param({"key": "kanban.max_in_progress", "value": 0}, id="zero"),
    pytest.param({"key": "kanban.max_in_progress", "value": -5}, id="negative"),
    pytest.param({"key": "kanban.max_spawn", "value": 2.5}, id="float"),
    pytest.param({"key": "kanban.max_spawn", "value": "6"}, id="int-string"),
    pytest.param({"key": "kanban.max_spawn", "value": "abc"}, id="non-int-string"),
    pytest.param({"key": "kanban.nonexistent_dispatch_setting", "value": 5}, id="unknown-key"),
    pytest.param({"key": "kanban.dispatch_interval_seconds", "value": 7.5}, id="interval-float"),
    pytest.param({"key": "kanban.dispatch_stale_timeout_seconds", "value": -1}, id="stale-negative"),
    pytest.param({"key": "kanban.failure_limit", "value": 0}, id="failure-limit-zero"),
    pytest.param({"key": "kanban.max_in_progress", "value": 1001}, id="cap-above-maximum"),
    pytest.param({"key": "kanban.dispatch_interval_seconds", "value": 3601}, id="interval-above-maximum"),
    pytest.param({"key": "kanban.worker_resources.local-serial-llm.capacity", "value": 1001}, id="pool-capacity-above-maximum"),
    pytest.param({"key": "tools.sentinel.keep", "value": 3}, id="non-kanban-key"),
    pytest.param(
        {"key": "kanban.worker_resources.nonexistent-pool.capacity", "value": 7},
        id="unknown-pool-never-created",
    ),
    pytest.param({"key": "kanban.worker_resources.local-serial-llm.enabled", "value": 1}, id="pool-subkey"),
    pytest.param({"key": "", "value": 4}, id="empty-key"),
]


@pytest.mark.parametrize("payload", BAD_WRITES)
def test_denied_or_malformed_writes_leave_config_untouched(limits_home, payload):
    client = _make_client()
    before_sha = _config_sha(limits_home)
    response = client.patch(PREFIX + "/limits", json=payload)
    assert response.status_code in (400, 422), (payload, response.status_code)
    assert _config_sha(limits_home) == before_sha, "rejected write must not touch config.yaml"

    body = client.get(PREFIX + "/limits").json()
    saved = {entry["key"]: entry["saved"] for entry in body["limits"]}
    assert saved["kanban.max_in_progress"] == 16
    assert saved["kanban.max_spawn"] == 8
    assert saved["kanban.worker_resources.local-serial-llm.capacity"] == 5
    assert "kanban.worker_resources.nonexistent-pool.capacity" not in saved


def test_allowed_write_preserves_unrelated_sections(limits_home):
    import yaml

    client = _make_client()
    before_path = limits_home / "config.yaml"
    before_doc = yaml.safe_load(before_path.read_text(encoding="utf-8"))

    patched = client.patch(
        PREFIX + "/limits",
        json={"key": "kanban.worker_resources.cloud-parallel-llm.capacity", "value": 9},
    )
    assert patched.status_code == 200

    after_doc = yaml.safe_load(before_path.read_text(encoding="utf-8"))
    assert after_doc["tools"] == before_doc["tools"], "unrelated sections byte-preserved"
    assert after_doc["custom_providers"] == before_doc["custom_providers"]
    assert after_doc["kanban"]["max_in_progress"] == 16
    assert after_doc["kanban"]["max_in_progress_per_profile"] == 8
    assert after_doc["kanban"]["max_spawn"] == 8
    assert after_doc["kanban"]["dispatch_interval_seconds"] == 30
    assert after_doc["kanban"]["failure_limit"] == 3
    assert after_doc["kanban"]["dispatch_stale_timeout_seconds"] == 900
    assert after_doc["kanban"]["worker_resources"]["local-serial-llm"] == \
        before_doc["kanban"]["worker_resources"]["local-serial-llm"]
    assert after_doc["kanban"]["worker_resources"]["cloud-parallel-llm"]["capacity"] == 9
    # Assignee globs/backend selectors survive unchanged (never rewritten).
    assert after_doc["kanban"]["worker_resources"]["cloud-parallel-llm"]["assignees"] == \
        before_doc["kanban"]["worker_resources"]["cloud-parallel-llm"]["assignees"]


# ---------------------------------------------------------------------------
# Capability gate — identity gate authenticates; mutation re-asserts
# ---------------------------------------------------------------------------

def test_mutation_requires_verified_identity_when_dashboard_gated(limits_home):
    payload = {"key": "kanban.max_spawn", "value": 4}
    before_sha = _config_sha(limits_home)

    gated_client = _make_client(auth_required=True)
    denied = gated_client.patch(PREFIX + "/limits", json=payload)
    assert denied.status_code == 403
    assert _config_sha(limits_home) == before_sha

    allowed = _make_client(
        auth_required=True, verified_identity=SimpleNamespace(sub="operator")
    ).patch(PREFIX + "/limits", json=payload)
    assert allowed.status_code == 200
    assert allowed.json()["limit"]["saved"] == 4

    # Reads stay available to any authenticated (or ungated local) caller.
    assert gated_client.get(PREFIX + "/limits").status_code == 200


# ---------------------------------------------------------------------------
# Pool usage — native admission semantics, honest fail-open
# ---------------------------------------------------------------------------

def test_pool_usage_splits_by_backend(limits_home):
    """Per-pool used comes from running tasks classified by the plugin's own
    membership rules: glob + active-model backend. Profiles without a
    resolvable backend count toward the LOCAL pool fail-closed (never
    silently overrun scarce hardware by defaulting to cloud) and are
    excluded from the cloud pool."""
    _seed_running_tasks(3)           # tester-0..2 -> backend unknown -> local
    _seed_running_tasks(1, start=3)  # tester-3  -> cloud profile config
    body = _make_client().get(PREFIX + "/limits").json()
    by_pool = {p["pool"]: p for p in body["usage"]["pools"]}
    assert by_pool["local-serial-llm"]["backend"] == "local"
    assert by_pool["cloud-parallel-llm"]["backend"] == "cloud"
    assert by_pool["local-serial-llm"]["used"] == 3
    assert by_pool["cloud-parallel-llm"]["used"] == 1
    assert body["usage"]["by_backend"]["local"]["used"] == 3
    assert body["usage"]["by_backend"]["cloud"]["used"] == 1


def test_invalid_pool_config_reports_pools_unavailable_without_fabrication(limits_home):
    """A malformed worker_resources block: the endpoint stays 200, pools are
    explicitly unavailable with a reason, and no usage number is invented."""
    (limits_home / "config.yaml").write_text(
        FIXTURE_CONFIG.replace("capacity: 5", 'capacity: "five"'),
        encoding="utf-8",
    )
    response = _make_client().get(PREFIX + "/limits")
    assert response.status_code == 200
    body = response.json()
    usage = body["usage"]
    assert usage["pools_available"] is False
    assert usage["pools"] == []
    assert usage["by_backend"] == {}
    assert any("pool usage unavailable" in err for err in body["usage_errors"])

    # Saved limits are served truthfully as the literal config value (the
    # malformed string stays visible, not hidden); no usage number fabricated.
    by_key = {entry["key"]: entry for entry in body["limits"]}
    assert by_key["kanban.worker_resources.local-serial-llm.capacity"]["saved"] == "five"
    assert by_key["kanban.worker_resources.cloud-parallel-llm.capacity"]["saved"] == 12
    assert "total" in usage  # global layer is Core-only and stays available

# ---------------------------------------------------------------------------
# Enforcement markers (Issue #19) — observation, never inference
# ---------------------------------------------------------------------------

_MARKER_REL = Path("plugin-data") / "kanban-pool-admission" / "instances"


def _write_marker(home: Path, name: str, *, pid, start, state="ok", profile=None):
    root = home / _MARKER_REL
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(json.dumps({
        "gateway_pid": pid,
        "proc_start_ticks": start,
        "state": state,
        "adapter_version": "0.1.0",
        "core_version": "0.23.5",
        "installed_at": "2026-11-29T00:00:00Z",
        "profile": profile,
    }), encoding="utf-8")


def _own_ticks():
    api = _load_plugin_api()
    ticks = api._proc_start_ticks(os.getpid())
    assert ticks is not None, "test requires /proc (Linux)"
    return ticks


def _enforcement(body):
    return body["enforcement"]


def test_no_saved_equals_effective_claim_can_return():
    """Regression guard (Issue #19): the fabricated pool claim 'saved ==
    effective / live on the next claim' must never return to the backend."""
    source = (REPO_ROOT / "dashboard" / "plugin_api.py").read_text(encoding="utf-8")
    assert "saved == effective" not in source
    assert "next claim without a restart" not in source


def test_enforcement_unverified_without_markers(limits_home):
    body = _make_client().get(PREFIX + "/limits").json()
    enf = _enforcement(body)
    assert enf["state"] == "unverified"
    assert enf["live_instances"] == []
    assert enf["stale_markers"] == 0


def test_enforcement_verified_with_live_gateway_marker(limits_home):
    _write_marker(limits_home, "default.json", pid=os.getpid(), start=_own_ticks())
    body = _make_client().get(PREFIX + "/limits").json()
    enf = _enforcement(body)
    assert enf["state"] == "verified"
    assert len(enf["live_instances"]) == 1
    assert enf["live_instances"][0]["gateway_pid"] == os.getpid()


def test_verified_marker_publishes_pool_effective(limits_home):
    """With a LIVE gateway-side admission marker observed, the gate re-reads
    config at claim time, so effective == saved and no restart is required.
    Without the marker (other tests) effective stays null."""
    _write_marker(limits_home, "default.json", pid=os.getpid(), start=_own_ticks())
    body = _make_client().get(PREFIX + "/limits").json()
    by_key = {e["key"]: e for e in body["limits"]}
    entry = by_key["kanban.worker_resources.local-serial-llm.capacity"]
    assert entry["effective"] == entry["saved"] == 5
    assert entry["restart_required"] is False
    # Global keys keep their own regime semantics regardless of pool markers.
    gk = by_key["kanban.max_in_progress"]
    if _expected_cap_regime():
        assert gk["effective"] == 16 and gk["restart_required"] is False
    else:
        assert gk["effective"] is None and gk["restart_required"] is True


def test_enforcement_marker_with_mismatched_starttime_is_stale(limits_home):
    """PID reuse must not fake liveness: same pid, wrong starttime = dead."""
    _write_marker(limits_home, "reused.json",
                  pid=os.getpid(), start=_own_ticks() + 12345)
    body = _make_client().get(PREFIX + "/limits").json()
    enf = _enforcement(body)
    assert enf["state"] == "unverified"
    assert enf["stale_markers"] == 1
    assert enf["live_instances"] == []


def test_enforcement_state_precedence_degraded_then_disabled(limits_home):
    ticks = _own_ticks()
    _write_marker(limits_home, "a.json", pid=os.getpid(), start=ticks, state="ok")
    _write_marker(limits_home, "b.json", pid=os.getpid(), start=ticks, state="degraded")
    body = _make_client().get(PREFIX + "/limits").json()
    assert _enforcement(body)["state"] == "degraded"
    _write_marker(limits_home, "c.json", pid=os.getpid(), start=ticks, state="disabled")
    body = _make_client().get(PREFIX + "/limits").json()
    assert _enforcement(body)["state"] == "disabled"


def test_enforcement_scans_profile_homes(limits_home):
    profile_home = limits_home / "profiles" / "worker-a"
    _write_marker(profile_home, "gw.json",
                  pid=os.getpid(), start=_own_ticks(), profile="worker-a")
    body = _make_client().get(PREFIX + "/limits").json()
    enf = _enforcement(body)
    assert enf["state"] == "verified"
    assert enf["live_instances"][0]["profile"] == "worker-a"


def test_enforcement_malformed_marker_is_reported_not_fatal(limits_home):
    root = limits_home / _MARKER_REL
    root.mkdir(parents=True)
    (root / "broken.json").write_text("{not json", encoding="utf-8")
    response = _make_client().get(PREFIX + "/limits")
    assert response.status_code == 200
    enf = _enforcement(response.json())
    assert enf["state"] == "unverified"
    assert any("malformed" in err for err in enf["errors"])


def test_enforcement_unknown_marker_state_counts_degraded(limits_home):
    """A live adapter claiming a nonsense state cannot upgrade itself to ok."""
    _write_marker(limits_home, "weird.json",
                  pid=os.getpid(), start=_own_ticks(), state="super-healthy")
    body = _make_client().get(PREFIX + "/limits").json()
    assert _enforcement(body)["state"] == "degraded"

# ---------------------------------------------------------------------------
# GET /usage — read-only usage envelope (watermark + bridge passthrough)
# ---------------------------------------------------------------------------

def test_get_usage_envelope_shape_and_full_history_default(limits_home):
    """No watermark file -> full-history read; envelope never fabricates."""
    client = _make_client()
    response = client.get(PREFIX + "/usage")
    assert response.status_code == 200
    body = response.json()
    assert body["watermark"] == {"since": None, "set_at": None}
    assert body["bridge_providers"] == []
    # Exactly one of report/error is populated — a failed read is visible,
    # never a zeroed report.
    assert (body["report"] is None) != (body["error"] is None)
    if body["report"] is not None:
        assert body["report"]["schema_id"] == "kanban-usage-read-v3"
        assert body["report"]["read_only"] is True
        assert body["report"]["usage_since"] is None


def test_get_usage_surfaces_watermark_window(limits_home):
    """The slash command's watermark file drives the dashboard window."""
    baseline = limits_home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
    baseline.parent.mkdir(parents=True)
    baseline.write_text(json.dumps({"since": 1795972042, "set_at": "2026-11-30T02:07:22"}), encoding="utf-8")
    body = _make_client().get(PREFIX + "/usage").json()
    assert body["watermark"] == {"since": 1795972042, "set_at": "2026-11-30T02:07:22"}
    if body["report"] is not None:
        assert body["report"]["usage_since"] == 1795972042


def test_get_usage_corrupt_watermark_reads_full_history(limits_home):
    baseline = limits_home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
    baseline.parent.mkdir(parents=True)
    baseline.write_text("{not json", encoding="utf-8")
    body = _make_client().get(PREFIX + "/usage").json()
    assert body["watermark"] == {"since": None, "set_at": None}


def test_get_usage_bridge_providers_passthrough_normalised(limits_home):
    """Host-declared bridge settings reach the renderer lowercased and sorted;
    malformed entries are dropped, never guessed."""
    config = limits_home / "config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8")
        + "plugins:\n"
        "  entries:\n"
        "    hermes-kanban-capacity:\n"
        "      settings:\n"
        "        bridge_providers:\n"
        "          - Antigravity-ACP\n"
        "          - '  Inkling-Local  '\n"
        "          - 42\n",
        encoding="utf-8",
    )
    body = _make_client().get(PREFIX + "/usage").json()
    assert body["bridge_providers"] == ["antigravity-acp", "inkling-local"]


def test_get_usage_is_read_only(limits_home):
    """The usage route never mutates watermark or config state."""
    baseline = limits_home / "plugin-data" / "kanban-usage" / "usage-baseline.json"
    baseline.parent.mkdir(parents=True)
    baseline.write_text(json.dumps({"since": 123, "set_at": "x"}), encoding="utf-8")
    before = (baseline.read_bytes(), _config_sha(limits_home))
    _make_client().get(PREFIX + "/usage")
    assert (baseline.read_bytes(), _config_sha(limits_home)) == before


def test_canonical_write_uses_public_save_config_and_deep_merges_kanban(limits_home, monkeypatch):
    """Writes use public save_config(..., merge_existing=True) and never private helpers."""
    import yaml
    from hermes_cli import config as hconfig

    source = PLUGIN_API_PATH.read_text(encoding="utf-8")
    assert "_set_nested" not in source
    assert "_write_user_config" not in source

    calls = []
    real_save_config = hconfig.save_config

    def spy_save_config(cfg, **kwargs):
        calls.append((cfg, kwargs))
        return real_save_config(cfg, **kwargs)

    monkeypatch.setattr(hconfig, "save_config", spy_save_config)

    # Remove failure_limit from raw YAML to verify default-equal writes also persist.
    cfg_path = limits_home / "config.yaml"
    cfg_path.write_text(
        cfg_path.read_text(encoding="utf-8").replace("  failure_limit: 3\n", ""),
        encoding="utf-8",
    )

    client = _make_client()
    r1 = client.patch(PREFIX + "/limits", json={"key": "kanban.max_spawn", "value": 4})
    assert r1.status_code == 200
    r2 = client.patch(
        PREFIX + "/limits",
        json={"key": "kanban.worker_resources.cloud-parallel-llm.capacity", "value": 9},
    )
    assert r2.status_code == 200
    r3 = client.patch(PREFIX + "/limits", json={"key": "kanban.failure_limit", "value": 2})
    assert r3.status_code == 200

    assert calls[0][0] == {"kanban": {"max_spawn": 4}}
    assert calls[0][1]["merge_existing"] is True
    assert calls[1][0] == {"kanban": {"worker_resources": {"cloud-parallel-llm": {"capacity": 9}}}}
    assert calls[1][1]["merge_existing"] is True
    assert calls[2][0] == {"kanban": {"failure_limit": 2}}
    assert calls[2][1]["merge_existing"] is True

    doc = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert doc["kanban"]["max_in_progress"] == 16
    assert doc["kanban"]["max_in_progress_per_profile"] == 8
    assert doc["kanban"]["max_spawn"] == 4
    assert doc["kanban"]["failure_limit"] == 2
    assert doc["kanban"]["worker_resources"]["local-serial-llm"]["capacity"] == 5
    assert doc["kanban"]["worker_resources"]["cloud-parallel-llm"]["capacity"] == 9
    assert doc["kanban"]["worker_resources"]["cloud-parallel-llm"]["backend"] == "cloud"
    assert doc["tools"] == {"sentinel": {"keep": "exact-value-42"}}
    assert doc["custom_providers"] == [{"name": "keep-me"}]


@pytest.mark.skipif(sys.platform != "linux", reason="requires /proc (Linux)")
def test_process_hermes_home_matches_marker_roots_without_proc_environ(tmp_path, monkeypatch):
    """_process_hermes_home never reads /proc/<pid>/environ; it matches known homes
    from _marker_roots and fails closed when unmatched or ambiguous."""
    source = PLUGIN_API_PATH.read_text(encoding="utf-8")
    assert "/environ" not in source

    real_read_bytes = Path.read_bytes

    def forbid_proc_environ(self):
        if str(self).startswith("/proc/") and str(self).endswith("/environ"):
            raise AssertionError(f"forbidden /proc environ read: {self}")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", forbid_proc_environ)

    home = tmp_path / "hermes-home"
    home.mkdir()
    profile_home = home / "profiles" / "worker-a"
    profile_home.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))

    api = _load_plugin_api()
    pid = os.getpid()
    ticks = _own_ticks()

    # No matching identity record or marker -> fail closed (None -> restart_required).
    assert api._process_hermes_home(pid) is None

    # Main home matches via gateway.pid (pid + starttime).
    (home / "gateway.pid").write_text(
        json.dumps({"pid": pid, "start_time": ticks, "hermes_home": str(home)}),
        encoding="utf-8",
    )
    assert api._process_hermes_home(pid) == home

    # Stale/mismatched start_time (PID reuse) fails closed.
    (home / "gateway.pid").write_text(
        json.dumps({"pid": pid, "start_time": ticks + 999, "hermes_home": str(home)}),
        encoding="utf-8",
    )
    assert api._process_hermes_home(pid) is None

    # Profile home matches via live marker under _marker_roots.
    _write_marker(profile_home, "gw.json", pid=pid, start=ticks, profile="worker-a")
    assert api._process_hermes_home(pid) == profile_home

    # Ambiguous match (both main home and profile home claim same (pid, ticks)) -> None.
    (home / "gateway.pid").write_text(
        json.dumps({"pid": pid, "start_time": ticks, "hermes_home": str(home)}),
        encoding="utf-8",
    )
    assert api._process_hermes_home(pid) is None


def test_read_only_connect_refuses_missing_and_opens_special_chars(tmp_path):
    """Read helpers must never create a DB and must encode special-char paths."""
    api = _load_plugin_api()
    missing = tmp_path / "no such?board" / "kanban.db"
    with pytest.raises(ValueError):
        api._read_only_connect(missing)
    assert not missing.exists()

    weird = tmp_path / "weird ? # dir"
    weird.mkdir()
    db_path = weird / "kanban.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (42)")
    conn.commit()
    conn.close()
    ro = api._read_only_connect(db_path)
    try:
        assert ro.execute("SELECT x FROM t").fetchone()[0] == 42
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t VALUES (1)")
    finally:
        ro.close()


def test_read_only_connect_error_does_not_leak_path(tmp_path):
    api = _load_plugin_api()
    secret_path = tmp_path / "private-home" / "kanban.db"
    with pytest.raises(ValueError, match="^source database unavailable$") as excinfo:
        api._read_only_connect(secret_path)
    assert str(tmp_path) not in str(excinfo.value)


def test_get_usage_error_is_type_only_and_leaks_no_path(tmp_path, monkeypatch):
    import types

    api = _load_plugin_api()
    monkeypatch.setattr(api, "_dashboard_home", lambda: tmp_path)
    monkeypatch.setattr(api, "_runtime_config", lambda: {})
    monkeypatch.setattr(
        api, "_load_watermark",
        lambda: types.SimpleNamespace(read=lambda home: {"since": None, "set_at": None}),
    )

    def _boom(*args, **kwargs):
        raise OSError(f"disk failure at {tmp_path}/secret/kanban.db")

    monkeypatch.setattr(
        api, "_load_usage",
        lambda: types.SimpleNamespace(BOARD_RE=api.__dict__.get("BOARD_RE") or None,
                                      summarise=_boom),
    )
    # get_usage validates scope against usage.BOARD_RE only when board given;
    # call unscoped so the fake engine is reached.
    body = api.get_usage()
    assert body["report"] is None
    assert body["error"] == "OSError"
    assert str(tmp_path) not in str(body)


def test_post_usage_purge_500_detail_leaks_no_path(tmp_path, monkeypatch):
    import types

    api = _load_plugin_api()
    monkeypatch.setattr(api, "_dashboard_home", lambda: tmp_path)
    usage_mod = types.SimpleNamespace(
        BOARD_RE=__import__("re").compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z"),
        PROFILE_RE=__import__("re").compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z"),
        parse_since=lambda v: 0,
        parse_until=lambda v: 0,
    )
    monkeypatch.setattr(api, "_load_usage", lambda: usage_mod)

    def _boom(*args, **kwargs):
        raise OSError(f"sqlite failure at {tmp_path}/secret/kanban.db")

    monkeypatch.setattr(api, "_load_purge", lambda: types.SimpleNamespace(purge=_boom))
    request = types.SimpleNamespace(
        app=types.SimpleNamespace(state=types.SimpleNamespace(auth_required=False)),
        state=types.SimpleNamespace(),
    )
    with pytest.raises(api.HTTPException) as excinfo:
        api.post_usage_purge(request, {})
    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == "purge failed: OSError"
    assert str(tmp_path) not in str(excinfo.value.detail)
