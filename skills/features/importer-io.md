# Importer IO (dynamic IO)

## Intent
Bring external data in (OPC-UA, Modbus, MQTT, REST): an importer declares no data streams; `importer_io` declares capability profiles and the operator maps assets and data streams to it at deployment, filling one `io_configuration` form per mapped stream. Same SDK runtime as a SmartApp; only the declaration and the loop differ.

## app.yaml
```yaml
type: importer                      # replaces `type: app`; the rest of the header is unchanged
flags:
  enable_runtime_update:
    configuration: true             # importers expose only `configuration` here
importer_io:                        # capability profiles, not a stream list: no data_streams at all
  - name: default
    data_types: [number, string, boolean]   # the model default; add `object` for JSON payloads
    control: false                  # true: the mapped streams also receive control changes
ui_schemas:
  io_configuration:
    default: ui_schemas/io_default.json   # keyed by profile name: the form the operator fills per mapped stream
defaults:
  configuration:                    # connector settings; expose them with ui_schemas.configuration as on a SmartApp
    base_url: http://localhost:8080
    poll_interval_seconds: 30
    request_timeout_seconds: 10
```

## ui_schemas
```json ui_schemas/io_default.json
{
  "type": "object",
  "title": "REST field mapping",
  "properties": {
    "path": {"type": "string", "title": "Endpoint path", "description": "Appended to the base URL, e.g. /devices/pump-1"},
    "field": {"type": "string", "title": "JSON field", "description": "Top-level key of the JSON response"},
    "primitive": {"type": "string", "title": "Data type", "enum": ["number", "string", "boolean"], "default": "number"}
  },
  "required": ["path", "field", "primitive"]
}
```
Its keys are what the code reads from each mapped stream's `configuration`.

## Code and tests
- Python: [python/importer-io.md](python/importer-io.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
- **The io form** (`ui_schemas.io_configuration.<profile>`): filled by the operator per mapped stream at deployment; the app reads each mapped stream's values after connect. The operator can remap at runtime (a new manifest): rebuild the routing each cycle (REST, OPC-UA) or at the next reconnect (MQTT); never cache it at connect.
- **`defaults.configuration`**: connector settings (host, interval, credentials via `<% secrets.name %>`), exposed with `ui_schemas.configuration` ([configuration.md](configuration.md)). With `flags.enable_runtime_update.configuration: true` the loop sees the new values at its next cycle (re-read them there, never once at start). Per-stream mapping (topic, node id, path) never goes here, and connector settings never go in the io form.
- **No `parameters`**: the SDK model rejects them on an importer; a per-stream knob belongs in the io form.

## Rules
- **Platform limit:** `kelvin app validate` (check `importer`) errors when an `importer_io` profile has no `ui_schemas.io_configuration` entry or vice versa, and when the importer declares `data_streams.inputs`. It does not read the code: the importer owns its loop (the language file says how). Keep one profile: the platform rejects more than one dynamic IO at upload (`err_app_multiple_dynamic_io_not_allowed`); put per-stream differences in the form.
- An API call from an importer needs a root `api_permissions` list ([api-permissions.md](api-permissions.md)); the `data_quality` block works on importers as on SmartApps ([data-quality.md](data-quality.md)); health probes and leader election only when asked ([health-ha.md](health-ha.md)).

## See also
- [exporter-io.md](exporter-io.md) exporters, the mirror image: operator-mapped streams the app reads and sends out
- [custom-actions.md](custom-actions.md) · [control-changes.md](control-changes.md) · [configuration.md](configuration.md) (`defaults.configuration`, `ui_schemas.configuration`) · [app-yaml.md](app-yaml.md)
