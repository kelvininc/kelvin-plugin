---
dependencies: [httpx]  # added to pyproject.toml next to kelvin-python-sdk
---

# http-batch-exporter

**Shape (exporter):** one `@app.task` reads every asset data message with
`app.stream_filter(filters.is_asset_data_message)` → looks up the stream's io form
(`app.assets[asset].datastreams[stream].configuration`, the external `tag`) → buffers (at most `max_buffer_records`, oldest dropped) → a second task
POSTs the buffer every `flush_interval_seconds` with `httpx`, `MAX_BATCH` records per request; a
batch in flight is out of the buffer until its POST fails and puts it back. Publishes nothing back to Kelvin. Not
`@app.stream()`: its asset and input filter is fixed at connect, so streams the operator maps later
would be dropped. Tests run it in `kelvin.testing` with `httpx.MockTransport` as the endpoint, a remap
included.

**Use when the user says:** "send / export / push data out of Kelvin", "to S3 / a data lake / a
historian / an HTTP API", "forward the values of these streams".

**Rename map:** `endpoint_url` / `flush_interval_seconds` / `request_timeout_seconds` /
`max_buffer_records` (configuration; the last bounds the buffer while the endpoint is down or slow), `tag` (per-stream mapping key in `ui_schemas/io_default.json`), `to_record` and `flush`
(the units under test).

**Knobs:** swap `httpx` for the target's client (boto3, a database driver) and keep the buffer and
retry; add auth headers from `defaults.configuration` (`<% secrets.name %>`); `MAX_BATCH` sets the records per
request; flush on a count as well as on time for a steadier request size.
