"""Contract tests for the pool membership + usage semantics (``admission.py``).

Covers: pool config parsing, backend classification (explicit local URL,
cloud provider, host-declared bridge loopback exception, unknown
fail-closed), glob membership, and cross-board running-task counts.

The module is pure observation — it patches no Core function and writes no
markers (issue #36; the stock-loader probe in
``tests/test_registration_stock_hermes.py`` guards that boundary). The
dashboard's marker OBSERVATION is covered by
``tests/test_capacity_dashboard_plugin.py``.

Isolated HERMES_HOME + kanban home per test.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("hermes_cli.config")

REPO_ROOT = Path(__file__).resolve().parents[1]
ADMISSION_PATH = REPO_ROOT / "admission.py"

POOLS_CONFIG = """\
kanban:
  worker_resources:
    local-pool:
      capacity: 1
      backend: local
      assignees:
        - tester-*
    cloud-pool:
      capacity: 4
      backend: cloud
      assignees:
        - tester-*
plugins:
  entries:
    hermes-kanban-capacity:
      settings:
        bridge_providers:
          - mux-bridge
"""


def _load_admission(name: str):
    spec = importlib.util.spec_from_file_location(name, ADMISSION_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def pool_home(tmp_path, monkeypatch):
    home = tmp_path / "hermes-home"
    home.mkdir()
    (home / "config.yaml").write_text(POOLS_CONFIG, encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    for var in ("HERMES_KANBAN_DB", "HERMES_KANBAN_BOARD", "HERMES_KANBAN_TASK",
                "HERMES_KANBAN_RUN_ID", "HERMES_TENANT",
                "HERMES_DELEGATED_CHILD_CONTEXT"):
        monkeypatch.delenv(var, raising=False)
    from hermes_cli import kanban_db_connect as kbc

    kbc.init_db()
    yield home


@pytest.fixture
def adm(pool_home):
    return _load_admission("hermes_kanban_capacity_admission")


def _seed(assignee: str, board: str | None = None) -> str:
    from hermes_cli import kanban_db as kb

    path = kb.kanban_db_path(board=board) if board else kb.kanban_db_path()
    if board:
        from hermes_cli import kanban_db_connect as kbc

        kbc.init_db(path)
    conn = sqlite3.connect(str(path))
    try:
        return kb.create_task(
            conn, title=f"pool-{assignee}", assignee=assignee,
            created_by="pool-semantics-tests",
        )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Config parsing
# ---------------------------------------------------------------------------

def test_parse_pools_valid():
    adm = _load_admission("khc_parse_ok")
    pools = adm.parse_pools({
        "worker_resources": {
            "p": {"capacity": 0, "backend": "any", "assignees": ["a*"]},
            "q": {"capacity": 3},  # defaults: backend any, no assignees
        }
    })
    assert {p.name for p in pools} == {"p", "q"}
    assert adm.parse_pools({}) == ()


@pytest.mark.parametrize("bad", [
    {"worker_resources": {"p": {"capacity": True, "assignees": []}}},
    {"worker_resources": {"p": {"capacity": "five", "assignees": []}}},
    {"worker_resources": {"p": {"capacity": -1, "assignees": []}}},
    {"worker_resources": {"p": {"capacity": 1, "backend": "gpu", "assignees": []}}},
    {"worker_resources": {"p": {"capacity": 1, "assignees": "kanban-*"}}},
    {"worker_resources": []},
])
def test_parse_pools_rejects(bad):
    adm = _load_admission(f"khc_parse_bad_{abs(hash(str(bad)))}")
    with pytest.raises(adm.PoolConfigError):
        adm.parse_pools(bad)


# ---------------------------------------------------------------------------
# Backend classification + membership
# ---------------------------------------------------------------------------

def _profile_config(home: Path, name: str, body: str) -> None:
    d = home / "profiles" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "config.yaml").write_text(body, encoding="utf-8")


def test_backend_classification(adm, pool_home):
    _profile_config(pool_home, "localbox",
                    "model:\n  provider: custom\n  base_url: http://127.0.0.1:8080/v1\n")
    _profile_config(pool_home, "lanbox",
                    "model:\n  provider: custom\n  base_url: http://192.0.2.1:11434\n")
    _profile_config(pool_home, "cloudy",
                    "model:\n  provider: openrouter-codex\n  default: m\n")
    _profile_config(pool_home, "declaredbridge",
                    "model:\n  provider: mux-bridge\n"
                    "  base_url: http://127.0.0.1:45781/mcp\n")
    _profile_config(pool_home, "undeclaredbridge",
                    "model:\n  provider: mystery-mux\n"
                    "  base_url: http://127.0.0.1:45782/mcp\n")
    _profile_config(pool_home, "hinted", "model:\n  provider: ornith-9b\n")
    assert adm.resolve_profile_backend("localbox") == "local"
    assert adm.resolve_profile_backend("lanbox") == "local"
    assert adm.resolve_profile_backend("hinted") == "local"
    assert adm.resolve_profile_backend("cloudy") == "cloud"
    # A host-declared bridge on loopback is transport-local, inference-cloud.
    assert adm.resolve_profile_backend("declaredbridge") == "cloud"
    # An undeclared loopback provider is NOT a bridge: fail closed to local.
    assert adm.resolve_profile_backend("undeclaredbridge") == "local"
    assert adm.resolve_profile_backend("nosuchprofile") == "unknown"


def test_backend_classification_host_edge_cases(adm, pool_home):
    # Hostless / unparseable endpoints are unknown, never cloud.
    _profile_config(pool_home, "hostless",
                    "model:\n  provider: custom\n  base_url: 'http://'\n")
    _profile_config(pool_home, "badipv6",
                    "model:\n  provider: custom\n  base_url: 'http://[::ffff:999.0.0.1]:8080/v1'\n")
    # IPv4-mapped IPv6 loopback and alternate inet_aton notations are local.
    _profile_config(pool_home, "mappedloop",
                    "model:\n  provider: custom\n  base_url: 'http://[::ffff:127.0.0.1]:8080/v1'\n")
    _profile_config(pool_home, "mappedprivate",
                    "model:\n  provider: custom\n  base_url: 'http://[::ffff:10.0.0.5]:8080/v1'\n")
    _profile_config(pool_home, "hexloop",
                    "model:\n  provider: custom\n  base_url: 'http://0x7f.0.0.1:8080/v1'\n")
    _profile_config(pool_home, "intloop",
                    "model:\n  provider: custom\n  base_url: 'http://2130706433:8080/v1'\n")
    assert adm.resolve_profile_backend("hostless") == "unknown"
    assert adm.resolve_profile_backend("badipv6") == "unknown"
    assert adm.resolve_profile_backend("mappedloop") == "local"
    assert adm.resolve_profile_backend("mappedprivate") == "local"
    assert adm.resolve_profile_backend("hexloop") == "local"
    assert adm.resolve_profile_backend("intloop") == "local"


def test_membership_rules():
    adm = _load_admission("khc_membership")
    local = adm.Pool("l", 2, "local", ("tester-*",))
    cloud = adm.Pool("c", 2, "cloud", ("tester-*",))
    anyp = adm.Pool("a", 2, "any", ("kanban-*",))
    assert adm.matches_pool(local, "tester-1", lambda _p: "unknown") is True   # fail closed
    assert adm.matches_pool(cloud, "tester-1", lambda _p: "unknown") is False
    assert adm.matches_pool(cloud, "tester-1", lambda _p: "cloud") is True
    assert adm.matches_pool(local, "tester-1", lambda _p: "cloud") is False
    assert adm.matches_pool(anyp, "kanban-main", lambda _p: "cloud") is True
    assert adm.matches_pool(local, "kanban-main", lambda _p: "local") is False


# ---------------------------------------------------------------------------
# Cross-board usage
# ---------------------------------------------------------------------------

def _force_running(db_path, assignee: str) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE tasks SET status='running', worker_pid=? WHERE assignee=?",
            (str(os.getpid()), assignee),
        )
        conn.commit()
    finally:
        conn.close()


def test_running_counts_span_all_boards(adm):
    from hermes_cli import kanban_db as kb

    _seed("tester-a")
    _seed("tester-b", board="second")
    _force_running(kb.kanban_db_path(), "tester-a")
    _force_running(kb.kanban_db_path(board="second"), "tester-b")
    counts = adm.running_assignee_counts(adm.board_db_paths())
    assert counts.get("tester-a") == 1 and counts.get("tester-b") == 1


def test_pool_used_splits_shared_globs_by_backend(adm):
    """Local and cloud pools deliberately share the assignee glob; usage is
    split by backend classification, never by splitting the count."""
    counts = {"tester-a": 2, "tester-c": 1, "(unassigned)": 5}
    backend = {"tester-a": "local", "tester-c": "cloud"}.get
    local = adm.Pool("l", 4, "local", ("tester-*",))
    cloud = adm.Pool("c", 4, "cloud", ("tester-*",))
    assert adm.pool_used(local, counts, backend_of=backend) == 2
    assert adm.pool_used(cloud, counts, backend_of=backend) == 1
