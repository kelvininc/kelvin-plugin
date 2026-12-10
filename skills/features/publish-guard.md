# Publish guard (multi-input decisions)

## Intent
A decision over 2+ inputs of one asset: one output per decision, fresh, on change, with a cooldown. Each data stream value arrives as its own message, milliseconds apart even when the source wrote them together, so logic evaluated inside a per-message handler emits one output per input. Instead the stream handler only fills a per-asset latest-value cache; a timer evaluates through the guard and publishes once. The guard skips the asset as soon as a check fails: (1) complete, every input has a value; (2) fresh, none older than `max_input_age_seconds`; (3) edge, publish when the condition becomes true; (4) cooldown, while it stays true re-publish at most once per `action_cooldown_seconds`.

## app.yaml
```yaml
data_streams:
  inputs:
    - name: pump_running
      data_type: boolean
    - name: flow_rate
      data_type: number
  outputs:
    - name: dry_run_alert
      data_type: boolean
parameters:
  - name: min_flow_rate
    data_type: number
  - name: max_input_age_seconds    # staleness: how old an input may be and still count
    data_type: number
  - name: action_cooldown_seconds  # re-publish period while the condition persists
    data_type: number
ui_schemas:
  parameters: ui_schemas/parameters.json
defaults:
  parameters:
    min_flow_rate: 5.0
    max_input_age_seconds: 21600   # 6 h: tracks how often the inputs really update, never the timer
    action_cooldown_seconds: 3600  # = the output's expiration when it has one
```

## ui_schemas
```json ui_schemas/parameters.json
{"type": "object", "required": ["min_flow_rate", "max_input_age_seconds", "action_cooldown_seconds"], "properties": {
  "min_flow_rate": {"type": "number", "title": "Min flow rate", "default": 5.0},
  "max_input_age_seconds": {"type": "number", "title": "Max input age (s)", "minimum": 1, "default": 21600},
  "action_cooldown_seconds": {"type": "number", "title": "Alert cooldown (s)", "minimum": 0, "default": 3600}
}}
```

## Code and tests
- Python: [python/publish-guard.md](python/publish-guard.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/publish-guard.md](java/publish-guard.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/publish-guard.md](csharp/publish-guard.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
The limit, `max_input_age_seconds` and `action_cooldown_seconds` are per-asset parameters read at every evaluation, so an operator edit applies at the next tick with no restart ([parameters.md](parameters.md)). Defaults: the max age tracks how often the inputs really update (hours for a daily reading), never the timer interval; the cooldown equals the output's expiration when it has one (a recommendation), else how often an operator wants to be reminded.

## Rules
- **Flags clear on the falling edge.** When the output is a boolean stream, publish `false` once when the condition ends (the language file's code only raises). A recommendation has no clear: it expires, so set `action_cooldown_seconds` to its expiration instead.
- **Asset lifecycle.** The cache is keyed by asset; drop an asset when a runtime manifest removes it ([asset-properties.md](asset-properties.md)).
- **State is per process.** In-memory state is lost on restart and redeploy: the guard starts empty, waits for every input again (check 1) and the first true evaluation is a rising edge, so a persisting condition is raised once more after a restart. History needed at start comes from the timeseries API (a window's pre-fill, [windows.md](windows.md), or a direct read, [api-permissions.md](api-permissions.md)); state that must survive restarts lives outside the app.

## See also
- [timers-schedules-tasks.md](timers-schedules-tasks.md) the evaluation cadence · [app-io.md](app-io.md) handler order · [windows.md](windows.md) aggregates feeding the guard · [parameters.md](parameters.md) the three parameters · [recommendations.md](recommendations.md) the output as a recommendation
