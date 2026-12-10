---
dependencies: [httpx]  # added to pyproject.toml next to kelvin-python-sdk
---

# rest-poll-importer

**Shape (importer):** manual async loop → poll a REST endpoint per mapped path → pick JSON fields →
publish `Message(KMessageTypeData(primitive))` to the asset/datastream the operator mapped.
No `@app.stream`: pure helpers + `httpx.MockTransport` in tests, plus one `kelvin.testing` harness test
(`TestWithHarness`) where the manifest carries the operator's mapping (`httpx` is a runtime
dependency in `pyproject.toml`).

**Use when the user says:** "bring data from an external API/system into Kelvin", "connector",
"ingest from HTTP/REST", "poll every N seconds". For MQTT/OPC-UA swap the client library and keep the
routing/coercion code (see the feature page [importer-io.md](../../features/importer-io.md)).

**Rename map:** `base_url` / `poll_interval_seconds` (configuration), `path` / `field` / `primitive`
(per-stream mapping keys in `ui_schemas/io_default.json`), `poll_once` (the unit under test).

**Knobs:** add auth headers from `defaults.configuration` (`<% secrets.name %>`); set
`importer_io[].control: true` and wire `app.on_control_change` if the external system accepts writes.
