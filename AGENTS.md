# hermes-kanban-capacity

Standalone Hermes Kanban worker-capacity control surface. Target unmodified official Hermes Agent first; do not require other plugins, credentials, private Core forks, or the maintainer's host-specific overlays. Hermes Core owns task state, worker admission, dispatch, and canonical configuration writes. This plugin exposes capacity settings and observations; it is not a second scheduler. Advanced resource-pool integration is optional and must not be required for ordinary Kanban use.

## Engineering principles

- Prefer the smallest correct implementation. Do not build abstractions, configuration options, compatibility layers, or fallback paths for hypothetical requirements.
- Keep one authoritative implementation per responsibility. Reuse existing mechanisms before introducing new ones.
- When replacing an implementation, remove the superseded code, tests, and documentation unless an active compatibility or evidence requirement justifies retention.
- Test observable behavior and meaningful failure boundaries. Avoid redundant fixtures, implementation-coupled assertions, exhaustive prose mutations, and speculative regression tests.
- Keep documentation focused on current contracts, installation, operation, and reproducible evidence. Development history belongs in the issue tracker, pull requests, and commit history.
- Keep personal operational requirements outside the public plugin unless they serve a demonstrated general-purpose need.
- Add retries, exception handling, and fallback behavior only for identified failure modes. Never compromise credential, permission, process-ownership, or side-effect safety boundaries for simplicity.
- Keep changes focused. Explain significant complexity increases and consider simpler alternatives before implementation.
- Retire obsolete rules and their enforcers when the underlying contract changes, preserving meaningful regression coverage. Do not accumulate permanent gates for retired implementations.

These principles guide engineering review. They do not require new automated enforcement or override the explicit safety and CI contracts below.

## Rules and their enforcers

A rule without an enforcer is a judgment call for review, not a gate.

When an observed defect or recurring agent mistake exposes a meaningful invariant, fix the underlying cause and pair the rule with the smallest effective mechanical enforcer: an existing authority boundary, a deterministic behavioral regression, or a narrowly scoped CI check. Record the rule and the exact implementing source/test/check together in the same change. Prefer making invalid behavior impossible over adding another prose prohibition. Do not introduce scanners, linters, abstractions, or permanent gates merely because a rule can be written down. Remove obsolete enforcers when their contract is retired, retaining meaningful behavioral coverage.

Only list existing executable enforcers with actual paths and scope. An intended check, a proposed file, an unrun test, or a successful API response is not enforcement or validation evidence.

| Rule | Enforced by |
| --- | --- |
| Capacity config writes only target whitelisted keys, go through the canonical Core config writer, and touch the config file zero times when rejected | `dashboard/plugin_api.py` (`_validate_patch`, `_canonical_write`) + `tests/test_capacity_dashboard_plugin.py` |
| Saved, effective, and `restart_required` stay distinct; boot-loaded effective values are never fabricated from saved YAML — they are published only when the dispatcher lock holder's boot-loaded kanban section is proven identical to the saved one (observed via /proc/locks, /proc/<pid>/stat, /proc/uptime, gateway identity files/markers, and Core's last-known-good config copies under backups/config; never /proc/<pid>/environ; config mtime is meaningless because Core rewrites the file at boot; fail-closed) | `tests/test_capacity_dashboard_plugin.py` (per-key semantics + boot-copy content comparison) + `tests/test_capacity_dashboard_ui.js` (rendered status chips) |
| The plugin load never rebinds Hermes core at runtime (catalog rule: no core override); pool enforcement is delegated to an optional host-side adapter | `tests/test_registration_stock_hermes.py` + `tests/registration_probe.py` (Core claim functions unpatched after a stock-loader load); external admission gate: `hermes plugins validate` `no core override` check |
| Pool enforcement is observed ONLY from host-side adapter boot markers; unverified enforcement never implies pool limits are live and pool `effective` is never fabricated from saved YAML | `tests/test_capacity_dashboard_plugin.py` (marker aggregation, process-liveness probe, effective-null unless verified) + contract in `docs/ENFORCEMENT_MARKER.md` |
| Usage reads are bounded and read-only; unknown is never reported as zero; sources are byte-identical after reads | `tests/test_local_usage_20261011.py` (caps, fail-closed refusals, mutation hashes) |
| `/kanban-usage` and the usage tool share the one engine implementation; the watermark's only storage channel is `plugin-data/` | `tests/test_overview_engine_boundary.py`, `tests/test_usage_tool.py` |
| The plugin loads through the official stock-Hermes loader exactly once with no other plugins or credentials | `tests/test_registration_stock_hermes.py` + `tests/registration_probe.py` |
| Dashboard cap copy states what the pinned Core dispatcher actually enforces (`max_spawn` per-board concurrency, host-wide global; never tick/batch scope, never a profile-scoped global hint) | `tests/test_core_semantics_copy.py` (bound to the CI-pinned Core docstring) |
| Profile table header, data cells and grid tracks all derive from one column spec | `PROFILE_COLUMNS` in `dashboard/dist/index.js` + `tests/test_capacity_dashboard_ui.js` (header == cells == tracks; CSS must consume `--hkc-profile-tracks`) |
| Dashboard render behavior (locale parity, validation, busy/restart states, responsive stacking, theme inheritance) | `tests/test_capacity_dashboard_ui.js` (jsdom + real React against `dist/`) |
| `plugin.yaml`, `dashboard/manifest.json` and `pyproject.toml` ship the same version; every path cited in this table exists; a `.github/workflows/` path cited in this table must run `python -m pytest`; while the suite executes on a hosted runner (`CI=true`) this table must not claim hosted CI never runs | `tests/test_repo_invariants.py` runs `tools/check_repo_invariants.py` inside the auto-discovered `python -m pytest` suite — the gate must live in the one command that actually executes. Hosted CI state is external truth; CI-state claims in this table carry a verification date and run evidence, and the gate re-checks them from inside a hosted run |
| Runtime plugin code names no third-party adapter; loopback cloud-bridge classification and the `(estimate)` usage marker follow the host's `plugins.entries.hermes-kanban-capacity.settings.bridge_providers` declaration (issue #38) | `tools/check_repo_invariants.py` (literal scan) + `tests/test_overview_format.py` (marker contract) + `tests/test_pool_admission.py` (classification contract) |
| Usage renderer numeric guards match the engine's (`type(x) is int`, never `isinstance`, so a bool never prices a token bucket); a positive cache share that rounds below 1% renders `<1%`, never `0%`; zero/absent or bridge-row `cache_read_tokens` never renders a percentage | `tests/test_overview_format.py` (bool-guard, `<1%`, zero→unknown, bridge→unknown pins) |
| Dashboard Usage tab keeps the same honesty invariants as the slash renderer (bridge/zero/absent cache → `unknown`, `<1%`, unobserved-not-zero) and the usage endpoint envelope never fabricates a report (`report`/`error` exclusive, watermark read-only) | `tests/test_capacity_dashboard_ui.js` (usage-tab pins) + `tests/test_capacity_dashboard_plugin.py` (usage endpoint envelope/watermark/bridge pins) |

## Product boundaries

- Prefer documented Hermes configuration and public integration surfaces. Verify the actual supported upstream version, APIs, settings, and runtime behavior rather than inventing a capability or treating a private import as a stable public contract. Keep any unavoidable internal dependency narrow, explicit, and tested.
- Use the existing Core admission and configuration authority. Never implement a parallel scheduler, force task transitions, edit Kanban databases directly to change state, or bypass operator authorization. Never rebind, wrap, or replace Core functions, methods, or module attributes at runtime (`setattr` patches of `hermes_cli.*`); extend only through public plugin surfaces (Hermes Plugin Catalog rule: no core override).
- Distinguish saved limits, observed effective limits, and observed running-task counts. Unknown is not zero. A limit change does not imply immediate application, preemption, or permission to restart a gateway.
- Keep ordinary Core-only use independent of pool enforcement. The plugin ships no Core-side enforcement; pool budgets are enforced only by an optional host-side adapter, and a disabled, degraded, or unverified adapter must never break the baseline or imply enforcement of a configured but inactive pool.
- Limit writes to verified capacity settings within the selected runtime/profile scope; validate input, fail closed on invalid or unauthorized writes, and verify saved state independently. Do not collect unrelated credentials, send telemetry, or require live model calls for deterministic tests.
- Preserve the existing deployed plugin identity and compatibility until an explicit migration decision establishes otherwise. A repository rename does not authorize a runtime plugin-ID or API-route change. Executed migrations (maintainer decisions, 2026-11-29): `/overview` → `/kanban-usage`; the two plugins merged into the single root plugin `hermes-kanban-capacity` (retiring plugin ID `kanban-usage`; the `plugin-data/kanban-usage/` watermark path literal is deliberately unchanged — data identity, not a name).

## Validation and delivery

- Test observable behavior and failure boundaries without live credentials or production side effects. Choose tests from the actual impact of a change; when a test suite is established, prefer automatic discovery over hand-maintained test-file lists.
- Hosted CI is live (`.github/workflows/ci.yml`). Require actual execution of scope-required checks. Uncertain scope widens validation; missing, skipped, cancelled, failed, or unexecuted required checks do not count as PASS. CI-state claims in either direction must carry a verification date and run evidence; re-verify before citing.
- Validate supported stock-Hermes behavior separately from host-side pool-adapter behavior. Bind compatibility and release evidence to the exact source/version tested; do not claim universal compatibility from one environment.
- Before implementation, check current upstream capabilities and existing issues/merged PRs. Reuse existing solutions rather than reimplementing them.
- Keep changes reviewable and focused. Use issues and PRs for decision provenance; update the owning documentation when a durable contract changes. Merge, release publication, installation, and live runtime changes require explicit maintainer authorization.
- Report PASS, FAIL, and NOT RUN accurately; distinguish repository delivery from deployment and effective runtime state.