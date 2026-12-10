# Exporter IO (exporters)

## Intent
Send platform data out (a data lake, a historian, an HTTP API): an exporter declares no data streams; `exporter_io` declares one capability profile and the operator maps assets and data streams to it at deployment, filling one `io_configuration` form per mapped stream (where the value goes: a tag, a path, a table). The mapped streams arrive as ordinary data messages; the exporter publishes nothing back.

## app.yaml
```yaml
type: exporter                      # replaces `type: app`; the rest of the header is unchanged
flags:
  enable_runtime_update:
    configuration: true             # exporters expose only `configuration` here
exporter_io:                        # one capability profile, not a stream list: no data_streams at all
  - name: default
    data_types: [number, string, boolean]   # add `object` for JSON payloads; no `control` key
ui_schemas:
  configuration: ui_schemas/configuration.json
  io_configuration:
    default: ui_schemas/io_default.json     # keyed by profile name: the form the operator fills per mapped stream
defaults:
  configuration:                    # destination settings
    endpoint_url: http://localhost:8080/ingest
    flush_interval_seconds: 10
    request_timeout_seconds: 10
```

## ui_schemas
The per-stream form; its keys are what the code reads from the mapping:
```json ui_schemas/io_default.json
{"type": "object", "properties": {"tag": {"type": "string", "title": "External tag"}}, "required": ["tag"]}
```
The destination settings form:
```json ui_schemas/configuration.json
{
  "type": "object",
  "properties": {
    "endpoint_url": {"type": "string", "title": "Endpoint URL"},
    "flush_interval_seconds": {"type": "number", "title": "Flush interval (s)", "minimum": 1},
    "request_timeout_seconds": {"type": "number", "title": "Request timeout (s)", "minimum": 1}
  },
  "required": ["endpoint_url"]
}
```

## Code and tests
- Python: [python/exporter-io.md](python/exporter-io.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
- **The io form** (`ui_schemas.io_configuration.<profile>`): filled by the operator per mapped stream at deployment; the app reads the stream's values at each message, so a stream mapped or remapped while the app runs (a new manifest) is picked up at its next value.
- **`defaults.configuration`**: the destination settings (endpoint, interval, credentials via `<% secrets.name %>`), exposed with `ui_schemas.configuration`; with `flags.enable_runtime_update.configuration: true` the flush loop uses the new values at its next flush ([configuration.md](configuration.md)).
- **No `parameters`**: the SDK model rejects them on an exporter; per-destination values are configuration or the per-stream form.

## Rules
- **Platform limit:** every `exporter_io` profile has a `ui_schemas.io_configuration` entry and every entry a profile; `data_types` are `number | string | boolean | object`; `control` is not an exporter key (exporters receive no control changes). `kelvin app validate` check `exporter` reports all three as errors. Streams the operator maps while the app runs arrive after a new runtime manifest: consume through a filter that follows the manifest, never one fixed at connect, or they are silently dropped (validate does not read the code).
- **Platform limit:** no `data_streams`, `parameters`, `control_changes`, `recommendations` or `data_tags`: the SDK model rejects them (check `sdk_models`). Keep one profile: the platform rejects more than one dynamic IO at upload (`err_app_multiple_dynamic_io_not_allowed`); put per-stream differences in the form.
- Never lose data on a failed send: keep the batch and retry on the next flush; log the failure with the batch size.
- `kelvin app test simulator` does not run exporters ("invalid app type"): test with the SDK's harness only.

## See also
- [importer-io.md](importer-io.md) importers, the mirror image (operator-mapped streams that the app publishes)
- [configuration.md](configuration.md) destination settings and runtime updates · [data-quality.md](data-quality.md) exporters may publish quality metrics · [custom-actions.md](custom-actions.md)
