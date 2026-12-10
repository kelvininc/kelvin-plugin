---
dependencies: [httpx]  # added to pyproject.toml next to kelvin-python-sdk
---

# config-driven-poller

**Shape (`type: app`):** one `@app.task` loop → re-read `app.app_configuration` → GET the configured
URL once per asset → publish to the asset's declared output → `await app.clock.sleep(interval)`.
`@app.on_app_configuration` wakes the loop, which polls with the new values at once.
The callback fires only when the dictionary changes after the first manifest (never at start, never
for an identical one); the HTTP calls go through `TRANSPORT`, which the tests replace with
`httpx.MockTransport` to assert each request.

**Use when the user says:** "poll an API every N minutes", "the URL / interval are global settings an
admin can change at runtime", "fetch the weather / a price / a forecast for each site and publish it".
The outputs are fixed datastreams the app declares. When the operator instead maps arbitrary external
fields to datastreams at deploy, use `rest-poll-importer`.

**Rename map:**

| Placeholder | Meaning |
| --- | --- |
| `api_url` / `poll_interval_seconds` / `request_timeout_seconds` | the configuration keys (`defaults.configuration`, `ui_schemas/configuration.json`, `_settings`) |
| `ambient_temperature` | the output datastream |
| `params={"site": site}` / `["temperature"]` in `fetch_temperature` | the query the provider takes / the JSON field read: edit in place, not a global replace (tests assert the URL) |
| `poll_loop` / `on_app_configuration` | the handler names (tests assert on them) |
| `site-01` | the test asset name |

**Knobs:** the cadence lives in the configuration, so it is a `@app.task` loop, never
`@app.timer(interval=...)` (fixed at import). The callback logs key names, never values.
For a cadence in minutes, keep the key name the user gives and multiply by 60 in `_settings`. Auth
headers go in `defaults.configuration` as `<% secrets.name %>`. When the provider's location id is not
the asset name, read a per-asset parameter or an asset property for `params`
([parameters.md](../../features/parameters.md), [asset-properties.md](../../features/asset-properties.md)).
For one request that returns every site, call it once per cycle and pick each asset's value from the
body.
