# Changelog

The changes in each release of the Kelvin SDK plugin, newest first. Each section is also the release's notes on
GitHub.

## 0.2.0

- `features`: a `process` page for process apps (`type: process`), which run on a Process, a set of Assets connected
  by Relationships: the `app.yaml` declaration with its nodes and relationships, the code and the test, in Python.
  The page lays down as a whole app.
- `recipes` and `lifecycle`: process apps in the pick table, and `kelvin app test simulator --process-file` to run
  one on a Process described in a file.
- Java and C#: a `store` page. Keep an app's state across restarts, or share it between workloads, in the cluster's
  key-value store, and test it on the harness's in-memory store.
- Java and C#: a `data-quality` page. Publish data quality scores and read the platform's quality metrics.
- Python, Java and C#: the test harness warns when the app publishes a data quality metric its runtime manifest does
  not declare, since the platform drops it. `ManifestBuilder` declares data quality metrics from `app.yaml` or one by
  one.
- Corrected: the `store` page's watch loop skips the events already applied per key. A revision counts for the
  whole store, and a watch's replay does not come in its order, so one last-applied revision for every key could
  skip a key. After watching again, it also drops from a copy of the keys the ones the replay did not send: a key
  deleted or expired while the watch was down sends nothing.
- Corrected: a stopped high-availability replica stops acting at once, but its lease is not released. Another replica
  takes over when the lease runs out, as after a crash.
- Corrected: in Java, `publish` also returns `false` for a failed write, and throws only before the first manifest, so
  `onConnect` can publish.

## 0.1.0

The first public release, for Claude Code and Codex.

- `recipes`: complete, tested Kelvin apps to start from, one per runtime shape, laid down and renamed in one call.
  Nine in Python; the most common shapes in Java and C# too.
- `features`: one page per SDK feature, with its `app.yaml` declaration, UI schema, code and test in Python, Java
  and C#.
- `lifecycle`: run an app against the simulator or a CSV file, then build, upload and deploy it with the `kelvin` CLI.

Needs the `kelvin` CLI 9.9.0b1 or newer: `uv tool install "kelvin-sdk>=9.9.0b1"`.
