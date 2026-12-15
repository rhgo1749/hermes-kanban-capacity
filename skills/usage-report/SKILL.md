---
name: usage-report
description: Read-only Kanban worker token usage with explicit coverage and missingness. Never changes anything on a lookup request.
---

# Kanban usage report (read-only)

## Scope and read-only boundary

A usage lookup request changes nothing: no Kanban writes (promote/complete/
unblock/create), no direct SQLite reads of Kanban or `profiles/*/state.db`
databases, no profile/config edits, and no dashboard HTTP API (`/api/plugins/*`
is cookie-authenticated and is not a headless lookup path — never attempt to
authenticate or bypass it). All data access goes through the
`kanban_usage_summary` tool. If the tool call fails, report the failure as
returned; do not widen into repair, installation, or database inspection
unless the user separately asks for diagnosis.

The `/kanban-usage` gateway command (zero model turns) is the user-facing
watermarked view: its default window starts at the stored watermark
(`<HERMES_HOME>/plugin-data/kanban-usage/usage-baseline.json`), `--full`
reads all history, and only an explicit user-requested `/kanban-usage --reset`
moves the watermark. The tool takes explicit `since`/`until` bounds instead
and never moves the watermark. The dashboard **Usage tab** renders the same
watermarked report for humans via the plugin's own read-only `GET /usage`
endpoint; it is not a lookup path for this skill — keep using
`kanban_usage_summary`, and never call the dashboard API as a fallback.

## Purge preview tool (preview-only)

The companion `kanban_usage_purge` tool plans a scoped deletion of kanban
`task_runs` usage history: it returns the counts a deletion would remove for an
explicit board/profile/time scope and **never deletes anything**. A tool
argument is not user approval — passing `confirm: true` is rejected with
guidance, and no agent-callable surface moves the aggregation watermark.
Deletion happens only when the user runs `/kanban-usage --purge <scope> --yes`
or uses the dashboard Usage tab purge controls. When a deletion is requested,
relay those user-driven paths; never widen a preview into a committed delete
through tool arguments, shell, SQLite, or the dashboard API.

## Report semantics

Use `kanban_usage_summary` for overall or board-scoped worker token usage. Always pass `read_only: true`; the schema and handler reject a missing/false value. Pass only the supported optional `board`, `since`, and `until` arguments in addition; time bounds are inclusive epoch-second or `YYYY-MM-DD` strings. Do not use shell, Docker, SQLite, filesystem, or other tools as a fallback. If the report tool is unavailable or returns an unavailable report, say so.

Report the returned measured input/output token totals and coverage exactly. A value of `null` or status `unavailable` is not zero. A zero is confirmed only when the report marks it `measured`. For complete zero/zero token columns, a non-NULL `billing_provider` is a measured attributed zero (`zero_usage_attributed`); NULL provider provenance is unavailable as `zero_usage_unattributed`. Model rows for host-declared bridge providers (the plugin's `bridge_providers` setting) arrive through the core accounting path as adapter-local token estimates rather than provider-measured splits and render with an `(estimate)` marker; report them as estimates and never present them as provider-measured counts. When no measured input/output split exists, those totals remain `null`, not zero. Preserve coverage notes and caveats when present. Do not infer token usage or provider identity from provider/model-name text, estimate tokens, or backfill missing data. The report does not calculate monetary charges; token totals are not subscription costs.

Keep context occupancy separate from request-token totals. The persisted session source does not contain response-level context-occupancy telemetry, so report it as unavailable and do not derive it from model names, token totals, context limits, or provider quota endpoints.

The v3 report also carries read/write rollups: `read_tokens` (input + cache_read + cache_write — the full context consumed per model call) and `write_tokens` (output) on profile and model rows, `cache_read_tokens` on model rows, and `known_only_read_tokens`/`known_only_cache_read_tokens` on report scopes; `cache_write_tokens` is folded into `read_tokens` and is not exposed separately. Cache-hit share is `cache_read_tokens / read_tokens` and is claimable ONLY from a provider-reported positive `cache_read_tokens`. When `cache_read_tokens` is `0`, `null`, or absent — and for every model row whose provider is host-declared in the plugin's `bridge_providers` setting, whose cache counter is adapter residue rather than a measured split — report the cache hit as **unknown**; never compute or present `0%` or any other percentage from those rows. A positive share that rounds below one percent renders as `<1%`, never as `0%`.

Preserve the report's missingness reasons as distinct categories. In particular, do not conflate `worker_session_id_missing`, `duplicate_worker_session`, `invalid_profile`, `session_db_unavailable`, `session_schema_unavailable`, `session_not_found`, `usage_metadata_missing`, `incomplete_token_fields`, `zero_usage_unattributed`, and source/report unavailability. `zero_usage_attributed` is measured provenance, not missingness. A missing worker session ID is lifecycle attribution missingness, not proof of provider usage.

The report is aggregate-only. Never request, expose, infer, or repeat session IDs, prompts, task text, credentials, or database rows. If a requested time range cannot be validated from run timestamps, explain that the report is unavailable rather than silently widening it.
