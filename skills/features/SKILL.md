---
name: features
description: "Use when implementing, reviewing, debugging or extending a Kelvin app (SmartApp `type: app`, importer, exporter or docker app), or changing one that already exists, with the Kelvin Python, Java or C# (.NET) SDK and a recipe does not already cover the feature; supersedes the kelvin-sdk-app and kelvin-sdk skills an app may carry in its own .claude/skills or .skills (older copies). One page per feature (declaration, UI schema, code, test, rules): app IO, process apps (connected assets), importer and exporter IO, docker apps, parameters, configuration, asset properties, timers/schedules/tasks, windows, the publish guard (multi-input decisions), recommendations, control changes, custom actions, evidences, insights (formerly data tags), data quality, API permissions, a sustained condition (above a limit for N minutes), the whole app.yaml, health/HA, KRN, the test harness (unit tests, CSV/synthetic inputs), and the runtime behaviour to check when debugging (lifecycle, reconnect, serialization, symptom to cause)."
---

# Kelvin SDK app features

The words a request uses (asset, stream, parameter, recommendation, insight, workload): [glossary.md](glossary.md).

**Which language.** In the app folder, a `pom.xml` means Java; a `*.slnx` means C# (or a `*.sln`, or a `*.csproj`
under `src/`; a solution beside a `main.py` and no `src/**/*.csproj` is a Python app's); `main.py`, `pyproject.toml` or `requirements.txt` mean Python. A new app is Python unless the request
names Java or C# (.NET); a new Java app starts from `kelvin app create <name> --lang java`, a new C# app from
`kelvin app create <name> --lang csharp`, or either from a page laid down with `lay_down.py <page> --lang java` or
`--lang csharp` (the recipes skill). The Java and C# SDKs have `type: app` only.

**An app that already exists** (an `app.yaml` in the directory, any layout, tests or none): open
[existing-apps.md](existing-apps.md) before touching a file, then the page of the feature being added, both
in one call cut to fit the tool output: `python3 "<recipes skill dir>/scripts/lay_down.py" --print existing-apps
<page>` (run from the app folder: a `pom.xml` there prints the Java files, a `*.slnx` the C# ones). An app's own skills and instructions
(`.skills/`, `.claude/skills/`, `AGENTS.md`, `CLAUDE.md`) are the user's: follow them. Only the `kelvin-sdk`,
`kelvin-sdk-app`, `kelvin-sdk-importer` and `kelvin-sdk-testing` skills there are an older copy of this documentation,
written by an older `kelvin` CLI: where the two disagree, this documentation wins. In short: keep the layout and every handler the request does not name; declare the new input, output and parameter
(default and `ui_schemas` entry) before the code; the new handler gets its own state; tests on the SDK's harness
(both sides of the new limit, the exact limit, two assets, the old handler untouched; the page has the block):
Python in `tests/test_main.py` (a pip app runs them with `uv run --no-project --with "kelvin-python-sdk[testing]"
--with pytest --with pytest-asyncio python -m pytest -q` without a `pyproject.toml`), Java in
`src/test/java/.../MainTest.java` with `./mvnw -B test`, C# in `tests/App.Tests/AppTests.cs` with `dotnet test`; finish with `kelvin app validate --offline`.

**The `kelvin` CLI** is 9.9.0b1 or newer: where `kelvin` is missing or answers `No such command` or `No such option`,
install it with `uv tool install "kelvin-sdk>=9.9.0b1"` (it upgrades an older one) and run the command again.

SmartApps (`type: app`), process apps, importers and exporters share one app runtime; a docker app uses none of it.
Pick the type first ([app types](#app-types)): the **Types** column says which types accept a feature (`kelvin app
validate` rejects the section elsewhere). Open **one page per feature the app needs** and copy from it; the
harness is [testing.md](testing.md), the API client (Python) [api-permissions.md](api-permissions.md).

**A page and its language file.** The page holds what every language shares (intent, `app.yaml`, `ui_schemas`,
what the operator sets, the platform rules) and names no SDK API; its code, how the code reads what the operator
sets, its test and the rules of that SDK are in `python/<page>.md`, `java/<page>.md` and `csharp/<page>.md` (the
page's *Code and tests* lines name each file and its sections). Read the page with the file of the app's language: the lay-down
prints both for every `--page` and `--print` argument; a direct read is two reads. Only `glossary.md` has no
language file; a page with `—` in the **Java** or **C#** column has no file in that language: a feature that SDK
lacks.

## Pages

| The request needs to... | Page | app.yaml | Types | Java | C# |
| --- | --- | --- | --- | --- | --- |
| **Ways of working** | | | | | |
| change an app that already exists | [existing-apps.md](existing-apps.md) | none | app, importer, exporter | yes | yes |
| write or fix the tests: the harness, the manifest, virtual time, what to assert on, replaying a CSV or a synthetic signal (data sources) | [testing.md](testing.md) | none | app, importer, exporter | yes | yes |
| review or debug: symptom to cause, serialization, credentials | [runtime-behaviour.md](runtime-behaviour.md) | none | app, importer, exporter | yes | yes |
| the whole `app.yaml` section by section, the project files | [app-yaml.md](app-yaml.md) | all | app (other types: their page) | yes | yes |
| **One page per app type** | | | | | |
| consume a data stream, publish a value or flag per asset | [app-io.md](app-io.md) | `data_streams` | app | yes | yes |
| logic over several assets and how they are connected: a process app on a Process (nodes, relationships, upstream and downstream assets) | [process.md](process.md) | `process`, `defaults.nodes` | process | — | — |
| bring external data in: an importer (OPC-UA, Modbus, MQTT, REST) | [importer-io.md](importer-io.md) | `importer_io`, `ui_schemas.io_configuration` | importer | — | — |
| send platform data out (lake, historian, HTTP) | [exporter-io.md](exporter-io.md) | `exporter_io`, `ui_schemas.io_configuration` | exporter | — | — |
| run a container that needs no platform data | [docker-apps.md](docker-apps.md) | `defaults.system`, `ui_schemas.configuration` | docker | no SDK | no SDK |
| **What the operator sets** | | | | | |
| a limit, cooldown or switch the operator tunes per asset | [parameters.md](parameters.md) | `parameters`, `defaults.parameters`, `ui_schemas.parameters` | app | yes | yes |
| app-wide settings an operator edits (endpoints, intervals) | [configuration.md](configuration.md) | `defaults.configuration`, `ui_schemas.configuration` | all | yes | yes |
| a fact about the asset or its type (location, rated capacity) | [asset-properties.md](asset-properties.md) | none | app, importer, exporter | yes | yes |
| **Time and aggregation** | | | | | |
| run every N seconds, at a time of day, or for the life of the app | [timers-schedules-tasks.md](timers-schedules-tasks.md) | none | app, importer, exporter | yes | yes |
| an aggregate over time or the last N points (tumbling, hopping, rolling) | [windows.md](windows.md) | `api_permissions` (pre-fill) | app | — | — |
| a decision over 2+ inputs: one output, fresh, on change, with cooldown | [publish-guard.md](publish-guard.md) | `parameters` (`max_input_age_seconds`, `action_cooldown_seconds`) | app | yes | yes |
| a value above a limit for N minutes (sustained, persists, ignore spikes) | [sustained-condition.md](sustained-condition.md) | `data_streams`, `parameters` | app | yes | yes |
| **What the app raises on the platform** | | | | | |
| propose a setpoint or an action for an operator to accept or reject | [recommendations.md](recommendations.md) | `recommendations.outputs` | app | yes | yes |
| the data behind a recommendation (text, chart, data explorer) | [evidences.md](evidences.md) | none | app | yes | yes |
| apply a setpoint, or receive commands for a stream the app owns | [control-changes.md](control-changes.md) | `control_changes` | app (importers: `importer_io` `control: true`) | yes | yes |
| a work order, ticket, email or device command (raise, track, execute) | [custom-actions.md](custom-actions.md) | `custom_actions`, `ui_schemas.custom_actions` | app, importer, exporter | yes | yes |
| mark an episode on an asset (an insight, the `data_tags` section) | [insights.md](insights.md) | `data_tags` | app | yes | yes |
| score how trustworthy the data is, per sample and per asset | [data-quality.md](data-quality.md) | `data_quality` | app, importer, exporter | yes | yes |
| **Platform access and operations** | | | | | |
| history or platform records through `app.api` (a 7-day baseline) | [api-permissions.md](api-permissions.md) | `api_permissions` | all | — | — |
| keep state across restarts and redeploys, or share it with other workloads (a last reading, a cursor, a counter) | [store.md](store.md) | none | all | yes | yes |
| restart on hang, readiness, replicas or failover (opt-in) | [health-ha.md](health-ha.md) | `defaults.system` | all (`kelvin.health` / `kelvin.ha` code: not docker) | yes | yes |

### App types

| Type | Use for | Declares IO with | Accepts besides the header, `flags`, `ui_schemas`, `defaults`, `api_permissions` |
| --- | --- | --- | --- |
| `app` | logic over platform data: alerts, KPIs, recommendations, control | `data_streams`, `control_changes` | `parameters`, `recommendations`, `data_tags`, `custom_actions`, `data_quality` |
| `process` | logic over the connected assets of one Process | `data_streams`, `control_changes` at the root (the Process) and in each `process.nodes[]` (its assets) | `process`, and at the root or in a node `parameters`, `recommendations`, `data_tags`, `custom_actions`, `data_quality` |
| `importer` | bring external data in | one `importer_io` profile, mapped by the operator | `custom_actions`, `data_quality` |
| `exporter` | send platform data out | one `exporter_io` profile, mapped by the operator | `custom_actions`, `data_quality` |
| `docker` | a container that needs no platform data | none | nothing else |

Only `app` and `process` have per-asset `parameters`; the other types use `defaults.configuration`. The pages typed `app` describe a section as a SmartApp declares it; a process app declares the same section in a node (or at the root, for the Process itself) and reads it the same way: [process.md](process.md).

## Rules every page relies on

- **Names.** Names the user or a platform catalog gives are used verbatim; `snake_case` streams and `kebab-case` app names only for invented names; placeholders like `pump-001` only in tests.
- **Declare before you publish.** Everything the code uses (streams, parameters, recommendation and action types, insights) is in `app.yaml`, and the tests build their manifest from it; `kelvin app validate` checks `app.yaml` and the files it names, not the code: run it after every change to them, nothing runs it for you. The test harness warns about a publish on an undeclared stream and nothing checks it in production: a test run with that warning has a name to fix. Check the other names the code uses (inputs, parameters, types) against `app.yaml`.
- **One output per decision.** Values arrive one message at a time: an app reading 2+ streams caches the latest per asset and evaluates through the publish guard; publish on change, never per message.
- **Three different things.** A parameter is per asset and tunable; configuration is app-wide (re-read on an update, logged, never a restart); a property is a platform fact, never redeclared.
- **Log the decision.** Every publish and every skip logs the asset, inputs and reason.
- **Defaults over questions.** A missing detail takes the page's default, said in the final reply; never ask.
- **Test assets.** Tests add every asset they publish to to the manifest.

### Python SDK

- **Unknown assets.** Data for an asset not in the manifest is dropped before any handler, with one `unknown asset` warning per asset; tests `add_asset` every asset they publish to.
- **Dependencies.** Bare `kelvin-python-sdk`, pinned by `uv.lock`; `[ai]` only for windows, pre-fill or `to_df`; test dependencies in the `dev` group.
- **Before connect.** `app.assets`, `app.inputs`, `app.outputs`, `app.app_configuration` and `app.publish` raise `RuntimeError` before connect: use them in handlers and callbacks, never at import time.
- **Module state.** Plain module variables, looked up on the module at each call, no reset function; tests replace each with `monkeypatch.setattr(main, "_name", {})` in an autouse fixture; `ManifestBuilder.from_app_yaml` builds their manifest.
- **Decorators.** `@app.stream`, `@app.timer`, `@app.schedule`, `@app.task` and the `@app.on_*` callbacks; never a hand-written read loop in a SmartApp (importers own their loop). Configuration updates arrive in `on_app_configuration`: re-read into module state.
- **Start order.** Read loop, first manifest, `@app.on_connect` (awaited; an exception there ends the app), then every stream, window, timer, schedule and task as its own asyncio task; data arriving during `on_connect` reaches only `@app.on_asset_input`.
- **Failures.** A lost connection is retried silently (backoff 1 to 60 s, no callback). An exception in a stream, timer, schedule or callback is logged and the next message or tick runs; one escaping an `@app.task` ends that task for good: catch per iteration inside the task.
- **Sync handlers.** A plain `def` handler or callback runs in a worker thread and cannot `await`: prefer `async def`; from a `def`, publish with `asyncio.run_coroutine_threadsafe(app.publish(msg), app.loop)`.
- **Timestamps.** `Message.timestamp` defaults to the wall clock, not `app.clock` nor the input's time: set `timestamp=msg.timestamp` on an output that describes a reading, the window end on an aggregate.
- **Queues.** `app.stream_filter(...)` and the window factories register a queue per call, alive until disconnect: create once inside the `@app.task` that iterates it, never per tick or message.

### Java SDK

- **Unknown assets.** Data for an asset not in the manifest is logged once per asset (`Message for unknown asset`) and still delivered; tests `addAsset` every asset they publish to.
- **Dependencies.** `ai.kelvin:kelvin-sdk` in `pom.xml`; `kelvin-sdk-testing` (the same version) and JUnit in test scope.
- **The builder.** `Main(KelvinApp.Builder)` registers every callback, handler, task, timer and schedule, then `build()`: the app is immutable after it (a typed callback once, `onData(filter, handler)` any number). What else the code needs (a `Clock`, a `Health`) is a constructor parameter.
- **Before connect.** `app.configuration()` and `app.publish` throw `IllegalStateException` before `connect()` returns: use them in callbacks and bodies, never in the constructor.
- **State.** Instance fields of `Main`, never statics: each test builds a new `Main`, on `ManifestBuilder.fromAppYaml`.
- **Threads.** Callbacks run on one thread in arrival order; each task, timer and schedule on its own thread, at the same time: share state through a concurrent collection, a `volatile` field or a lock. `publish` is thread-safe.
- **Start order.** `onConnect` (the first manifest: read `app.configuration()` there), then the tasks, timers and schedules start; `onConfiguration` runs for a later manifest that changes anything, never for the first or one resent unchanged.
- **Failures.** A callback that throws is logged and the next message runs; a task body that returns or throws ends the task; a timer body that throws is logged and fires again; a lost connection is retried for ever, `publish` returning `false` meanwhile.
- **Time.** The app has no clock: `clock.now()` and `clock.sleep(...)` on the `Clock` passed to `Main`, virtual under the harness. `NumberData.of(...)` stamps the wall clock, and so does a builder's `expiresIn`: stamp an output with `Message.Envelope.at(reading.timestamp())`.
- **Queues.** 1 024 messages per queue: a slow handler slows the bus. Read a stream (`app.stream(filter)`) in a task, never in a callback.
- **Nullness.** Lookups return `Optional`; a getter returns `null` only where the SDK marks it `@Nullable`.

### C# SDK

- **Unknown assets.** Data for an asset not in the manifest is logged once per asset (`Message for unknown asset`) and still delivered; tests `AddAsset` every asset they publish to.
- **Dependencies.** `Kelvin.Sdk` in `src/App/App.csproj`; `Kelvin.Sdk.Testing` (the same version, `KelvinSdkVersion` in `Directory.Build.props`) and xUnit in `tests/App.Tests/App.Tests.csproj` only.
- **Registration.** `App.Configure(KelvinApp app)` registers every handler (`app.On…`, as many as needed, run in registration order), task, timer, schedule and stream before the app starts; later is `InvalidOperationException`. `Program.cs` calls it with a logger, the tests with the harness's app.
- **Before the first manifest.** `app.Configuration` and `app.PublishAsync` throw `InvalidOperationException` until it arrives (`OnConnect` may publish): use them in handlers and bodies, never in `Configure`.
- **State.** Locals in `Configure` that the handlers capture, never statics: each test configures a new app, on `ManifestBuilder.FromAppYaml`.
- **Concurrency.** Handlers are `Func<…, CancellationToken, Task>` run one at a time in arrival order, each awaited before the next; task, timer and schedule bodies run beside them: share state through a concurrent collection or a lock. `PublishAsync` is safe from anywhere.
- **Start order.** `OnConnect` (the first manifest: read `app.Configuration` there), then the tasks, timers and schedules start; `OnConfiguration` runs for a later manifest that changes anything, never for the first or one resent unchanged.
- **Failures.** A handler that throws is logged, `OnError` runs and the next message runs; a task body that returns or throws ends the task; a timer or schedule body that throws is logged and fires again; a lost connection is retried for ever, `PublishAsync` returning `false` meanwhile.
- **Time.** `app.TimeProvider` (virtual under the harness): `Task.Delay(d, app.TimeProvider, ct)`, `app.TimeProvider.GetUtcNow()`. A message without a `Timestamp` is stamped from it at publish: set `Timestamp = reading.Timestamp` on an output that describes a reading.
- **Queues.** 1 024 messages per queue (`KelvinAppOptions`): a slow handler slows the bus. Read a stream (`app.OpenStream(filter)`) in a task, never in a handler.
- **Nullness.** Nullable reference types: a lookup is `TryGetValue` or returns `null` (`Configuration.GetDouble(path)` is a `double?`).
- **Harness warnings.** `dotnet test` shows a test's output only when it fails, so the undeclared-output warning stays hidden on a green run: one test asserts `harness.UndeclaredOutputs` empty, which fails on a misspelled output (`csharp/testing.md`).

### KRN

Resources are typed KRNs, compared by value and usable as map keys: `krn:asset:<asset>`, `krn:ad:<asset>/<stream>` (a stream of an asset), `krn:ap:<asset>/<parameter>`, `krn:dqasset:<metric>:<asset>`, `krn:dqad:<metric>:<asset>/<stream>`; in a process app also `krn:process:<process>` and `krn:pd:<process>/<stream>` (a stream of the Process; Python `KRNProcess(process)`, `KRNProcessDataStream(process, data_stream)`), `krn:dqprocess:<metric>:<process>` and `krn:dqpd:<metric>:<process>/<stream>` (`KRNProcessDataQuality(process, data_quality)`, `KRNProcessDataStreamDataQuality(process, data_stream, data_quality)`). Python: the `kelvin.krn` classes `KRNAsset(asset)`, `KRNAssetDataStream(asset, data_stream)`, `KRNAssetParameter(asset, parameter)`, `KRNAssetDataQuality(asset, data_quality)`, `KRNAssetDataStreamDataQuality(asset, data_stream, data_quality)`; `str(krn)` serializes, `KRN.from_string(s)` parses into the subclass. Java: the `ai.kelvin.sdk.krn.Krn` factories `Krn.asset(asset)`, `Krn.assetDatastream(asset, datastream)`, `Krn.assetParameter(asset, parameter)`, `Krn.assetDataQuality(asset, metric)`, `Krn.assetDatastreamDataQuality(asset, datastream, metric)` check the names and give records (`Krn.AssetDatastream` has `asset()` and `datastream()`); `krn.value()` serializes, `Krn.parse(s)` parses into the record. C#: the `Kelvin.Sdk` records `new AssetKrn(asset)`, `new AssetDatastreamKrn(asset, datastream)` (`Asset`, `Datastream`, `WithDatastream(name)`), `new AssetParameterKrn(asset, parameter)`, `new AssetDataQualityKrn(asset, dataQuality)`, `new AssetDatastreamDataQualityKrn(asset, datastream, dataQuality)` check the names; `krn.ToString()` serializes, `Krn.Parse(s)` parses into the record (`AssetDatastreamKrn.Parse(s)` into that kind, `FormatException` otherwise). Every other Python kind (apps, workloads, recommendations, users), validation and comparison: [references/krn.md](references/krn.md).
