# App IO: data stream inputs and outputs

## Intent
Consume a data stream of an asset (an input) and publish a value or a flag per asset (an output): alerts, scores, messages, derived values. A setpoint written to equipment is a control change ([control-changes.md](control-changes.md)), not an output.

## app.yaml
```yaml
data_streams:
  inputs:
    - name: temperature
      data_type: number        # number | string | boolean | object
    - name: flow_rate
      data_type: number
  outputs:
    - name: temperature_alert
      data_type: boolean
    - name: alert_message
      data_type: string
    - name: alert_event        # an object: its message type names the payload's schema, the ICD (Rules)
      data_type: object
    - name: flow_rate_avg      # a derived value per input (the average_flow variant)
      data_type: number

flags:
  enable_runtime_update:
    configuration: true        # window_points is read per message: an edit applies without a restart

ui_schemas:
  configuration: ui_schemas/configuration.json

defaults:
  configuration:
    window_points: 5
```
The operator maps each IO name to a platform datastream at deploy time; `data_streams` has no `ui_schemas` entry.

## ui_schemas
```json ui_schemas/configuration.json
{
  "type": "object",
  "properties": {
    "window_points": {"type": "integer", "title": "Window Points", "minimum": 1, "default": 5}
  },
  "required": ["window_points"]
}
```

## Code and tests
- Python: [python/app-io.md](python/app-io.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/app-io.md](java/app-io.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/app-io.md](csharp/app-io.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
The operator maps each IO name to a platform datastream at deploy; the code knows only the names. A per-asset limit is a parameter ([parameters.md](parameters.md)) and `window_points` app configuration ([configuration.md](configuration.md)): an edit reaches the running app without a restart (configuration only with `flags.enable_runtime_update.configuration: true`), and code that reads them per message applies it to the next one.

## Rules
- **Platform limit:** every stream the app publishes to is under `data_streams.outputs` (or `control_changes`) and every stream it consumes under `data_streams.inputs`. `kelvin app validate` does not read the code and nothing checks the names in production: the test harness warns when a test makes the app publish on an undeclared stream, and says nothing about an undeclared input, which never receives data on the platform, so check the names against `app.yaml`. A name is never both input and output, and names are unique per list (check `sdk_models`).
- **Platform limit:** `data_type` is `number`, `string`, `boolean` or `object`; `float`, `int`, `bool`, `str` fail check `sdk_models`.
- **Platform limit:** an `object` message names its payload's schema, the ICD, in its type (`data;icd=<name>`, any non-empty name: `alert_event.v1` here). The app gateway drops an object without one (`invalid data message: ICD not defined` in its log) while the app's publish succeeds, and nothing tells the app; `kelvin app validate` and the test harness accept it, so the test asserts the type.

## See also
- [parameters.md](parameters.md) per-asset limits · [configuration.md](configuration.md) app-wide values · [control-changes.md](control-changes.md) when the output is a setpoint · [data-quality.md](data-quality.md) quality metrics on these streams · [windows.md](windows.md) time-based aggregates · [publish-guard.md](publish-guard.md) 2+ inputs, one output
- [testing.md](testing.md) harness rules
