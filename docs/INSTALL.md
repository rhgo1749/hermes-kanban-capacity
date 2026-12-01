# Install, upgrade, removal

## Supported baseline

Unmodified official Hermes Agent. CI pins and tests against tag `v0.23.5`
(commit `a428f5344f777ccafe389c79d5b09384abef1437`). No credentials and no
resource-pool overlays are prerequisites.

## Fresh install

This repository is a single plugin (the repository root is the plugin
directory). Install it with Hermes' native plugin installer (clone +
security scan + provenance record):

```bash
hermes plugins install rhgo1749/hermes-kanban-capacity
```

Answer `y` at the `Enable now?` prompt, or enable later with
`hermes plugins enable hermes-kanban-capacity`.

One plugin provides all surfaces:

- the `/kanban-usage` command (zero model turns), the
  `kanban_usage_summary` tool, and the `usage-report` skill;
- the dashboard tab `/hermes-kanban-capacity` and
  its API `/api/plugins/hermes-kanban-capacity/limits`.

Plugin code loads at gateway process start: if a freshly enabled command,
tool, or dashboard tab does not appear in the running gateway, restart the
gateway. Installation itself never writes `config.yaml` beyond the
`plugins.enabled` entry the enable step manages, and never restarts anything.

## Upgrade

```bash
hermes plugins update hermes-kanban-capacity
```

A plugin install carries no local `.git`, so `update` re-clones the
recorded source and atomically replaces the tree. Restart the gateway
afterwards to load the new code. Exactly one `kanban-usage` command registration
and one usage-tool registration must exist afterwards — if another plugin
ships these surfaces, retire that copy first (never two watermark writers).

Pin or roll back to one commit with a forced reinstall:

```bash
hermes plugins install rhgo1749/hermes-kanban-capacity \
  --ref <40-character-commit-sha> --force
```

## Removal

```bash
hermes plugins remove hermes-kanban-capacity
```

This retires the surfaces and forgets the `plugins.enabled` entries.

## Runtime state

The `/kanban-usage` watermark lives at
`<HERMES_HOME>/plugin-data/kanban-usage/usage-baseline.json`. It is created
on first `/kanban-usage --reset`, survives reinstalls and plugin removal, and is
never part of the deployed tree. Delete that file only to perform an explicit
full-history reset.

## Upgrading from a manually copied deployment

If the plugin trees were previously copied into `<HERMES_HOME>/plugins/` by
hand (not via `hermes plugins install`), either adopt them into provenance
tracking (`hermes plugins adopt <name>`) or delete the copied trees and
install natively as above. The watermark under `plugin-data/` is untouched
by either path.

## Pool enforcement (optional host-side adapter)

Stock Hermes Core does not read `kanban.worker_resources`, and this plugin
ships **no runtime Core patching** (Hermes Plugin Catalog rule: no core
override — issue #36). Enforcing pool budgets at the claim boundary
therefore requires an optional gateway-side admission adapter installed by
the operator outside this plugin. The dashboard reports pool enforcement
ONLY from adapter boot markers under
`plugin-data/kanban-pool-admission/instances/` (see
docs/ENFORCEMENT_MARKER.md); with no live adapter it reports `unverified`
and keeps pool `effective` values null — it never pretends enforcement. The
pool usage display, global/per-profile caps, and the whitelist-guarded
writer work regardless.