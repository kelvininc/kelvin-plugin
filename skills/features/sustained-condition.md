# Sustained condition: above a limit for N minutes

## Intent
A value above a limit for N minutes on an asset ("stays above", "sustained", "persists", "ignore short spikes"): a per-asset excursion with a hold before the alert, raised by a timer so it fires even when no new sample arrives. A boolean flag and a message, published only on change. An instant limit with no duration is a plain stream handler ([app-io.md](app-io.md)).

## app.yaml
```yaml
data_streams:
  inputs:
    - name: temperature
      data_type: number
  outputs:
    - name: temperature_alert
      data_type: boolean
    - name: alert_message
      data_type: string

parameters:
  - name: max_temperature
    data_type: number
  - name: temperature_hysteresis      # the band below the limit that keeps the excursion going (0 turns it off)
    data_type: number
  - name: temperature_hold_seconds    # how long the excursion must last (900 = 15 minutes)
    data_type: number

ui_schemas:
  parameters: ui_schemas/parameters.json

defaults:
  parameters:
    max_temperature: 80.0
    temperature_hysteresis: 2.0
    temperature_hold_seconds: 900
```

## ui_schemas
```json ui_schemas/parameters.json
{
  "type": "object",
  "properties": {
    "max_temperature": {"type": "number", "title": "Max Temperature", "description": "The condition starts when the temperature goes above this value", "default": 80.0},
    "temperature_hysteresis": {"type": "number", "title": "Hysteresis", "description": "The condition ends at or below Max Temperature minus this (0 = off)", "default": 2.0, "minimum": 0},
    "temperature_hold_seconds": {"type": "number", "title": "Hold (s)", "description": "How long the condition must last before the alert is raised", "default": 900, "minimum": 0}
  },
  "required": ["max_temperature", "temperature_hold_seconds"]
}
```

## Code and tests
- Python: [python/sustained-condition.md](python/sustained-condition.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/sustained-condition.md](java/sustained-condition.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/sustained-condition.md](csharp/sustained-condition.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`max_temperature`, `temperature_hysteresis` and `temperature_hold_seconds` are per-asset parameters (`defaults.parameters` where the operator sets nothing). The stream handler reads the limit and the band at each reading, the timer reads the hold at each check, so a runtime edit (`flags.enable_runtime_update.parameters`, default `true`) applies mid-excursion: a shortened hold raises at the next check, a raised limit does not end an excursion until a reading does. The timer's interval is fixed when the app starts: never a parameter or a configuration key.

## Rules
- **Platform limit:** the three parameters are declared with defaults; a name the code reads but `app.yaml` does not declare never arrives and the code runs on its default (`kelvin app validate` does not read the code, so it cannot report it).
- State is per process: an excursion that runs across a restart waits a full hold again, and publishing the cleared flag once on the first normal reading after a start clears a flag a previous run left raised.

## See also
- [timers-schedules-tasks.md](timers-schedules-tasks.md) (the timer) · [publish-guard.md](publish-guard.md) · [app-io.md](app-io.md) · [parameters.md](parameters.md)
