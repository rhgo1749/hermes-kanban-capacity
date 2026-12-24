"""Worker-pool membership + usage semantics for ``kanban.worker_resources``.

Stock Hermes Core has zero readers for ``kanban.worker_resources``. This
module is the shared, PURE semantics half of the pool feature: it parses the
configured pools, classifies each profile's active model backend, and counts
running tasks across every board DB on this host. The capacity dashboard
loads it by path and renders per-pool usage with exactly the membership
rules a gateway-side admission adapter applies.

Enforcement is NOT part of this plugin. An earlier revision wrapped Core's
``kanban_db.claim_task`` / ``claim_review_task`` at plugin load; the Hermes
Plugin Catalog forbids runtime overrides of Hermes Core (the ``no core
override`` admission check), so that patching was removed (issue #36).
Deferring claims at the pool boundary is the job of an optional host-side
gateway adapter installed OUTSIDE this repository; the dashboard observes
such adapters only through the read-only boot-marker contract in
docs/ENFORCEMENT_MARKER.md and reports ``unverified`` whenever no live
adapter marker is observed.

Read-only everywhere: no Core patching, no Kanban writes, no config writes.
"""
from __future__ import annotations

import fnmatch
import logging
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlparse

logger = logging.getLogger("hermes_plugins.kanban_capacity.admission")

_POOL_BACKENDS = frozenset({"any", "*", "local", "cloud"})

#: Where the host declares its local-transport cloud-bridge providers
#: (written by the Core plugin-settings surface: ``ctx.set_config`` /
#: ``plugins.manage settings``). The plugin itself names no third-party
#: adapter; an undeclared host simply has no bridge exceptions.
_BRIDGE_SETTINGS_PATH = ("plugins", "entries", "hermes-kanban-capacity",
                         "settings", "bridge_providers")

_LOCAL_PROVIDER_HINTS = (
    "local", "llamacpp", "llama-cpp", "llama.cpp", "ornith", "ollama",
    "vllm", "sglang", "lmstudio",
)
_LOCAL_HOST_ALIASES = frozenset({
    "localhost", "0.0.0.0", "::1", "::", "host.docker.internal",
})


class PoolConfigError(ValueError):
    """The configured pools are unusable."""


@dataclass(frozen=True)
class Pool:
    name: str
    capacity: int
    backend: str  # any | local | cloud
    assignees: tuple[str, ...]


# ---------------------------------------------------------------------------
# Pool configuration parsing
# ---------------------------------------------------------------------------

def parse_pools(kanban_cfg: Mapping[str, Any]) -> tuple[Pool, ...]:
    raw = kanban_cfg.get("worker_resources")
    if raw is None or raw == {}:
        return ()
    if not isinstance(raw, Mapping):
        raise PoolConfigError("kanban.worker_resources must be a mapping of pool specs")
    pools: list[Pool] = []
    for name, spec in raw.items():
        if not isinstance(spec, Mapping):
            raise PoolConfigError(f"pool {name!r}: spec must be a mapping")
        capacity = spec.get("capacity")
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 0:
            raise PoolConfigError(f"pool {name!r}: capacity must be an integer >= 0")
        backend = str(spec.get("backend") or "any").strip().lower() or "any"
        if backend not in _POOL_BACKENDS:
            raise PoolConfigError(
                f"pool {name!r}: backend must be 'any', 'local', or 'cloud'"
            )
        assignees = spec.get("assignees") or []
        if (
            not isinstance(assignees, (list, tuple))
            or not all(isinstance(a, str) and a.strip() for a in assignees)
        ):
            raise PoolConfigError(
                f"pool {name!r}: assignees must be a list of non-empty globs"
            )
        pools.append(Pool(str(name), int(capacity), backend,
                          tuple(str(a).strip() for a in assignees)))
    return tuple(pools)


def _config_path() -> Path:
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home()) / "config.yaml"
    except Exception:
        env = os.environ.get("HERMES_HOME", "").strip()
        return Path(env) / "config.yaml" if env else Path.home() / ".hermes" / "config.yaml"


# ---------------------------------------------------------------------------
# Profile backend classification (provider label + endpoint host)
# ---------------------------------------------------------------------------

_backend_cache: dict[str, tuple[Optional[tuple[float, int]], str, frozenset[str]]] = {}


def resolve_profile_backend(profile: str) -> str:
    """``local`` | ``cloud`` | ``unknown`` for the profile's current model route.

    An explicit local/private ``model.base_url`` wins over the provider label;
    a host-declared bridge provider on a loopback endpoint is the exception
    (transport is local, inference is cloud) — the declaration lives in the
    plugin's own ``bridge_providers`` setting, never in this code. With no
    URL, known local provider aliases are local and any other configured
    provider is cloud. Unreadable config is ``unknown`` — which the
    local-pool selector treats fail-closed.
    """
    name = str(profile or "").strip()
    if not name:
        return "unknown"
    path = _profile_config_path(name)
    try:
        stat = path.stat()
        stamp: Optional[tuple[float, int]] = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = None
    bridges = _bridge_providers()
    cached = _backend_cache.get(name)
    if cached is not None and cached[0] == stamp and cached[2] == bridges:
        return cached[1]
    kind = _classify_profile(name, bridges)
    _backend_cache[name] = (stamp, kind, bridges)
    return kind


def _profile_config_path(profile: str) -> Path:
    try:
        from hermes_cli import profiles as profiles_mod

        normalized = profiles_mod.normalize_profile_name(profile)
        if normalized == "default":
            from hermes_constants import get_default_hermes_root

            return Path(get_default_hermes_root()) / "config.yaml"
        return Path(profiles_mod.get_profile_dir(normalized)) / "config.yaml"
    except Exception:
        return _config_path()


def _bridge_providers() -> frozenset[str]:
    """The host's declared local-transport cloud-bridge provider names.

    Read from the active home's ``config.yaml`` at
    ``plugins.entries.hermes-kanban-capacity.settings.bridge_providers`` —
    the Core plugin-settings surface. A missing, unreadable, or malformed
    value yields the empty set: loopback endpoints then classify by host
    (fail closed to ``local``), never as a cloud bridge.
    """
    try:
        from hermes_cli.config import read_user_config_raw

        cfg = read_user_config_raw(_config_path())
    except Exception as exc:  # missing home/cli env must not break pools
        logger.debug("pool semantics: bridge declaration unreadable: %s", exc)
        return frozenset()
    node: Any = cfg
    for segment in _BRIDGE_SETTINGS_PATH:
        if not isinstance(node, Mapping) or segment not in node:
            return frozenset()
        node = node[segment]
    if not isinstance(node, (list, tuple)):
        return frozenset()
    return frozenset(
        str(v).strip().lower() for v in node if isinstance(v, str) and str(v).strip()
    )


def _classify_profile(profile: str, bridge_providers: frozenset[str]) -> str:
    try:
        from hermes_cli.config import read_user_config_raw

        path = _profile_config_path(profile)
        if not path.is_file():
            return "unknown"
        cfg = read_user_config_raw(path)
        if not isinstance(cfg, Mapping):
            return "unknown"
        model_cfg = cfg.get("model") or {}
        if isinstance(model_cfg, str):
            model_cfg = {"default": model_cfg}
        if not isinstance(model_cfg, Mapping):
            return "unknown"
        provider = str(model_cfg.get("provider") or "").strip().lower()
        base_url = str(model_cfg.get("base_url") or "").strip()
        if not provider:
            default = model_cfg.get("default")
            if isinstance(default, Mapping):
                provider = str(default.get("provider") or "").strip().lower()
    except Exception as exc:
        logger.debug("pool semantics: backend probe failed for %s: %s", profile, exc)
        return "unknown"

    if base_url:
        host = _host_from_url(base_url)
        if not host:
            # A present-but-hostless or unparseable endpoint is not proof of a
            # cloud route: fail closed to unknown, never default to cloud.
            return "unknown"
        is_cloud_bridge = provider in bridge_providers and _host_is_loopback(host)
        if is_cloud_bridge:
            return "cloud"
        return "local" if _host_is_local(host) else "cloud"
    if any(token in provider for token in _LOCAL_PROVIDER_HINTS):
        return "local"
    return "cloud" if provider else "unknown"


def _host_from_url(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = urlparse(value if "://" in value else f"http://{value}")
        return (parsed.hostname or "").strip().lower().rstrip(".")
    except ValueError:
        # urlparse raises for malformed IPv6 literals when .hostname is read;
        # an unparseable endpoint is unknown, not a crash and not cloud.
        return ""


def _coerce_ip(host: str):
    """Parse `host` as an IP, unwrapping IPv4-mapped IPv6 and accepting
    alternate inet_aton notations (hex/octal/single-integer IPv4)."""
    import ipaddress
    import socket

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not host or not any(c.isdigit() for c in host):
            return None
        if any(c not in "0123456789abcdefABCDEFxX." for c in host):
            return None
        try:
            return ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError):
            return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _host_is_loopback(host: str) -> bool:
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    ip = _coerce_ip(host)
    return bool(ip is not None and ip.is_loopback)


def _host_is_local(host: str) -> bool:
    if not host:
        return False
    if host in _LOCAL_HOST_ALIASES or host.endswith(".localhost"):
        return True
    if host.endswith(".local"):
        return True
    ip = _coerce_ip(host)
    if ip is None:
        return False
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified)


# ---------------------------------------------------------------------------
# Membership + usage
# ---------------------------------------------------------------------------

def matches_pool(pool: Pool, assignee: str,
                 backend_of: Callable[[str], str] = resolve_profile_backend) -> bool:
    name = str(assignee or "").strip()
    if not name or not any(fnmatch.fnmatchcase(name, g) for g in pool.assignees):
        return False
    if pool.backend in ("any", "*"):
        return True
    kind = backend_of(name)
    if pool.backend == "local":
        # Fail closed: an unreadable profile config may not overrun scarce
        # hardware by defaulting to "cloud".
        return kind in ("local", "unknown")
    return kind == "cloud"


def board_db_paths() -> tuple[Path, ...]:
    """Every enumerable board DB on this host (default + named boards)."""
    from hermes_cli import kanban_db as kb

    candidates: list[Path] = []
    try:
        default = Path(kb.kanban_db_path(board="default")).expanduser()
        if default.is_file() and default.stat().st_size > 0:
            candidates.append(default)
    except Exception:
        pass
    try:
        root = Path(kb.boards_root()).expanduser()
        for path in sorted(root.glob("*/kanban.db")):
            # ``_archived`` containers and zero-byte strays are not boards.
            if path.parent.name.startswith("_") or not path.is_file():
                continue
            try:
                if path.stat().st_size == 0:
                    continue
            except OSError:
                continue
            candidates.append(path)
    except Exception:
        pass
    return tuple(dict.fromkeys(p.resolve() for p in candidates))


def _read_only_connect(path: Path, *, timeout: float = 1.0) -> sqlite3.Connection:
    """Read-only connection via a percent-encoded URI (never creates a DB)."""
    if not path.is_file():
        raise sqlite3.OperationalError("source database unavailable: " + str(path))
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout)
    conn.execute("PRAGMA query_only=ON")
    return conn


def running_assignee_counts(paths: tuple[Path, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in paths:
        try:
            conn = _read_only_connect(path, timeout=1.0)
            try:
                rows = conn.execute(
                    "SELECT COALESCE(NULLIF(assignee, ''), '(unassigned)') "
                    "FROM tasks WHERE status = 'running'"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            # A board we cannot read must not silently read as zero usage:
            # surface it so the caller can fail open instead of undercount.
            raise
        for (assignee,) in rows:
            counts[str(assignee)] = counts.get(str(assignee), 0) + 1
    return counts


def pool_used(pool: Pool, counts: Mapping[str, int],
              backend_of: Callable[[str], str] = resolve_profile_backend) -> int:
    return sum(
        int(n) for assignee, n in counts.items()
        if assignee != "(unassigned)" and matches_pool(pool, assignee, backend_of)
    )


__all__ = [
    "Pool", "PoolConfigError", "parse_pools",
    "resolve_profile_backend", "matches_pool",
    "board_db_paths", "running_assignee_counts", "pool_used",
]
