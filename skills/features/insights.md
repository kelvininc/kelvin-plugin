# Insights (data tags)

## Intent
Mark an episode on an asset: an insight annotates the asset over an interval (`tag_name`, `start_date`/`end_date`, an optional `description`, the data streams behind it), one per episode, with no "stopped" message to pair with it (a boolean output stream is the on/off shape). Also to react to insights operators or other apps create.

## app.yaml
```yaml
data_streams:
  inputs:
    - name: temperature
      data_type: number

parameters:
  - name: max_temperature
    data_type: number
  - name: temperature_hysteresis   # the episode ends at or below max_temperature minus this (0 turns it off)
    data_type: number

data_tags:
  inputs:
    - maintenance   # insight names the app consumes; names the user gives are platform identifiers, used verbatim
  outputs:
    - overheat      # insight names the app publishes; names the agent invents are snake_case

ui_schemas:
  parameters: ui_schemas/parameters.json

defaults:
  parameters:
    max_temperature: 80.0
    temperature_hysteresis: 2.0
```

## ui_schemas
```json ui_schemas/parameters.json
{
  "type": "object",
  "properties": {
    "max_temperature": {"type": "number", "title": "Max Temperature", "description": "An episode starts above this value", "default": 80.0},
    "temperature_hysteresis": {"type": "number", "title": "Hysteresis", "description": "The episode ends at or below Max Temperature minus this (0 = off)", "default": 2.0, "minimum": 0}
  },
  "required": ["max_temperature"]
}
```
No entry for the insights themselves: insight names are not operator-editable.

## Code and tests
- Python: [python/insights.md](python/insights.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/insights.md](java/insights.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/insights.md](csharp/insights.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`max_temperature` and `temperature_hysteresis` are per-asset parameters, set per asset in the UI or taken from `defaults.parameters`; a runtime edit (`flags.enable_runtime_update.parameters`, default `true`) applies to the next sample and an open episode keeps its start. Insight names are fixed in `app.yaml`; the deploy binds each one to every asset in `runtime.yaml` (Rules), and nothing about them changes at runtime.

## Rules
- **Platform limit:** every insight name the app publishes goes under `data_tags.outputs` and every one it consumes under `data_tags.inputs` (manifest `data_tags[].way`); `kelvin app validate` does not read the code, so spell them exactly as given. An insight's `contexts` name data streams the app declares (datastream KRNs only). An insight without an end date is a point in time (its `end_date` is its `start_date`; a received insight always has one), and its `description` holds at most 256 characters.
- **Platform limit:** a deploy needs every name under `data_tags` bound on each asset in `runtime.yaml`, with the way of its list: `data_tags: {<name>: {way: output}}` for `data_tags.outputs`, `{way: input}` for `data_tags.inputs` (write the `way`: an entry without one is `input`). A name left out fails with `data tag missing: "<name>"`, and so do an undeclared name and another way. `kelvin app validate -r runtime.yaml` does not check this binding: check it by hand ([../lifecycle/SKILL.md](../lifecycle/SKILL.md#rules-that-cost-a-deploy-when-missed)).
- A received insight carries the platform's `acceptance`: `accepted`, `snoozed` while the tag is snoozed for the asset, or none. Skip snoozed insights when the app acts on them.
- Build the interval from message time or the app's clock (virtual in tests), never the system clock. Compare intervals on overlap (each starts before the other ends), never on one end only: an insight can describe a window still to come.

## See also
- [app-io.md](app-io.md) · [parameters.md](parameters.md) · [api-permissions.md](api-permissions.md) · [SKILL.md](SKILL.md#krn)
- [testing.md](testing.md) the harness
