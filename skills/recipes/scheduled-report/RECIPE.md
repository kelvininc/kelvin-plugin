# scheduled-report

**Shape:** `@app.schedule(cron=...)` → timeseries API read (history, not a stream input) → publish
outputs. The API call is isolated in `fetch_daily_mean` so tests monkeypatch it; the daily mean is
sample-weighted (hourly sums over hourly counts), each asset is reported on its own (one API error
costs that asset only), and the outputs carry the window's end as their timestamp.

**Use when the user says:** "every day at 8am", "end of shift summary", "weekly report", "look at
yesterday's data", "compare with the last 7 days". Needs `api_permissions: [kelvin.permission.storage.read]`.

**Rename map:** `daily_report` / `daily_mean_flow` (outputs), `source_stream` (configuration),
`daily_report` (also the schedule handler name, asserted by `TestRegistration`: rename each occurrence
to its own new name, not with one global replace), `cron="0 8 * * *"` (cadence), `well-01` (test asset).

**Knobs:** `@app.schedule(every="weekday", at="08:00", timezone="Europe/Lisbon")` for readable
schedules; `@app.timer(interval=300)` for "every 5 minutes"; replace the aggregation with
`await series.to_df()` (needs the `[ai]` extra) for pandas work. The cadence lives in the decorator
(fixed at import), never in the configuration. `time_bucket` takes `us`/`ms`/`s`/`m`/`h` only ("1d" is a
400) and buckets align to the clock, not to `start_time`: keep hourly buckets and combine them (`sum`/`count`
for a mean, `min`/`max` for extremes; never average the hourly means).
