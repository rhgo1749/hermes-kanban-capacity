# hermes-kanban-capacity

**Worker capacity control, resource-pool capacity observability, and read-only token usage observability for [Hermes Agent](https://hermes-agent.nousresearch.com) Kanban.**

`hermes-kanban-capacity` is a single, self-contained plugin for unmodified Hermes Agent (≥ v0.23.5). It gives operators a live capacity pane in the Hermes Webapp/Desktop — and a legacy dashboard tab on older cores — to monitor and tune Kanban worker concurrency, resource-pool capacity views with an honest enforcement status, and a zero-LLM-turn `/kanban-usage` command plus agent tool for accurate token usage reporting. It extends Hermes strictly through public plugin surfaces — no runtime patching of Core.

No external dependencies, no credentials, no telemetry, and no build step — the Desktop half ships as plain ESM; the legacy dashboard UI ships pre-built.

![Kanban Capacity pane in the Hermes Webapp](docs/images/webapp-capacity.png)

## Why use it

Running multiple Kanban workers across local and cloud models raises three operational questions:

1. **How busy is the fleet right now, and what is waiting?** See live running counts, claimable queue backlog (`ready` + `review`), and per-profile / per-pool utilization in one pane.
2. **Are my concurrency caps actually in effect?** Keep **saved** config values, **effective** runtime values, and **Gateway restart** requirements strictly separate — never guess whether an edit took effect or mistake an unset cap for unlimited.
3. **How many tokens did Kanban workers actually use?** Check confirmed token totals by profile, model, and board with zero LLM turns, without fabricating numbers when usage is unobserved.

## Features

### 1. Capacity pane (`Kanban Capacity` in the Webapp/Desktop)

Mounted at `/hermes-kanban-capacity` (API: `/api/plugins/hermes-kanban-capacity/limits`, `/api/plugins/hermes-kanban-capacity/usage`), the pane provides a usage-first view of your Kanban worker fleet across three views — **Capacity** (monitoring), **Usage** (token reporting), and **Settings** (editing):

- **Global & per-profile utilization** — Live running-worker gauges across all boards on the host, plus a **Waiting** backlog count (`ready` + `review` cards competing for the spawn budget; non-dispatchable `todo`/`triage` cards are excluded).
- **Token usage view** — A second view renders the same `kanban-usage-read-v3` report as `/kanban-usage` (headline processed/read/write, per-profile, per-model with cache-hit share, per-board, unobserved reasons) from the shared read-only engine via `GET /usage`. Each report table is ruled in both directions — row separators keep a long model name connected to its numbers, and column separators keep adjacent right-aligned columns from merging. The view reads the same watermark as the slash command, loads the engine only when opened, and carries the same honesty invariants: bridge-provider and zero/absent cache buckets render `unknown`, never `0%`; missing counts render *unobserved*, never zero. The view is read-only — watermark resets stay in `/kanban-usage --reset`.
- **Honest saved-vs.-effective status, regime-aware** — The pane detects which regime the RUNNING core has (a version gate that fails closed): since Hermes Agent v0.23.6 (core commit `e1040f3c07`, tracked as NousResearch/hermes-agent#162108) the dispatcher re-reads the three concurrency caps on every tick, so a saved cap is enforced from the next tick on without a gateway restart and the row reports *Effective = Saved* with no restart claim. On v0.23.5 (the compatibility floor) those keys are boot-loaded once: no public Core seam exposes the boot state, the pane never fabricates an effective value from saved YAML, and the row shows *Saved* plus a *Restart required* marker — unless the dispatcher lock holder's boot-loaded `kanban` section is provably identical to the saved one (matched against Core's last-known-good config copies, since the file's own mtime is meaningless (Core rewrites it at boot)), in which case it reports *Effective = Saved* with no restart claim (fail-closed on any doubt). The three dispatcher-timing keys require a restart in every version. The *Effective unavailable* chip appears only where it carries information — on pool rows whose enforcement is unverified — instead of repeating the uncertainty on every restart-gated row. When `kanban.max_in_progress` is unset, the UI displays Core's memory-derived default (`default_when_unset`) so *Unset* never reads as *unlimited*. Restart requirements are consolidated into a single callout at the top of the view that names every restart-gated saved value, so the warning is never repeated card by card.
- **Pool capacity & enforcement badge** — Displays per-pool running usage split by backend (`local` vs. `cloud`) alongside an observed **enforcement badge** (`verified` / `degraded` / `disabled` / `unverified`) read from live gateway boot markers.
- **Whitelist-guarded settings editor** — A dedicated **Settings** view keeps editing separate from monitoring: every input shows its current saved value as a placeholder, and you edit supported concurrency caps, dispatcher timing settings, and existing pool capacities without the monitoring view turning into a form. Every write is strictly validated, applied atomically via Hermes Core's canonical config writer, leaves unrelated config sections untouched, and never preempts running workers.
- **Localized & responsive** — Built-in English, Korean, Chinese, and Japanese (`en` / `ko` / `zh` / `ja`) UI with a mobile-friendly single-column layout.
- **One backend, two frontends** — Since Hermes Agent v1.0.0 the redesigned gateway Webapp (`hermes webapp`) and Hermes Desktop are the primary surfaces: `desktop/plugin.js` — a Desktop Plugin SDK contribution — registers the same three views (Capacity / Usage / Settings) as a native workspace page at `/hermes-kanban-capacity` with a `Kanban Capacity` sidebar item, reaches the shared `/api/plugins/hermes-kanban-capacity/*` router (`dashboard/plugin_api.py`) through `ctx.rest`, and ships the same four locales with the same regime-aware semantics. The half is opt-in: after install or update, enable it once in Capabilities → Plugins. On older cores (>= 0.23.5, standalone `hermes dashboard` / pre-redesign frontends) the standard dashboard-plugin tab (`dashboard/manifest.json` + pre-built `dist/`) provides the same views; the desktop-halves mechanism does not exist below v1.0.0, so `desktop/plugin.js` is inert there — one folder, one install, one version.

**Usage view** — the token report with row- and column-ruled tables, the same `kanban-usage-read-v3` view `/kanban-usage` prints:

![Usage view](docs/images/webapp-usage.png)

**Settings view** — the whitelist-guarded capacity editor; every input shows its current saved value as a placeholder:

![Settings view](docs/images/webapp-settings.png)

**Mobile layout** — single-column at 390px wide:

![Kanban Capacity mobile layout](docs/images/webapp-mobile.png)

### 2. Worker-Pool Capacity Semantics (`admission.py`)

Stock Hermes Core does not read `kanban.worker_resources`, and this plugin ships **no runtime Core patching** (Hermes Plugin Catalog rule: no core override — issue #36). `admission.py` provides the shared, pure membership and usage semantics the pane renders with:

- **Separate budgets for local hardware and cloud APIs** — Assign profiles to pools using assignee glob patterns and a backend selector (`local`, `cloud`, or `any`). `[local]` pools describe host RAM/GPU budgets; `[cloud]` pools describe API quota and cost budgets.
- **Dynamic backend classification** — Classifies each profile from its active `model.base_url` and `model.provider` (re-evaluated when config changes). Providers the host declares as local-transport cloud bridges (`plugins.entries.hermes-kanban-capacity.settings.bridge_providers`) are classified as `cloud` even when their endpoint is loopback; every other loopback/private endpoint and every unreadable profile config fails closed into `local` pools so scarce hardware is not overrun.
- **Cross-board usage counts** — Counts running tasks across every board DB on the host with the same membership rules an admission adapter applies, so the displayed split matches what enforcement would see.
- **Enforcement is delegated, observation is honest** — Actually deferring claims at the pool boundary requires an optional host-side admission adapter installed outside this plugin. The pane reports enforcement (`verified` / `degraded` / `disabled` / `unverified`) only from live adapter boot markers verified via `/proc/<pid>/stat` (`starttime` matching defeats PID reuse); pool `effective` values are published only when a live verified adapter is observed (see [docs/ENFORCEMENT_MARKER.md](docs/ENFORCEMENT_MARKER.md)). With no adapter, enforcement reads `unverified` — never "off by design", never "enforced".

### 3. Zero-LLM-Turn `/kanban-usage` Command

A direct gateway slash command that renders Kanban worker token usage straight from the handler with **zero model turns**:

```text
/kanban-usage                 # runs since the last reset (watermark)
/kanban-usage --full          # full history across all boards
/kanban-usage my-board --json # machine-readable JSON for one board
/kanban-usage --reset         # move the watermark to now (explicit user action)
/kanban-usage --since 2026-12-01 --until 2026-12-08  # bounded window
/kanban-usage --purge                          # dry-run: counts of rows to delete
/kanban-usage --purge --board my-board --yes   # commit deletion for one board
/kanban-usage --purge --profile scout --since 2026-12-01 --yes
```

- **Watermark filtering, never deletion (reads)** — The watermark lives at `<HERMES_HOME>/plugin-data/kanban-usage/usage-baseline.json`, survives plugin upgrades and removals, and filters views without modifying Kanban history. `--since`/`--until` bound a query window without moving the watermark.
- **Purge is the only write path** — `/kanban-usage --purge` deletes kanban `task_runs` run history for an explicit scope (board / profile / time range); dry-run by default and prints the counts that would be deleted, `--yes` commits. It removes **run rows only** — profile `sessions` are never touched (a Core delete guard protects sessions that carry gateway runtime ledger rows), and the report still empties because it joins runs to sessions. A **full** purge (no scope) also moves the watermark to now so usage re-aggregates from the commit point; a **partial** purge preserves the watermark so surviving boards/profiles stay visible. The dashboard Usage tab exposes the same committed scoped purge for a human operator; the `kanban_usage_purge` **tool** is preview-only — it returns the counts a deletion would remove and never deletes (a tool argument is not user approval: `confirm: true` is rejected with guidance, and the watermark is never moved from the tool). The read engine itself remains strictly read-only.
- **Explicit coverage semantics** — Processed tokens are grouped by profile, `provider/model`, and board as `read` (full context consumed per model call, cache included) and `write` (generated output) — the only magnitude comparable across providers that split cache differently. Model rows add a cache-hit share, rendered `unknown` whenever the provider reports no cache split or the row is a bridge estimate. Runs without attributable tokens are labeled *unobserved* with explicit missingness reasons (such as `worker_session_id_missing`, `session_not_found`, or `duplicate_worker_session`) — unknown usage is never reported as zero.

Example output from a seeded two-board home:

```text
**📊 Kanban token usage**
all boards · full history
queried 11-29 11:00

**Processed tokens 12,466,000**
read 12,190,000 · write 276,000
runs 7 · observed 6 · unobserved 1

**⚠️ Partial aggregation: unobserved usage is not zero.**
Unobserved reason: worker session id missing 1

**👤 By profile · ranked by read tokens**
→ **kanban-main**
   read 8,830,000 · write 190,000 · runs 3
→ **scout**
   read 3,360,000 · write 86,000 · runs 1
```

### 4. Agent Tools — `kanban_usage_summary`, `kanban_usage_purge` & the `usage-report` Skill

`kanban_usage_summary` exposes the same in-process, bounded read-only usage engine (`local_usage.py`, schema `kanban-usage-read-v3`) to agent sessions:

- Requires `read_only: true` and supports optional `board`, `since`, and `until` (`YYYY-MM-DD`, `datetime-local`, or epoch seconds) filters without ever moving the `/kanban-usage` watermark.
- Enforces strict read caps (boards, runs per board, payload size) and fails visibly rather than returning silent partial totals.
- Reads usage exclusively from Hermes Core state (Kanban `task_runs` joined to profile `state.db`) with no plugin-to-plugin file coupling; model rows for host-declared bridge providers (the `bridge_providers` plugin setting) are adapter-local estimates and render with an `(estimate)` marker.

`kanban_usage_purge` is a **preview-only** planner for that write path: given an optional `board` / `profile` / `since` / `until` scope it returns the kanban `task_runs` counts a deletion would remove — and deletes nothing. A tool argument is not user approval: `confirm: true` is rejected with guidance pointing at the user-driven paths (`/kanban-usage --purge <scope> --yes`, or the dashboard Usage tab purge controls), which are the only surfaces that commit, and only a committed **full** purge there moves the watermark. Profile `sessions` are never touched by any surface.

## Install

Requires **Hermes Agent ≥ v0.23.5** (CI is tested against tag `v1.0.0`).

```bash
hermes plugins install rhgo1749/hermes-kanban-capacity
```

Answer `y` when prompted to enable (or run `hermes plugins enable hermes-kanban-capacity`), then **restart the gateway** so the plugin surfaces load. On Hermes v1.0.0+ Webapp/Desktop the pane is opt-in after install: enable it once in **Capabilities → Plugins** — the `Kanban Capacity` sidebar item appears once enabled.

Upgrade with `hermes plugins update hermes-kanban-capacity` and remove with `hermes plugins remove hermes-kanban-capacity`. See [docs/INSTALL.md](docs/INSTALL.md) for pinning, rollback, and migration notes.

## Configurable settings

All writes from the pane are restricted to this explicit whitelist:

| Setting key | What it controls | Min | When changes apply |
| --- | --- | --- | --- |
| `kanban.max_in_progress` | Host-wide concurrent worker cap — running workers on every board on the host count against it (when unset, Core applies its memory-derived default) | `1` | Next dispatcher tick on Hermes ≥ v0.23.6; Gateway restart on v0.23.5 |
| `kanban.max_in_progress_per_profile` | Max concurrent workers for a single profile | `1` | Next dispatcher tick on Hermes ≥ v0.23.6; Gateway restart on v0.23.5 |
| `kanban.max_spawn` | Live per-board concurrency cap — workers one board may run at the same time; already-running workers count against it. Not a per-tick batch size | `1` | Next dispatcher tick on Hermes ≥ v0.23.6; Gateway restart on v0.23.5 |
| `kanban.dispatch_interval_seconds` | Seconds between dispatcher wakeups (Core default: `60`) | `1` | Gateway restart |
| `kanban.failure_limit` | Consecutive non-success attempts before a task circuit breaker trips (Core default: `2`) | `1` | Gateway restart |
| `kanban.dispatch_stale_timeout_seconds` | Seconds without heartbeat before a running task is reclaimed; `0` disables stale detection (Core default: `14400`) | `0` | Gateway restart |
| `kanban.worker_resources.<pool>.capacity` | Concurrent worker budget for an existing configured pool | `1` | Only while a live verified host-side adapter is observed; otherwise unknown |

### Two settings surfaces

The keys above are top-level Core config (`kanban.*` in `config.yaml`). They are edited only through the pane's Settings view, via the whitelist-guarded writes listed here. Since Hermes Agent v0.23.6 Core re-reads the three concurrency caps on every dispatcher tick, so those edits apply without a restart; the dispatcher-timing keys are still read at gateway startup — which is why they are labelled `restart_required`. The pane's `live_caps` flag reports which regime the running core has, and every status chip and save message follows it.

The desktop app's plugin settings page is a different surface. It renders this plugin's `config_schema` — currently only `bridge_providers` — and saves into the plugin-owned namespace `plugins.entries.hermes-kanban-capacity.settings`, which the plugin reads at runtime through `ctx.get_config`. Core deliberately keeps plugin settings plugin-relative (global paths and cross-plugin writes are rejected — hermes-agent #64227), so the capacity keys cannot be declared there: a `config_schema` entry for them would be stored in a namespace nothing reads. Edit capacity in the pane's Settings view; edit Bridge providers in the plugin settings page.

### Example pool configuration (`config.yaml`)

Pool names, backends, and assignee globs are defined in `config.yaml`; the pane edits `capacity` for existing pools:

```yaml
kanban:
  max_in_progress: 16
  max_in_progress_per_profile: 4
  worker_resources:
    local-llm:
      capacity: 2
      backend: local
      assignees:
        - "worker-*"
    cloud-llm:
      capacity: 8
      backend: cloud
      assignees:
        - "worker-*"
```

## Data access & disclosure

For transparency before installing:

- **Read access**: Opens Kanban SQLite databases (`kanban.db`, `kanban/boards/*/kanban.db`) and profile session databases (`profiles/*/state.db`) in read-only mode (`mode=ro`), reads Hermes/profile `config.yaml` files (plus `backups/config/config.yaml.good.*`, `gateway.pid`, `gateway_state.json`, and `plugin-data/kanban-pool-admission/instances/*.json` markers), and on Linux reads `/proc/<pid>/stat`, `/proc/locks`, and `/proc/uptime` to verify live enforcement markers and match the dispatcher lock holder's boot config (never `/proc/<pid>/environ`).
- **Write access**:
  - `config.yaml` — only whitelisted `kanban.*` keys on explicit pane saves, through Hermes Core's canonical config writer.
  - `<HERMES_HOME>/plugin-data/kanban-usage/usage-baseline.json` — only on explicit `/kanban-usage --reset`, or on a committed **full** `--purge` (command `--yes` or dashboard) that resets the watermark to now. The preview-only `kanban_usage_purge` tool never writes it.
  - Kanban `task_runs` rows — only on an explicit, committed `/kanban-usage --purge --yes` or dashboard purge for the chosen scope; the `kanban_usage_purge` tool previews counts and deletes nothing (a truthy `confirm` is rejected). Profile `sessions` are never written.
- **What it never does**: No runtime patching, wrapping, or rebinding of Hermes Core functions (enforcement of `kanban.worker_resources` is delegated to an optional host-side adapter — see [docs/ENFORCEMENT_MARKER.md](docs/ENFORCEMENT_MARKER.md)); no outbound network calls, no telemetry or analytics, no stored credentials, no shell command execution, no background daemon processes, and no preemption or direct mutation of Kanban task state.

## Documentation & layout

| Path | Description |
| --- | --- |
| `plugin.yaml`, `__init__.py` | Plugin manifest and registration (`/kanban-usage`, `kanban_usage_summary`, `kanban_usage_purge`, `usage-report`) |
| `admission.py` | Pure `kanban.worker_resources` membership + usage semantics (read-only; consumed by the pane — no Core patching) |
| `commands.py`, `local_usage.py`, `purge.py` | Zero-LLM `/kanban-usage` handler, bounded read-only usage engine, and the scoped `task_runs` purge write path |
| `desktop/` | Desktop Plugin SDK half (`plugin.js`) — the native Webapp/Desktop pane on Hermes >= 1.0 (opt-in via Capabilities → Plugins); reaches the shared backend router via `ctx.rest`, inert on older cores |
| `dashboard/` | Shared backend router (`plugin_api.py`) + legacy dashboard tab for older cores (`manifest.json`, pre-built `dist/`) |
| `skills/usage-report/` | Agent skill contract for read-only usage reporting |
| `docs/` | [Install & lifecycle](docs/INSTALL.md), [usage read contract](docs/LOCAL_USAGE_READ.md), [enforcement marker contract](docs/ENFORCEMENT_MARKER.md), screenshots |
| `tests/` | Auto-discovered `pytest` suite (including pool-membership semantics, the stock-loader no-core-override probe, and the desktop-half contract) and `jsdom` React UI regression suite (dashboard render + desktop-half ESM syntax) |

Runtime identity contracts and engineering invariants are documented in [AGENTS.md](AGENTS.md).

## Validation

CI runs the `pytest` suite against a pinned stock Hermes checkout (`v1.0.0`), the `jsdom` dashboard render suite, and a stock-loader registration probe — with no live credentials and no production side effects. The saved-vs.-effective tests are regime-aware: they assert the semantics the pinned baseline actually enforces (live per-tick re-read on the `v1.0.0` pin; the boot-loaded floor semantics of `v0.23.5` are covered by the same baseline-parameterized tests when run against an older checkout), while the fail-closed version gate itself is pinned from both sides by version-parameterized tests independent of the checkout:

```bash
PYTHONPATH=/path/to/hermes-agent pytest -q
DASH_REQUIRE_ROOT=<core>/web/package.json node tests/test_capacity_dashboard_ui.js
```
