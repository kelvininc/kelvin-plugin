---
dependencies: ["kelvin-python-sdk[ai]"]  # windows yield pandas DataFrames
---

# tumbling-window-stats

**Shape:** `@app.task` iterating `app.tumbling_window(...)` → pandas DataFrame per asset per window →
publish aggregates. Requires `kelvin-python-sdk[ai]`: the front matter above adds it to `pyproject.toml`.

**Use when the user says:** "every 15 minutes compute the average/max/min of the last 15 minutes",
"aggregate per shift/hour", "batch statistics". Time-based, non-overlapping.

**Rename map:** `pressure` (input), `pressure_mean` / `pressure_max` (outputs), `window_seconds`
(configuration), `window_stats` (task name), `publish_stats` (one window's work, caught per window so a
failure skips that window instead of ending the task), `comp-01` (test asset).

**Knobs:** `app.hopping_window(window_size=..., hop_size=...)` for overlapping windows;
`pre_fill=True` + `api_permissions: [kelvin.permission.storage.read]` to start with a full window
after restart; more inputs → more DataFrame columns named after the inputs.
