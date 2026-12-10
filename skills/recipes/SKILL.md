---
name: recipes
description: "Use when building, creating, scaffolding or changing a Kelvin app (SmartApp, importer or exporter) with the Kelvin Python, Java or C# (.NET) SDK: app.yaml, ui_schemas, main.py, tests/test_main.py. Start here, also to add an alarm, a handler, an output or tests to an app that already exists in the current directory (any layout); it supersedes the kelvin-sdk-app, kelvin-sdk-testing and kelvin-sdk skills an app may carry in its own .claude/skills or .skills (older copies). Complete, CI-tested apps to lay down and edit instead of writing from the docs: threshold alert, sustained-condition alert (above a limit for N minutes), rolling average, tumbling window, recommendation with control change, scheduled report, hourly comparison with a 7-day baseline from the API, control change handler, REST importer, API poller configured at runtime (interval, URL), HTTP batch exporter, multi-input decision with the publish guard, data quality score, work order (custom action) with its report, insight (data tag) per episode."
---

# Kelvin recipes: lay down, rename, edit

Every directory next to this file with a `RECIPE.md` is a tested Kelvin app (`app.yaml`, `main.py`,
`ui_schemas/`, `tests/`), one per runtime shape; `scaffold/` holds the project files they share
(`Dockerfile`, `.dockerignore`, `.python-version`, `pyproject.toml`), the same ones
`kelvin app create` writes; `java/` and `csharp/` hold three of them in Java and in C#. Some feature pages are whole apps too (their Declare, Code and
Test blocks), and the same script lays them down. **Never write `main.py` or the tests from a blank
file: lay the closest app down and edit it.** One agent does the whole app; there is nothing to plan or hand off. **An app that already exists** (the directory holds an
`app.yaml`): skip the table and the lay-down and follow [../features/existing-apps.md](../features/existing-apps.md)
(the layout, where the handler goes, the tests to add, how to run them without touching the layout).
Step 1 is then one call that prints that page and the page of each feature being added, cut to fit the
tool output (`--print` alone lays nothing down); read both before writing:

```bash
python3 "<skill dir>/scripts/lay_down.py" --print existing-apps <feature page>
```

Pages: app-io, parameters, configuration, asset-properties, timers-schedules-tasks, windows, publish-guard, recommendations, evidences, control-changes, custom-actions, insights, data-quality, api-permissions, sustained-condition, importer-io, exporter-io, health-ha, store, testing, runtime-behaviour, app-yaml. A page's
code, test and SDK rules are in `../features/python/<page>.md`, `../features/java/<page>.md` and
`../features/csharp/<page>.md`; `--print` and `--page` print the page with the file of the app's language (Java when
the current directory holds a `pom.xml`, C# when it holds a `*.slnx`, or with `--lang java` or `--lang csharp`). An app's own skills and instructions (`.skills/`, `.claude/skills/`,
`AGENTS.md`, `CLAUDE.md`) are the user's: follow them. Only the `kelvin-sdk`, `kelvin-sdk-app`, `kelvin-sdk-importer`
and `kelvin-sdk-testing` skills there are an older copy of this documentation, written by an older `kelvin` CLI: where
the two disagree, this documentation wins.

**The `kelvin` CLI** is 9.9.0b1 or newer: where `kelvin` is missing or answers `No such command` or `No such option`,
install it with `uv tool install "kelvin-sdk>=9.9.0b1"` (it upgrades an older one) and run the command again.

**Which language.** A `pom.xml` means Java; a `*.slnx` means C# (or a `*.sln`, or a `*.csproj` under `src/`; a solution beside a `main.py` and no
`src/**/*.csproj` is a Python app's);
`main.py`, `pyproject.toml` or `requirements.txt` mean Python; a new app is Python unless the request names Java or C#
(.NET). A Java app takes a row whose Language says Java, as [Java apps](#java-apps) says; a C# app one that says C#,
as [C# apps](#c-apps) says.

## Pick the recipe

Take the closest one even when it covers only part of the request; [two shapes](#two-shapes) says which
to start from when the app needs two. Choose from this table alone: step 1 prints the app, so
do not read it first. Placeholders are the names to pass as `--rename` when the request names them
differently (names the user gives are identifiers, used verbatim); in Java a handler is camelCase
(`check_temperature` is `checkTemperature`), in C# PascalCase (`CheckTemperature`).

| The app should... | Start from | Language | Placeholders | Then |
| --- | --- | --- | --- | --- |
| flag a value that crosses a limit (per asset) | `threshold-alert` | Python, Java, C# | `temperature`, `temperature_alert`, `alert_message`, `max_temperature`, `temperature_hysteresis`, `check_temperature`, `pump-001` | |
| flag a value that stays past a limit for a duration ("above X for 15 minutes") | `sustained-condition` | Python, Java, C# | `temperature`, `temperature_alert`, `alert_message`, `max_temperature`, `temperature_hysteresis`, `temperature_hold_seconds`, `track_temperature`, `check_hold`, `pump-001` | a feature page: its blocks are the app. With a work order or a setpoint at the end of the hold: add `--page custom-actions` or lift the `Recommendation` from `recommendation-control-change`, published where `check_hold` publishes `True` |
| derive a value from the last N readings (moving average, slope) | `threshold-alert` | Python, Java, C# | `temperature`, `temperature_alert`, `alert_message`, `max_temperature`, `temperature_hysteresis`, `check_temperature`, `pump-001` | add `--page app-io`: replace the handler with the page's `average_flow` (a `deque`, no pandas) and its outputs |
| compute statistics per fixed time window | `tumbling-window-stats` | Python | `pressure`, `pressure_mean`, `pressure_max`, `window_seconds`, `window_stats`, `publish_stats`, `comp-01` | |
| propose or apply a setpoint, operator approval or closed loop (relative to the current setpoint, read back) | `recommendation-control-change` | Python, Java, C# | `motor_speed`, `speed_setpoint`, `max_speed`, `speed_reduction_percent`, `speed_hysteresis`, `speed_reduction`, `check_speed`, `track_setpoint`, `motor-01` | |
| run at a fixed time of day, or report over stored history | `scheduled-report` | Python | `daily_report`, `daily_mean_flow`, `source_stream`, `well-01` | |
| compare each hour with the same hour on past days (baseline from history), flag a drop | `api-permissions` | Python | `production_rate`, `production_drop_alert`, `production_drop_message`, `min_baseline_fraction`, `compare_with_baseline`, `well-01` | a feature page: its blocks are the app |
| receive setpoints or commands from the platform and apply them | `control-change-handler` | Python, Java, C# | `valve_setpoint`, `valve_position`, `min_setpoint`, `max_setpoint`, `valve-01` | |
| poll an external API for each asset on an interval and URL set in the app configuration (an admin changes them at runtime) | `config-driven-poller` | Python | `api_url`, `poll_interval_seconds`, `request_timeout_seconds`, `ambient_temperature`, `poll_loop`, `site-01` | |
| bring external data (REST, HTTP) into Kelvin | `rest-poll-importer` | Python | none: the operator maps the streams at deploy | |
| send Kelvin data out (HTTP API, lake, historian) | `http-batch-exporter` | Python | none: the operator maps the streams at deploy | |
| decide over 2+ measurements, one decision per asset | `multi-input-decision` | Python | `pump_running`, `flow_rate`, `dry_run_alert`, `min_flow_rate`, `cache_input`, `evaluate`, `pump-01` | |
| publish data quality scores, or consume the platform's quality metrics | `data-quality` | Python | `temperature`, `temperature_confidence`, `asset_confidence`, `max_temperature`, `score_temperature`, `watch_stale_flags`, `pump-001` | a feature page: its blocks are the app |
| create a work order or ticket and record how it ended; execute actions sent to the app | `custom-actions` | Python, Java, C# | `vibration`, `work_order_status`, `max_vibration`, `work_order`, `restart_pump`, `check_vibration`, `on_work_order_report`, `execute_action`, `pump-01` | a feature page: its blocks are the app. "Stays above X for N minutes, then a work order": start from `sustained-condition` and lift `_work_order`, `_pending`, `_publish_status` and `on_work_order_report` from this page, raised where `check_hold` publishes `True`; the flag outputs (`temperature_alert`, `alert_message`) go away unless the request wants a flag as well, and the `restart_pump` side goes away when nothing is sent to the app |
| mark an episode (insight, data tag) from its start to its end; skip it during maintenance | `insights` | Python, Java, C# | `temperature`, `overheat`, `maintenance`, `max_temperature`, `temperature_hysteresis`, `detect_overheat`, `pump-001` | a feature page: its blocks are the app |

## Build

Time goes into the text you write, not the text you read: an unchanged line costs nothing, a re-typed
file costs seconds per kilobyte, and every tool call costs a few seconds. So: one call to lay down,
rename and print; one call to write what changes; one call to check.

1. **Lay it down, rename, print** (one shell call). `<skill dir>` is this skill's base directory; the
   first argument is the Start column (a recipe directory or a feature page, the script tells them
   apart). The name is kebab-case unless the user named the app; `--dir .` when the user asked for the
   current directory (default `./<name>`); one `--rename` per placeholder the request names
   differently; `--page` for a feature page the request needs (the `features` skill lists them):

   ```bash
   python3 "<skill dir>/scripts/lay_down.py" <recipe> --name <app-name> --title "<Title>" \
     --description "<one line, up to 256 characters>" \
     --rename temperature=motor_temperature --rename temperature_alert=overheating \
     --page <feature page>
   ```

   It copies the scaffold and the recipe (or the page's blocks), writes `pyproject.toml` with the
   dependencies, renames whole words across `app.yaml`, `main.py`, `ui_schemas/` and `tests/` (file
   names included), sets the `app.yaml` header, runs `uv sync`, and prints the notes, every app file and
   the pages asked for, within the tool-output limit (a page that does not fit is cut, app.yaml and Code
   first, and its first line names what it left out; `--print <page>` later prints it whole). It refuses a directory that already holds an
   `app.yaml`: for an existing app skip this step and follow
   [../features/existing-apps.md](../features/existing-apps.md).
2. **Write what changes, in one call.** One write per file the request changes (the file tool, or
   one `cat > <file> <<'EOF'` heredoc per file in a single shell call), in the order `app.yaml`,
   `ui_schemas/`, `main.py`, `tests/test_main.py`. A file the request does not change stays as laid
   down: do not re-type it. Keep the structure: module state in plain module variables (the tests
   replace them with `monkeypatch`), per-asset parameters via `.parameters.get(name, default)`,
   `logger` calls with the asset, the `app.run()` guard.
3. **Tests.** The copied tests are already renamed: keep them, adjust the assertions your change
   affects, and add one test per behaviour the request names. Go through this list before running them:
   - every handler and every output type has a test;
   - both sides of every limit, and the exact limit (`>` against `>=`);
   - two assets at once when the app keeps per-asset state (one in the condition, one not);
   - every guard (complete, fresh, edge, cooldown) tested one input at a time;
   - every builder field the app sets (expiration, auto-accept, evidences) asserted.
   `--print testing` prints the checklist and the harness (`../features/python/testing.md`) when a pattern is missing.
4. **Check**, in the same call as the writes when you can:
   `uv run -q pytest -q && kelvin app validate --app-dir . --offline --json`. Run validate again after any
   later change to `app.yaml`, `ui_schemas/` or `pyproject.toml`. Done means the tests pass and validate reports
   no errors.
5. **Reply in at most six lines:** what the app does, the defaults you assumed, the test count, that
   validate is clean. No file listing, no code.

## Java apps

A Java app (`type: app` only) is built as Build says, from a row whose Language says Java, on the Java scaffold
(the project files `kelvin app create <name> --lang java` writes: `pom.xml`, the Maven wrapper, the Dockerfile):
the Java recipes `threshold-alert`, `control-change-handler` and `recommendation-control-change` (`java/<recipe>/`: the
Python recipe's app in Java) bring `src/main/java/kelvin/app/Main.java` and `src/test/java/kelvin/app/MainTest.java`, a
page its `class Main` and `class MainTest` blocks as those two files.

1. **Lay it down, rename, print** (one shell call; it also compiles the app, `./mvnw -B -q -DskipTests compile`,
   with a JDK 21 or newer, the wrapper downloading Maven on first use):

   ```bash
   python3 "<skill dir>/scripts/lay_down.py" <recipe or page> --lang java --name <app-name> --title "<Title>" \
     --description "<one line, up to 256 characters>" --rename temperature=motor_temperature
   ```

   No Java row close: the closest page with a Java file. Every N seconds or at a time of day:
   `timers-schedules-tasks`; a decision over 2+ inputs: `publish-guard`; app-wide settings: `configuration`; a
   setpoint sent without approval: `control-changes`; probes or replicas: `health-ha`.
2. **Write what changes** in one call: `app.yaml`, `ui_schemas/`, `Main.java`, `MainTest.java`; keep the
   `Main(KelvinApp.Builder)` constructor, state in instance fields, the package `kelvin.app`.
3. **Tests**: the checklist of step 3 above, in `MainTest`.
4. **Check**: `./mvnw -B -q test && kelvin app validate --app-dir . --offline --json`. Done means the tests pass
   and validate reports no errors.
5. **Reply** as step 5 above. A feature with no Java file (windows, API reads, data quality, importers,
   exporters, the key-value store): say the Java SDK lacks it and offer the Python recipe that covers it. State
   that only has to outlive restarts (a counter, a last value) is a file on a `persistent` volume
   ([../features/app-yaml.md](../features/app-yaml.md)).

## C# apps

A C# app (`type: app` only) is built as Build says, from a row whose Language says C#, on the C# scaffold (the
project files `kelvin app create <name> --lang csharp` writes: `App.slnx`, `Directory.Build.props`, `global.json`,
`src/App/App.csproj`, `src/App/Program.cs`, `tests/App.Tests/App.Tests.csproj`, the Dockerfile): the C# recipes
`threshold-alert`, `control-change-handler` and `recommendation-control-change` (`csharp/<recipe>/`: the Python
recipe's app in C#) bring `src/App/App.cs` and `tests/App.Tests/AppTests.cs`, a page its `class App` and
`class AppTests` blocks as those two files.

1. **Lay it down, rename, print** (one shell call; it also builds the app, `dotnet build -v q`, with a .NET 10 SDK):

   ```bash
   python3 "<skill dir>/scripts/lay_down.py" <recipe or page> --lang csharp --name <app-name> --title "<Title>" \
     --description "<one line, up to 256 characters>" --rename temperature=motor_temperature
   ```

   No C# row close: the closest page with a C# file, as for Java above.
2. **Write what changes** in one call: `app.yaml`, `ui_schemas/`, `App.cs`, `AppTests.cs`; keep
   `App.Configure(KelvinApp)` and its `ILogger` overload (`Program.cs` calls it), state in locals the handlers
   capture, the namespace `Kelvin.App`.
3. **Tests**: the checklist of step 3 above, in `AppTests`.
4. **Check**: `dotnet test && kelvin app validate --app-dir . --offline --json`. Done means the tests pass and
   validate reports no errors.
5. **Reply** as step 5 above. A feature with no C# file: say the C# SDK lacks it and offer the Python recipe that
   covers it. State that only has to outlive restarts (a counter, a last value) is a file on a `persistent` volume
   ([../features/app-yaml.md](../features/app-yaml.md)).

## When the recipe lacks a feature

Pass `--page <feature>` in step 1 (or open the page under `../features/` together with its
`../features/python/<page>.md`; the `features` skill lists them): each page has the `app.yaml` declaration and
the `ui_schemas` key, its `python/` file the code with its decorator and the test, and all four must agree. For a second shape, lift the handler and its `TestXxx` class from the
other recipe or page (the table below says which). `features/references/` (health probes, HA, KRN kinds) only when a page points there.

### Two shapes

Start from the one that owns the outputs the user cares about, then lift the handler you need from the
second recipe or page, with its `TestXxx` class.

| Combination | Start from | Add from |
| --- | --- | --- |
| alert + recommend a setpoint | `recommendation-control-change` | `threshold-alert` (state-change gating) |
| windowed stats + alert on the aggregate | `tumbling-window-stats` | `threshold-alert` (compare inside the window loop) |
| receive setpoints + propose setpoints | `control-change-handler` | `recommendation-control-change` |
| periodic KPI + live derived value | `scheduled-report` | `app-io` page (`average_flow`) |
| multi-input rule that recommends a setpoint | `multi-input-decision` | `recommendation-control-change` (the `Recommendation`) |
| sustained excursion that recommends a setpoint | `sustained-condition` page | `recommendation-control-change` (the `Recommendation`, published in `check_hold`) |
| sustained excursion that creates a work order | `sustained-condition` page | `custom-actions` page (`_work_order`, `_pending`, the report handler, raised in `check_hold`) |
| polled external value + per-asset alert on it | `config-driven-poller` | `threshold-alert` (the per-asset limit and the flag, checked before publishing) |
| multi-input rule that creates a work order | `multi-input-decision` | `custom-actions` page (`_work_order`, `_pending`, the report handler) |
| work order an operator approves first | `recommendation-control-change` | `custom-actions` page (`actions=[...]`; correlate the report on `trace_id`) |
| live alert flag + an insight per episode | `threshold-alert` | `insights` page (`Episode`, the `Insight` at the close, `on_insight`) |

## Rules the recipes follow (keep them)

- `pyproject.toml` `dependencies` is bare `kelvin-python-sdk` plus the recipe's front matter (or the
  page's ```toml block); `[ai]` only for windows, `pre_fill` or `to_df`; `uv add` / `uv lock` after any
  change, never pip.
- Tests build the manifest with `ManifestBuilder.from_app_yaml(APP_YAML)`; never hand-copy IO lists.
- Every output published in `main.py` is declared in `app.yaml`; every parameter read with
  `.parameters.get(...)` is declared with a default.
- A setpoint change rides inside a `Recommendation` (with `expiration_delta`) unless the request says
  the app acts without approval.
- Virtual time only in tests: `run_until_idle(timeout=...)`, `advance_time(...)`; no real sleeps.
- No question to the user for a detail the recipe or a feature page has a default for: take the
  default and say so in the final reply. Names the user gives are identifiers, used verbatim.
