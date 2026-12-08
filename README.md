# Hermes Kanban Capacity

A plugin for **Hermes Agent** that adds:

- A dashboard plugin tab (`/hermes-kanban-capacity`) with three views:
  - **Capacity**: inspect active and queued worker usage alongside configured `kanban.*` concurrency caps (`max_in_progress`, `max_in_progress_per_profile`, `max_spawn`) and restart/effective-state indicators.
  - **Usage**: read-only per-profile and per-model usage breakdown from local Kanban and session databases, with optional watermark reset.
  - **Settings**: edit whitelisted top-level `kanban.*` capacity settings through Hermes's config writer (separate from `plugins.entries.hermes-kanban-capacity.settings`).
- The `/kanban-usage` command and `kanban_usage_summary` tool backed by the same local read-only usage engine.

## Compatibility

- Requires Hermes Agent `>=0.23.5` (`plugin.yaml`).
- Target upstream baseline: Hermes Agent `v1.0.0` (`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`).

## Development & Tests

```bash
python -m pytest -q
node tests/test_capacity_dashboard_ui.js
```
