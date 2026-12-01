# Enforcement marker contract (`kanban-pool-admission`)

Status: **contract defined by this repository** (Issue #19). The adapter
that WRITES these files is an optional host-side admission
adapter installed by the operator OUTSIDE this plugin. Since issue #36 the
catalog-submitted plugin ships no runtime Core patching and writes no
markers (Hermes Plugin Catalog rule: no core override); the dashboard half
only READS them and reports `unverified` whenever no live adapter marker is
observed.

## Why markers exist

`kanban.worker_resources.<pool>.capacity` is not read by stock Hermes Core at
all — enforcement requires a gateway-side admission adapter installed into the
gateway process. The dashboard runs in a separate process and has **no seam**
to observe the gateway dispatcher. Rather than infer enforcement from config
(a fabrication), the dashboard reports what it can observe: adapter instance
markers.

Absence of markers means enforcement is **unverified** — never "off by
design", never "enforced".

## File layout

One JSON file per gateway boot, written by the adapter under **its own**
`HERMES_HOME` (profile gateways write under their profile home):

```
<HERMES_HOME>/plugin-data/kanban-pool-admission/instances/<name>.json
<HERMES_HOME>/profiles/<profile>/plugin-data/kanban-pool-admission/instances/<name>.json
```

The dashboard scans the main home plus every `profiles/*` home.

## Marker fields (written once at boot; rewritten only on state transition)

| field | meaning |
|---|---|
| `gateway_pid` | pid of the gateway process running the adapter |
| `proc_start_ticks` | field 22 (`starttime`) of `/proc/<pid>/stat` at write time — pins the process identity against PID reuse |
| `state` | `"ok"` \| `"degraded"` (fail-open fired; budget NOT currently enforced) \| `"disabled"` (adapter inactive, e.g. unresolvable pool config) |
| `adapter_version` | adapter's own version string |
| `core_version` | Hermes version the adapter pinned against |
| `installed_at` | ISO-8601 boot timestamp (informational only) |
| `profile` | profile name or `null` for the main home |

No heartbeats: liveness is a **process probe** — the dashboard reads
`/proc/<gateway_pid>/stat` and requires the starttime to match
`proc_start_ticks`. A months-old boot is live while its gateway runs.

## Dashboard aggregation

Over LIVE markers only, precedence `disabled > degraded > verified`:

| state | meaning |
|---|---|
| `verified` | ≥1 live marker with `state: ok` |
| `degraded` | ≥1 live marker with `state: degraded` |
| `disabled` | ≥1 live marker with `state: disabled` |
| `unverified` | no live marker (absent, dead pid, or starttime mismatch) |

A live marker whose `state` is not one of the three known values is treated
as `degraded` — an adapter cannot upgrade itself to healthy by inventing a
state. Malformed marker files are reported in `enforcement.errors` and never
make the endpoint fail.

## Non-goals

- No polling, no heartbeats, no gateway-side API surface.
- The dashboard never writes markers.
- Marker presence does not make pool `effective` reportable: pool entries
  keep `effective: null` — the marker proves an adapter is alive, not what
  value it applied to any specific claim.