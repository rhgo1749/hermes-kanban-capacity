# Local usage read contract (read-only)

This bounded **read-only local diagnostic** backs the `/kanban-usage` command,
the `kanban_usage_summary` tool / `usage-report` skill, and the dashboard
**Usage tab** (`GET /api/plugins/hermes-kanban-capacity/usage`). The engine is
`local_usage.py` at the plugin (repository) root, reached in-process by all
three consumers.
No listener, unauthenticated endpoint, socket, database ACL, or Hermes Core
patch is introduced. The Kanban dashboard capacity surfaces (board/queue
state, limits) are a separate product; the usage endpoint returns only the
report envelope described here and writes nothing.

## Contract

The engine uses SQLite `mode=ro` and `PRAGMA query_only=ON`; scans
non-archived Kanban boards (root `kanban.db` plus `kanban/boards/*/kanban.db`);
and joins each task run's `metadata.worker_session_id` to the matching profile
`state.db` (`sessions`, `session_model_usage`). It emits the
`kanban-usage-read-v3` report. It reports per-board, per-profile and
provider/model known-only input/output totals plus read/write rollups —
`read_tokens` = input + cache_read + cache_write (the full context consumed
per model call, the only cross-provider comparable magnitude) and
`write_tokens` = output — with `measured`, `estimated`, or `unavailable`
status, plus coverage and distinct missingness reasons. Exposure is exact:
`by_model` rows add `cache_read_tokens` (the only bucket needed for a
cache-hit share); `by_profile` rows carry `read_tokens`/`write_tokens` only;
report scopes carry `known_only_read_tokens` and
`known_only_cache_read_tokens`. `cache_write_tokens` is summed into
`read_tokens` but is not exposed as its own field. A zero or absent
`cache_read_tokens` is not a measured 0% cache hit: consumers must render it
as unknown.

Token provenance from `state.db` columns is column-only: a complete
input/output pair with at least one positive count is measured; a complete
zero/zero pair with non-NULL `billing_provider` is a measured attributed zero
(`zero_usage_attributed`); a complete zero/zero pair with NULL
`billing_provider` is unavailable (`zero_usage_unattributed`).
Coverage and status describe run observation, not split availability.
Provider or model-name text never
supplies token provenance. Nothing is estimated. Unavailable values are
`null`, not numeric zero.

The report emits no raw runs, task text, credentials, or session identifiers.
Missing `worker_session_id`, missing session rows/databases, duplicate session
linkage, absent usage metadata, incomplete token fields, and unattributed
zero-token observations remain separately visible. Duplicate session IDs are
counted at most once across all boards. Reads fail closed for over 100 boards,
over 1500 runs per board, missing timestamps requested by a time-bounded
query, schema failures, or output exceeding 56 KiB. Totals are measured token
counts, **not billing charges**.

`context_occupancy` is a separate report field and is currently
`unavailable`; it is never added to request-token totals.

## Watermark

The default aggregation window starts at the stored watermark
(`<HERMES_HOME>/plugin-data/kanban-usage/usage-baseline.json`; plugin-data is
its only storage channel). `/kanban-usage --full` ignores the watermark; only an
explicit `/kanban-usage --reset` moves it. Per-call explicit time bounds are a
tool-only capability (`since`/`until`); the tool never moves the watermark.
The watermark is a filter, not a deletion — Kanban history is untouched.

## Dashboard usage endpoint

`GET /usage` returns the envelope
`{watermark: {since, set_at}, bridge_providers: [...], report: <kanban-usage-read-v3> | null, error: <string | null>}`.
Exactly one of `report`/`error` is populated: a failed engine read is visible,
never a zeroed report. `watermark` is read from the same file the slash command
reads and writes (a missing or corrupt file means a full-history read); the
endpoint never writes it. `bridge_providers` is the same host declaration the
slash renderer receives via `ctx.get_config`, normalized (lowercased, sorted,
malformed entries dropped) so the tab renders bridge rows as estimates. The
tab itself must keep the renderer invariants: bridge or zero/absent
`cache_read_tokens` renders `unknown` (never `0%`), positive shares rounding
below one render `<1%`, and non-integer counts render *unobserved*, never zero.

## Tool surface

`kanban_usage_summary` requires the JSON-schema constant
`read_only: true` and accepts only an optional board slug and inclusive
`since`/`until` time bounds; it accepts no path, SQL, shell command, task id,
or session id. `ctx.register_command`, `ctx.register_tool`, and
`ctx.register_skill` are the supported Hermes registration interfaces.

## Core-only boundary

All usage data reaches this engine exclusively through Hermes Core state:
Kanban `task_runs` metadata joined to profile `state.db` token columns. The
engine reads no other plugin's files, caches, or schemas, and no plugin-to-
plugin contract exists here. A bridge adapter (for example an ACP client
plugin) that reports usage through the core accounting path appears as an
ordinary `state.db` row like any other provider; because bridge-reported
figures are adapter-local estimates rather than provider-measured splits,
the report renderer marks model rows whose provider the host declared in
`plugins.entries.hermes-kanban-capacity.settings.bridge_providers` with an
`(estimate)` marker. Provider identity in `state.db` intersected with that
host declaration is the only signal used for the marker; the engine ships
no third-party provider names and never opens adapter-owned storage.
