# Control changes

## Intent
A setpoint written to a data stream and tracked by the platform (expiry, retries, status). `control_changes.outputs` lists the streams this app commands; `control_changes.inputs` lists the streams this app owns and receives commands for, each acknowledged by the app. Default: a setpoint change rides inside a recommendation ([recommendations.md](recommendations.md)); a standalone control change only when the request says the app acts without approval.

## app.yaml
```yaml
data_streams:
  inputs:
    - name: pressure
      data_type: number
control_changes:
  inputs:  # the platform commands these; the app applies and acks them (on_control_change)
    - name: valve_setpoint
      data_type: number
  outputs:  # the app commands these (ControlChange)
    - name: pump_speed_setpoint
      data_type: number
parameters:
  - name: min_setpoint
    data_type: number
  - name: max_setpoint
    data_type: number
  - name: max_pressure
    data_type: number
  - name: safe_pump_speed
    data_type: number
defaults:
  parameters:
    min_setpoint: 0.0
    max_setpoint: 100.0
    max_pressure: 50.0
    safe_pump_speed: 800.0
ui_schemas:
  parameters: ui_schemas/parameters.json
```
A name may also sit in `data_streams.outputs` (with `control_changes.inputs`: the app owns and writes it) or in `data_streams.inputs` (with `control_changes.outputs`: the app reads back what it commands), with the same `data_type` and `unit`.

## ui_schemas
```json ui_schemas/parameters.json
{
  "type": "object",
  "properties": {
    "min_setpoint": {"type": "number", "title": "Min Setpoint", "default": 0.0},
    "max_setpoint": {"type": "number", "title": "Max Setpoint", "default": 100.0},
    "max_pressure": {"type": "number", "title": "Max Pressure (bar)", "default": 50.0},
    "safe_pump_speed": {"type": "number", "title": "Safe Pump Speed (rpm)", "default": 800.0}
  }
}
```

## Code and tests
- Python: [python/control-changes.md](python/control-changes.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/control-changes.md](java/control-changes.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/control-changes.md](csharp/control-changes.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`min_setpoint` / `max_setpoint` bound the commands the app accepts on `valve_setpoint`; `max_pressure` and `safe_pump_speed` drive the standalone change. All are per-asset parameters: an operator edit reaches the running app and applies to the next command or sample, and a control change already sent keeps its payload (nothing re-issues it). Expiry and retries are constants in the code; make them parameters when the request wants them tunable ([parameters.md](parameters.md)).

## Rules
- **Platform limit:** a name cannot be in both `data_streams.inputs` and `control_changes.inputs`, nor in both `data_streams.outputs` and `control_changes.outputs`; a name shared across the allowed pairs keeps one `data_type` and `unit`; names are unique within each list (`kelvin app validate`, `sdk_models` check: `ConfigError`). The stream a control change targets is declared (`control_changes.outputs` for one the app commands); `kelvin app validate` does not read the code, so it cannot check the target. A `control_changes.outputs` datastream must exist on the asset at deploy.
- **Standalone wire shape:** a standalone control change carries an absolute `expiration_date` (the payload has no delta); inside a recommendation the expiration is a delta in seconds counted from acceptance: prefer it there ([recommendations.md](recommendations.md)). The retry interval travels as `timeout`. `payload.queueing.mode` orders the change against others on the same datastream: `ENQUEUE` (platform default) joins the queue, `NEXT` supersedes the queued ones and runs next, `IMMEDIATE` also interrupts the one in progress; omit it unless the request asks.
- **Who sees what.** The app that sends a control change never receives it back: the platform delivers the setpoint to the app that owns the stream as a plain data message on that stream, and the sender gets status messages for it, correlated on `payload.control_change_id` (the message id of the change it sent). The data message the receiver gets carries the control change id as its envelope trace id (the sender's message id, the same value its statuses carry as `payload.control_change_id`): log it to tie a setpoint to the change that caused it; a sample that is not a control change has no trace id unless its publisher set one. The receiver may answer with an acknowledgement on the setpoint's datastream that sets the state (`processed`, `applied`, `rejected` or `failed`) and carries that trace id back as its `control_change_id`, never the data message's own id (new on every delivery): build it from the setpoint, which copies both.
- **Status** is observation only: a status carries `payload.state`, `payload.message`, optional `payload.control_change_id` and `payload.reported` (`before` / `after`) and needs no acknowledgement. Guard standalone outputs per excursion from the app's own inputs (multi-input, freshness and cooldown: [publish-guard.md](publish-guard.md)), never from statuses.

## See also
- [recommendations.md](recommendations.md) · [custom-actions.md](custom-actions.md) · [publish-guard.md](publish-guard.md) · [app-io.md](app-io.md) · [parameters.md](parameters.md)
- [SKILL.md](SKILL.md#krn) · [testing.md](testing.md)
