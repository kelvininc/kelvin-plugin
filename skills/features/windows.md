# Windows (tumbling, hopping, rolling)

## Intent
An aggregate over time or over the last N points of an input, per asset: a window batches the messages per asset and hands each batch to the code. Tumbling for "every N minutes compute X over the last N minutes", hopping when windows must overlap, rolling for "the last N points". A threshold on the latest value is a plain stream handler ([app-io.md](app-io.md)), which also keeps the last N readings when no window is needed (its `average_flow` variant).

## app.yaml
```yaml
data_streams:
  inputs:
    - name: pressure
      data_type: number
  outputs:
    - name: pressure_mean
      data_type: number
    - name: pressure_max
      data_type: number

# api_permissions:                 # only when the window is created with pre_fill=True
#   - kelvin.permission.storage.read

defaults:
  configuration:
    window_seconds: 60
```

## ui_schemas
none (add `ui_schemas.configuration` with `window_seconds` for the operator to edit it: [configuration.md](configuration.md)).

## Code and tests
- Python: [python/windows.md](python/windows.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`window_seconds` is app configuration; the window is built once at start, so an operator edit applies on the next deploy or restart, not to the running window. A per-asset aggregate limit is a parameter read where the result is compared ([parameters.md](parameters.md)).

## Rules
- **Platform limit:** a window that pre-fills from history needs `api_permissions: [kelvin.permission.storage.read]` (without it the platform refuses the read and the window starts empty), and every input a window reads is under `data_streams.inputs`; `kelvin app validate` does not read the code, so it checks neither.

## See also
- [publish-guard.md](publish-guard.md) one output per decision after the aggregate, state lost on restart · [timers-schedules-tasks.md](timers-schedules-tasks.md) the task lifecycle · [app-io.md](app-io.md) the `average_flow` variant without pandas · [api-permissions.md](api-permissions.md) history through the API client
- [app-yaml.md](app-yaml.md) the project files and the image
