# Recommendations

## Intent
A decision the app proposes for one asset, which an operator accepts or rejects: a setpoint change (a control change), a work order (a custom action) or an advisory with nothing to execute, with the evidence behind it. Every action an app takes on an asset rides inside a recommendation unless the request says the app acts without approval ([control-changes.md](control-changes.md), [custom-actions.md](custom-actions.md)).

## app.yaml
```yaml
data_streams:
  inputs:
    - name: motor_speed
      data_type: number
control_changes:
  outputs:  # the setpoint the embedded control change targets (control-changes.md)
    - name: speed_setpoint
      data_type: number
recommendations:
  outputs:
    - type: speed_reduction  # the `type` the code publishes; unique within the list
parameters:
  - name: max_speed
    data_type: number
  - name: target_speed
    data_type: number
  - name: closed_loop  # the app's own switch: true -> recommendations go out auto-accepted
    data_type: boolean
defaults:
  parameters:
    max_speed: 1800.0
    target_speed: 1500.0
    closed_loop: false
ui_schemas:
  parameters: ui_schemas/parameters.json
```
A custom action inside the recommendation needs its type under `custom_actions.outputs` and its payload schema under `ui_schemas.custom_actions.<type>` ([custom-actions.md](custom-actions.md)).

## ui_schemas
```json ui_schemas/parameters.json
{
  "type": "object",
  "properties": {
    "max_speed": {"type": "number", "title": "Max Speed (rpm)", "default": 1800.0},
    "target_speed": {"type": "number", "title": "Target Speed (rpm)", "default": 1500.0},
    "closed_loop": {"type": "boolean", "title": "Closed Loop", "description": "Auto-accept this app's recommendations", "default": false}
  }
}
```

## Code and tests
- Python: [python/recommendations.md](python/recommendations.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/recommendations.md](java/recommendations.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/recommendations.md](csharp/recommendations.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`max_speed`, `target_speed` and `closed_loop` are per-asset parameters: an operator edit reaches the running app as a new runtime manifest (`flags.enable_runtime_update.parameters`, default `true`), and code that reads them per message uses the new value from the next sample. A recommendation already sent is not re-evaluated or withdrawn, and `closed_loop` only changes the recommendations sent after the edit: there is no platform parameter for loop mode, so the app declares its own (any name) and sends its recommendations auto-accepted while it is on; when the request is silent, the default is `false`. Expiry, retries and confidence are constants in the code; make one a parameter when the request wants the operator to tune it ([parameters.md](parameters.md)). No app-wide configuration is involved.

## Rules
- **Platform limit:** `type` matches `^[a-zA-Z0-9]([-_ .a-zA-Z0-9]*[a-zA-Z0-9])?$` and is unique in `recommendations.outputs` (`kelvin app validate`, `sdk_models` check: "duplicate recommendation type(s)"); `confidence` is 1 to 4. Every type the code recommends is listed under `recommendations.outputs` and the embedded control change's stream is declared (`control_changes.outputs`, [control-changes.md](control-changes.md)); `kelvin app validate` does not read the code, so it checks neither.
- **Platform limit:** a deploy needs every declared type assigned on each asset in `runtime.yaml` (`recommendations: {<type>: {way: output}}`) and the type created on the platform first; without the assignment it fails with `recommendation missing: "<type>"`. `kelvin app validate -r runtime.yaml` names each asset without the assignment, and with `--assets` each type the platform lacks ([../lifecycle/SKILL.md](../lifecycle/SKILL.md#rules-that-cost-a-deploy-when-missed)).
- **Control change target.** The embedded control change names the app's own IO, the `control_changes.outputs` name its KRN is built from; the platform maps it through the workload's `map_to` to the datastream it writes, and the recommendation shows that platform name.
- **Expiration.** An embedded control change takes an expiration delta (counted from acceptance), an absolute expiration date, or neither and inherits the recommendation's `expiration_date`; one of them must exist. Prefer the delta: an absolute date can lapse while the operator decides.
- **Once per excursion.** The stream delivers every sample: keep per-asset state and clear it when the input is back in band; multi-input decisions, freshness and cooldown go through the publish guard ([publish-guard.md](publish-guard.md)). Nothing on the stream withdraws a recommendation: it lapses at `expiration_date` or the operator answers it.
- **What comes back.** Nothing for the recommendation itself on the stream. The app receives a control change status per state of a control change the platform runs for it (`payload.state`, `message`, optional `control_change_id` and `reported` before/after values) and one report per custom action on its terminal state ([custom-actions.md](custom-actions.md)). The recommendation's own state (`pending`, `accepted`, `rejected`, `auto_accepted`) is read through the recommendation API with `kelvin.permission.recommendation.read` ([api-permissions.md](api-permissions.md)).
- **Relative setpoints.** "Reduce the setpoint by 5%" is relative to the **setpoint**, not the measured value: declare the setpoint datastream under `data_streams.inputs` as well as `control_changes.outputs` (the manifest maps it to one input-output control change), keep the last value per asset from that stream, and recommend nothing until one has been seen. An absolute target is a parameter instead.

## See also
- [control-changes.md](control-changes.md) · [custom-actions.md](custom-actions.md) · [evidences.md](evidences.md) · [publish-guard.md](publish-guard.md) · [parameters.md](parameters.md) · [api-permissions.md](api-permissions.md)
- [SKILL.md](SKILL.md#krn) · [testing.md](testing.md)
