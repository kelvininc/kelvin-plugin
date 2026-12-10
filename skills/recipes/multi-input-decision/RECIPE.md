# multi-input-decision

**Shape:** 2+ streams → per-asset latest-value cache (`@app.stream`) → one decision per asset per
tick (`@app.timer`) through the publish guard: complete, fresh, edge, cooldown → a boolean flag on
both edges, re-raised once per cooldown while it persists.

**Use when the user says:** "when X and Y together...", "while the pump runs and the flow is low",
any rule that reads more than one measurement. This is the default shape for multi-input logic:
values arrive one message at a time, and a per-message handler would publish once per input.

**Rename map** (search & replace, in this order):

| Placeholder | Meaning |
| --- | --- |
| `pump_running`, `flow_rate` | the input datastreams (`INPUTS` tuple) |
| `dry_run_alert` | the output flag (`OUTPUT`) |
| `min_flow_rate` | the per-asset threshold parameter |
| `max_input_age_seconds`, `action_cooldown_seconds` | the guard parameters: keep the names, change the defaults |
| `_condition` | the decision; `cache_input` / `evaluate` are the handler names (tests assert on them) |
| `pump-01` | the test asset name |

**Knobs:** `EVALUATE_EVERY` is the cadence (fixed at startup, never per asset); set
`action_cooldown_seconds` to the output's expiration when the output is a recommendation; for a
recommendation instead of a flag, lift `Recommendation(...)` from `recommendation-control-change`
and drop the falling-edge publish. The feature page is [publish-guard.md](../../features/publish-guard.md).
