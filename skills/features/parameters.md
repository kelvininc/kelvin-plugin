# Parameters: per-asset tunable values

## Intent
A limit, cooldown or switch the operator tunes per asset in the UI: declare a parameter for every number the logic compares against instead of a constant. A value that is the same for every asset is configuration ([configuration.md](configuration.md)); a fact the platform knows about the asset is a property ([asset-properties.md](asset-properties.md)).

## app.yaml
```yaml
parameters:
  - name: max_temperature
    data_type: number          # number | string | boolean (no object, no lists)
  - name: baseline_temperature
    data_type: number          # written by the app itself (AppParameters); 0.0 = not learned yet

ui_schemas:
  parameters: ui_schemas/parameters.json

defaults:
  parameters:
    max_temperature: 80.0      # applied to every asset the operator does not override
    baseline_temperature: 0.0
```

## ui_schemas
One property per declared parameter, same names:
```json ui_schemas/parameters.json
{
  "type": "object",
  "properties": {
    "max_temperature": {"type": "number", "title": "Max Temperature", "description": "Alert above this value", "default": 80.0},
    "baseline_temperature": {"type": "number", "title": "Baseline Temperature", "description": "Learned from the first sample; 0 relearns it", "default": 0.0}
  },
  "required": ["max_temperature"]
}
```

## Code and tests
- Python: [python/parameters.md](python/parameters.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/parameters.md](java/parameters.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/parameters.md](csharp/parameters.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
The operator sets a value per asset at deploy (`defaults.parameters` covers the rest) and edits it at runtime in the UI; each edit reaches the running app as a new runtime manifest (`flags.enable_runtime_update.parameters`, default `true`; `false` stops runtime edits, the deploy values hold until a new deployment). Code that reads the value on every message applies an edit to the next message, with no restart.

## Rules
- **Platform limit:** `data_type` is `number`, `string` or `boolean`; every `defaults.parameters.<name>` and every property in `parameters.json` is a declared parameter: both fail `kelvin app validate` (checks `sdk_models`, `parameters`, `ui_schemas`). Every name the code reads is declared too: validate does not read the code, and an undeclared name never arrives (the code's default applies).
- **Platform limit:** every declared parameter has a default of its `data_type` (a number, a string, `true` or `false`), under `defaults.parameters` or as its property's `default` in `parameters.json`: without one `kelvin app upload` fails after the image push (`400`, `parameters.[0].default: required`), and `kelvin app validate` errors first (check `parameters`).
- **Platform limit:** with a `parameters.json`, every declared parameter has a property of its name, and each pair agrees: the property's `type` is the `data_type` (`integer` is not `number`), its `title`, when set, is 1 to 64 characters on one line, and its `default`, when `defaults.parameters` has one too, is the same value (`80` and `80.0` are). App create fills what a property leaves out (the title with the name, the type, the default) and then compares: a mismatch fails the upload after the image push, and `kelvin app validate` errors first (check `parameters`). Without `parameters.json` the platform generates the form from the parameters.
- Parameters exist per asset only; an app-level value is configuration.

## See also
- [configuration.md](configuration.md) app-wide values · [asset-properties.md](asset-properties.md) platform facts · [publish-guard.md](publish-guard.md) staleness and cooldown as parameters · [recommendations.md](recommendations.md) a per-asset switch for `auto_accepted`
- [testing.md](testing.md) the harness
