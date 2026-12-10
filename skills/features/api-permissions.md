# API permissions and historical data

## Intent
History or platform records through the Kelvin API client (a baseline over the last 7 days, the last stored value, pending recommendations): the client authenticates with credentials the platform injects, and every call needs its permission under `api_permissions`, or the platform refuses it. Live values come from the stream handlers, never from polling the API.

## app.yaml
```yaml
data_streams:
  outputs:                              # the stream read from history is NOT declared as an input
    - name: production_drop_alert
      data_type: boolean
    - name: production_drop_message
      data_type: string

parameters:
  - name: min_baseline_fraction         # flag below this fraction of the baseline (0.8 = a drop of more than 20%)
    data_type: number

api_permissions:                        # exactly the permissions the code needs; strings used verbatim
  - kelvin.permission.storage.read      # app.api.timeseries reads; also required by window pre_fill=True (windows.md)

ui_schemas:
  configuration: ui_schemas/configuration.json
  parameters: ui_schemas/parameters.json

defaults:
  configuration:
    source_stream: production_rate      # the datastream read from history
  parameters:
    min_baseline_fraction: 0.8
```

| API | read | write (only when the request asks) |
| --- | --- | --- |
| `timeseries` | `kelvin.permission.storage.read` | `kelvin.permission.storage.create` |
| `recommendation` | `kelvin.permission.recommendation.read` | `...recommendation.create` / `.update` / `.delete` |
| `data_tag` | `kelvin.permission.datatag.read` | `...datatag.create` / `.update` / `.delete` |
| `control_change` | `kelvin.permission.control_change.read` | `...control_change.create` / `.update` / `.delete` |
| `custom_actions` | `kelvin.permission.custom-actions.read` | `...custom-actions.create` / `.update` / `.delete` |
| `asset` | `kelvin.permission.asset.read` | `...asset.create` / `.update` / `.delete` |

Any other call: never guess a permission string; the language file says where the client documents it.

## ui_schemas
```json ui_schemas/configuration.json
{
  "type": "object",
  "properties": {
    "source_stream": {"type": "string", "title": "Datastream compared with its baseline", "default": "production_rate"}
  },
  "required": ["source_stream"]
}
```
```json ui_schemas/parameters.json
{
  "type": "object",
  "properties": {
    "min_baseline_fraction": {"type": "number", "title": "Minimum fraction of the baseline", "description": "Flag the asset when the last hour is below this fraction of the same hour over the last 7 days (0.8 = a drop of more than 20%)", "default": 0.8, "minimum": 0}
  },
  "required": ["min_baseline_fraction"]
}
```

## Code and tests
- Python: [python/api-permissions.md](python/api-permissions.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`source_stream` (`defaults.configuration`, the form above) is set at deploy and, with `flags.enable_runtime_update.configuration: true`, changed at runtime: the next run uses it and the new stream bootstraps its own baseline ([configuration.md](configuration.md)). `min_baseline_fraction` is per asset (`defaults.parameters` where the operator sets nothing); an edit applies at the next run. `api_permissions` are part of the app version: a call that needs a new permission means a new version. The cadence (an hourly schedule) is fixed when the app starts, never a configuration key.

## Rules
- **Platform limit:** a call whose permission is not under `api_permissions` fails on the platform with 403, and a window's pre-fill needs `kelvin.permission.storage.read`. `kelvin app validate` does not read the code, so it cannot check the calls against `api_permissions`: the table above (for any other call, the client's documentation) is the source, and a `--spec` with `api_permissions` is checked against `app.yaml`.
- Historical data: bootstrap once at startup, then maintain the aggregate from live stream data; or fetch per evaluation only the increment since the previous one. Never pull raw points over long windows (use `agg` + `time_bucket`), never poll the API on a seconds cadence: a schedule, or a timer at minutes-scale or slower ([timers-schedules-tasks.md](timers-schedules-tasks.md)). `time_bucket` takes `us`/`ms`/`s`/`m`/`h` only ("1d" is a 400) and buckets align to the clock, not to `start_time`: keep the ranges hour-aligned.
- A stream read only through the API is not declared under `data_streams.inputs`: declaring it would subscribe the app to live data it does not use. State lives in memory: a restart bootstraps the baseline again; means are cached per hour and fetched once, so data backfilled after the hour was judged is not re-read.

## See also
- [windows.md](windows.md) (window `pre_fill`) · [configuration.md](configuration.md) · [parameters.md](parameters.md) · [timers-schedules-tasks.md](timers-schedules-tasks.md)
