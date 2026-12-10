# Configuration: app-level settings

## Intent
App-wide settings an operator edits, the same for every asset: endpoints, intervals, prefixes, feature switches. A per-asset value is a parameter ([parameters.md](parameters.md)). There is no declaration section: a key exists because `defaults.configuration` gives it a value.

## app.yaml
```yaml
flags:
  enable_runtime_update:
    configuration: true        # default false: edits apply only on the next deploy

ui_schemas:
  configuration: ui_schemas/configuration.json

defaults:
  configuration:               # no top-level `configuration:` section exists
    alert_prefix: ALERT
    max_temperature: 80.0      # one limit for every asset; per-asset limits are parameters
```

## ui_schemas
```json ui_schemas/configuration.json
{
  "type": "object",
  "properties": {
    "alert_prefix": {"type": "string", "title": "Alert prefix", "default": "ALERT"},
    "max_temperature": {"type": "number", "title": "Max temperature", "default": 80.0}
  },
  "required": ["alert_prefix", "max_temperature"]
}
```

## Code and tests
- Python: [python/configuration.md](python/configuration.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/configuration.md](java/configuration.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/configuration.md](csharp/configuration.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
This page is the topic: the operator sets the values at deploy (`defaults.configuration`, edited through `ui_schemas/configuration.json`) and, with the flag, at runtime, when the running app receives the whole new dictionary: an edit in the UI, or a patch of `runtime.configuration` alone, reaches it without a restart, while `kelvin workload update` redeploys the app ([../lifecycle/SKILL.md](../lifecycle/SKILL.md#updating-a-workload)). For a local run, `config.yaml` in the app root replaces the whole configuration (see Rules):
```yaml config.yaml
alert_prefix: TEST             # the whole configuration for the local run, not a per-key override
max_temperature: 50.0
```

## Rules
- **Platform limit:** a top-level `configuration:` section fails `kelvin app validate` (check `sdk_models` and the bundled JSON schema): values live under `defaults.configuration`. `ui_schemas.configuration` must point to an existing file (check `ui_schemas`). A key described in the JSON file without a value in `defaults.configuration` is a warning; validate does not read the code, so a key the code reads that `defaults.configuration` lacks is not reported (the code's default applies).
- **Platform limit:** `flags.enable_runtime_update.configuration` defaults to `false`; without `true` the running app never receives an edit.
- **Local runs:** `kelvin app test simulator`, `csv` and `generator` read `config.yaml` from their working directory each time the app connects and, when its root is a mapping, send it in place of `defaults.configuration`: keys it omits are absent, not filled from the defaults. An empty or comment-only file is ignored. `.dockerignore` keeps it out of the image. Local values only; real credentials stay in `<% secrets.name %>`.

## See also
- [parameters.md](parameters.md) per-asset values · [asset-properties.md](asset-properties.md) platform facts · [timers-schedules-tasks.md](timers-schedules-tasks.md) a cadence the operator tunes · [importer-io.md](importer-io.md) importers re-read the configuration in their loop
- [testing.md](testing.md) the harness
