# Custom actions

## Intent
A typed request (work order, ticket, email, device command) for an executor: a platform action type plus a JSON `payload`, answered by a report. `custom_actions.outputs`: types this app creates, each answered by one report on its terminal state; `custom_actions.inputs`: types this app executes, answering each with a result. Default: standalone, as on this page, when the request says to raise, create or open one; inside a recommendation ([recommendations.md](recommendations.md)) when an operator approves it first.

## app.yaml
```yaml
data_streams:
  inputs:
    - name: vibration
      data_type: number
  outputs:
    - name: work_order_status  # open, then completed | failed | cancelled | expired
      data_type: string
parameters:
  - name: max_vibration
    data_type: number
custom_actions:
  outputs:  # types this app creates (CustomAction); their reports arrive automatically
    - type: work_order
  inputs:  # types this app executes (on_custom_action)
    - type: restart_pump
ui_schemas:
  parameters: ui_schemas/parameters.json
  custom_actions:  # JSON schema of each type's payload, keyed by type; embedded in the manifest
    work_order: ui_schemas/work_order.json
    restart_pump: ui_schemas/restart_pump.json
defaults:
  parameters:
    max_vibration: 5.0
```

## ui_schemas
```json ui_schemas/parameters.json
{"type": "object", "properties": {"max_vibration": {"type": "number", "title": "Max Vibration (mm/s)", "default": 5.0}}}
```
```json ui_schemas/work_order.json
{
  "type": "object",
  "properties": {"priority": {"type": "string", "enum": ["low", "high"]}, "equipment_id": {"type": "string"}},
  "required": ["priority", "equipment_id"],
  "additionalProperties": false
}
```
```json ui_schemas/restart_pump.json
{"type": "object", "properties": {"reason": {"type": "string"}}, "additionalProperties": false}
```

## Code and tests
- Python: [python/custom-actions.md](python/custom-actions.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/custom-actions.md](java/custom-actions.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/custom-actions.md](csharp/custom-actions.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`max_vibration` is a per-asset parameter: an operator edit reaches the running app and applies to the next sample; it changes nothing about a work order already raised. The expiration and the work order's `priority` are constants in the code; make them parameters when the request wants them tunable ([parameters.md](parameters.md)). A minimum time between two work orders for one asset is the `action_cooldown_seconds` guard of [publish-guard.md](publish-guard.md).

## Rules
- **Platform limit:** `type` matches `^[a-zA-Z0-9]([-_ .a-zA-Z0-9]*[a-zA-Z0-9])?$` (`kelvin app validate`, `sdk_models` check); every `ui_schemas.custom_actions` key is a declared type with an existing file (`ConfigError` when the manifest is built; one schema per type, inputs and outputs alike) and `payload` must satisfy it; every action carries an `expiration_date`. Every type the code creates is under `custom_actions.outputs`; `kelvin app validate` does not read the code, so it cannot check that. Renaming the type renames its schema file.
- **Reports** are automatic for every type under `custom_actions.outputs`: one per action, on its terminal state only, delivered at most once and never deduplicated (a report published twice reaches the app twice). So never block on one, ignore an id that is not pending, and drop a pending action at its own `expiration_date`, or the asset stays covered for good. A report's `response` may be empty even when `completed` and is never set on `cancelled`.
- **Correlation.** Standalone: the id the app sets on the action comes back as the report's `action_id`. Inside a recommendation an id the app sets is carried to the wire too; left unset, correlate on the action's trace id or on a key in `payload`, both come back on the report.
- **Outcome.** A successful publish means the action left the app, not that a ticket exists: the outcome is the report (`payload.state` and `payload.message`). Publish at most an `open` status when the action goes out (`work_order_status` here) and the final one from the report (`completed`, `failed`, `cancelled`); an action without a report by its expiration is `expired`, never `created`.
- **Execute only.** An app that only runs a type another app raises (this page's `work_order`, say) declares it under `custom_actions.inputs` alone, with its schema in `ui_schemas.custom_actions`, and keeps only the executor handler and its test: it drops `custom_actions.outputs` and their schemas, the `vibration` input, `work_order_status`, `max_vibration` with the parameters schema, and the raiser's state, report handler and tests. Its result (success, message, response) is what the raiser's report carries. The deploy lists the type in `runtime.custom_actions` with `way: input-ca`; with no data streams declared, an asset entry is its `resource` alone ([../lifecycle/examples/runtime-custom-actions.yaml](../lifecycle/examples/runtime-custom-actions.yaml)).
- **Importers and exporters** declare the same top-level `custom_actions` block (not inside `importer_io` / `exporter_io`).

## See also
- [recommendations.md](recommendations.md) · [control-changes.md](control-changes.md) · [publish-guard.md](publish-guard.md) · [sustained-condition.md](sustained-condition.md) · [importer-io.md](importer-io.md) · [parameters.md](parameters.md)
- [SKILL.md](SKILL.md#krn) · [testing.md](testing.md)
