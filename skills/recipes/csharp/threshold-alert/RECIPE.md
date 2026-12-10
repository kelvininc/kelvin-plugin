# threshold-alert (C#)

**Shape:** stream → compare with a per-asset parameter → publish a boolean flag + message, only on change.

**Use when the user says:** "alert/flag/notify when X goes above/below Y", "detect when the machine
overheats", "set a limit per machine". No aggregation, no actions on the equipment.

**Rename map:**

| Placeholder | Meaning |
| --- | --- |
| `temperature` | the input datastream |
| `temperature_alert` / `alert_message` | the outputs |
| `max_temperature` | the per-asset limit parameter |
| `temperature_hysteresis` | the per-asset clear band below the limit (0 turns it off) |
| `CheckTemperature` | the handler |
| `pump-001` | the test asset |

**Knobs:** for a low limit flip `>` to `<` and the band to `limit + hysteresis`; if the user
wants an operator action instead of a flag, switch to `recommendation-control-change`. `lastState`
is a local the handler captures, read and written by handlers alone, which run one at a time; a task
or timer that reads it too needs a `ConcurrentDictionary`.
