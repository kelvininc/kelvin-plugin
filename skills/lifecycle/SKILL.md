---
name: lifecycle
description: "Use when running a Kelvin app locally against simulated data, or building, uploading, deploying, updating or inspecting it on the Kelvin platform: kelvin app test simulator/csv, kelvin app build/upload, runtime.yaml (the workload's runtime manifest: assets, per-asset parameters, datastream mapping, configuration, cluster), kelvin workload deploy/update/show/logs. Covers SmartApps (Python, Java or C#), importers, exporters and docker apps, and many assets in one call. Deploy only when the request asks for it; never logs in for the user."
---

# Run, upload and deploy a Kelvin app

Writing the code is the `recipes` and `features` skills. This one is what happens after: a local run, an uploaded version, a workload on a cluster. **Deploy only when the request asks for it**; building the app and its tests is the default end of a task. Every platform step needs a session: check it with `kelvin auth status --json`, and when there is none, stop and ask the user to run `kelvin auth login <instance>` (never run it yourself, never ask for credentials).

**The `kelvin` CLI** is 9.9.0b1 or newer: where `kelvin` is missing or answers `No such command` or `No such option`, install it with `uv tool install "kelvin-sdk>=9.9.0b1"` (it upgrades an older one) and run the command again.

```
app version (kelvin app upload) ── workload (kelvin workload deploy -f app.yaml -r runtime.yaml) ── assets
                                     └── runs on a cluster (and optionally a node)
```

## Local run (no platform, no Docker)

Two terminals in the app directory: the simulator serves the app's inputs on `127.0.0.1:49167` (where `app.run()` connects by default), then the app runs as on the platform.

```bash
kelvin app test simulator --config app.yaml --period 1 --min 70 --max 90   # terminal 1: random values
uv run python main.py                                                      # terminal 2: the app
```

- The simulator builds the runtime manifest from `app.yaml`: assets `test-asset-1` to `test-asset-N` (`--asset-count`), parameters from `defaults.parameters` (override with `--asset-parameter name=value`), configuration from `defaults.configuration`, or the whole of a `config.yaml` in the current directory when there is one.
- A process app (`type: process`) runs on a Process instead: `kelvin app test simulator --process-file process.yaml` (the file lists every asset with its node and every relationship; the `features` skill's process page has it), or with no file the smallest Process that fits `app.yaml`, one asset per node named `<node>-1`. A Process that does not fit the nodes and relationships is refused with the reason; `--asset-count` does not apply.
- `kelvin app test csv --config app.yaml --csv data.csv` replays a CSV (`timestamp`, `asset_name`, one column per input; `--replay` loops it, `--ignore-timestamps --publish-interval 1` sets a fixed rate); `kelvin app test generator` runs a custom generator class.
- Watch the app's log lines; stop both with Ctrl-C. Unit tests (`uv run pytest`) remain the check that counts; the local run shows the app end to end.

## Java apps

- `kelvin app create <name> --lang java` writes a Maven app (`type: app`): `pom.xml`, the Maven wrapper, `src/main/java/kelvin/app/Main.java` and its test; the `recipes` and `features` skills say how to write it, `./mvnw -B test` runs its tests.
- Local run: the simulator above in terminal 1, then `./mvnw -B -q package -DskipTests && java -jar target/app/app.jar` in terminal 2 (a JDK 21 or newer); the app connects to `127.0.0.1:49167` like a Python one.
- `kelvin app build` runs the app's Dockerfile: a Maven stage (`eclipse-temurin:25-jdk`, the wrapper, `./mvnw -B -q package -DskipTests`, the downloads cached between builds on the machine) and a `jlink` runtime on a distroless base, about 68 MB. The JVM runs with `-XX:MaxRAMPercentage=75`: the heap follows the memory limit (`defaults.system.resources.limits.memory`). A library that needs a JDK module the `jlink` list lacks fails at start with `NoClassDefFoundError`: add the module to the list, or switch to the Dockerfile's commented `distroless/java25` stage.
- Bump `version` in `app.yaml` and `<version>` in `pom.xml` together before every upload (validate warns when they differ; the image is tagged with `app.yaml`'s). A stopped workload's JVM exits with 143 after closing the app in order: a clean stop, not a crash.

## C# apps

- `kelvin app create <name> --lang csharp` writes a .NET app (`type: app`): `App.slnx`, the app in `src/App/` (`App.cs`, `Program.cs`, `App.csproj`), its tests in `tests/App.Tests/`, `Directory.Build.props` (the SDK's version, `KelvinSdkVersion`); the `recipes` and `features` skills say how to write it, `dotnet test` runs its tests.
- Local run: the simulator above in terminal 1, then `dotnet run --project src/App` in terminal 2 (a .NET 10 SDK); the app connects to `127.0.0.1:49167` like a Python one.
- `kelvin app build` runs the app's Dockerfile: a `mcr.microsoft.com/dotnet/sdk:10.0` stage (`dotnet publish src/App`, the NuGet downloads cached between builds on the machine) and the chiseled `runtime:10.0-noble-chiseled` base (no shell, a non-root user), about 100 MB, with the time zone database copied in (a schedule in a zone needs it) and invariant globalization (the image has no ICU).
- Bump `version` in `app.yaml` and `<Version>` in `src/App/App.csproj` together before every upload (validate warns when they differ; the image is tagged with `app.yaml`'s). A stopped workload's app closes in order and exits with 0.

## The commands

| Step | Command | Notes |
| --- | --- | --- |
| Session | `kelvin auth status --json` | none: ask the user to log in |
| Check | `kelvin app validate --app-dir . --offline -r runtime.yaml --json`, then `kelvin app validate --app-dir . -r runtime.yaml --assets a,b --json` | `-r` checks `runtime.yaml` against the schema and `app.yaml` as the deploy does (offline; run it again after each change to a runtime manifest, `app.yaml`, a UI schema or the dependency file: nothing runs it for you); `--assets` checks on the platform, in one request, the assets, the datastream each IO maps to on them (through `map_to` with `-r`) and the recommendation types |
| Build | `kelvin app build` | Docker image only, nothing uploaded; the CLI runs Docker and nothing else, the Dockerfile installs the dependencies (uv scaffold: a stale `uv.lock` fails the build, run `uv lock`; without one it builds unpinned, with a warning); `--multiarch amd64,arm64` for ARM edges |
| Upload | `kelvin app upload --json` | builds, pushes and registers the version; needs Docker |
| Deploy | `kelvin workload deploy -f app.yaml -r runtime.yaml --json` | `-r` is required for every app this SDK builds; `-c`, `-n`, `-t` override cluster, name, title |
| Inspect | `kelvin workload show <name> --json`, `kelvin workload logs <name> -n 200` | `status.state`, the effective runtime; `-f` follows the logs |
| Change | `kelvin workload update <name> -f app.yaml -r runtime.yaml` | new version or new runtime: a redeploy, the app restarts (a configuration edit without a restart: [Updating a workload](#updating-a-workload)) |
| Stop | `kelvin workload stop <name>`, `start`, `undeploy` | `undeploy` deletes the workload |

- A version can be uploaded once: bump `version` in `app.yaml` (and `pyproject.toml`, then `uv lock`: the lock records it; or `pom.xml` in a Java app, `src/App/App.csproj` in a C# one) before every upload. `kelvin app upload --yes` also copies a local `config.yaml` into the version's default configuration; without `--yes`, `--json` declines that prompt.
- `kelvin workload deploy` fills `app_name` and `app_version` from `app.yaml` when `runtime.yaml` does not set them. It has no confirmation: what you run is deployed.
- Clusters: the CLI has no cluster list; take the cluster from the user, or from `kelvin workload list --json` (the clusters other workloads run on).

## runtime.yaml

The body of the workload create request; the platform checks it against the uploaded app version. Always set `name`, `title` and `cluster_name`. `defaults.deployment` in `app.yaml` is what a deploy uses when it sets nothing: `cluster_name`, `node_name` and `deployment_type` here win over it, and its `max_resources` and `target` have no key here (this workload serves exactly the assets under `runtime.resources`).

```yaml
name: pump-guard                  # workload name: lowercase, digits, dashes, at most 32 characters
title: Pump guard                 # display title
cluster_name: edge-cluster-1
node_name: edge-node-1            # optional: pin to one node
runtime:
  configuration: {}               # replaces defaults.configuration; the app reads app.app_configuration
  resources:                      # one entry per asset the workload serves
    - resource: krn:asset:pump-01
      parameters: {max_temperature: 85.0}   # scalars only: the SDK rejects lists
      datastreams: {}             # none on any asset: same names; else every IO on every asset (below)
      recommendations:            # every type in recommendations.outputs, on every asset: the deploy fails without it
        speed_reduction: {way: output}
      data_tags:                  # every insight name in data_tags, on every asset, with its way: the deploy fails without it
        overheat: {way: output}   # data_tags.outputs: output; data_tags.inputs: input
  custom_actions: []              # [{type: <action type>, way: input-ca | output-ca}]
system: {}                        # same keys as defaults.system in app.yaml
deployment_type: standard         # standard | staged+instant-apply | staged-only
```

| `runtime.yaml` key | What the app sees |
| --- | --- |
| `runtime.resources[].resource: krn:asset:<name>` | an entry in `app.assets` |
| `resources[].parameters` | `app.assets[<asset>].parameters` (missing ones fall back to `defaults.parameters`) |
| `resources[].datastreams.<platform name>` | `app.assets[<asset>].datastreams[<map_to or platform name>]`, with its `configuration` |
| `resources[].recommendations.<type>: {way: output}` | nothing the code reads: it binds the recommendation type to the asset; one entry per type in `recommendations.outputs`, on every asset |
| `resources[].data_tags.<name>: {way: output}` or `{way: input}` | nothing the code reads: it binds the insight name to the asset; one entry per name in `data_tags.outputs` (`output`) and `data_tags.inputs` (`input`), on every asset |
| `resources[].data_quality.<name>` | the data quality metric on that asset: one entry per name in `data_quality.outputs` (`way: output`) and `data_quality.inputs` (`way: input`), on every asset; `datastreams` keyed by the platform name for `type: asset-datastream` |
| `runtime.configuration` | `app.app_configuration` |
| `runtime.custom_actions` | the custom action types the workload sends (`output-ca`) or receives (`input-ca`) |

A datastream entry is keyed by the **platform datastream name**: `{map_to, way, storage, configuration, dynamic_io_type_name}`. `map_to` is the app's IO name; leave it out when the names are equal. `storage` is `node-and-cloud`, `node` or `none`. `way` is seen from the app:

| App type | Declared as | `way` | Also set |
| --- | --- | --- | --- |
| app | `data_streams.inputs` / `outputs` | `input` / `output` | |
| app | `control_changes.inputs` (receives setpoints) | `input-cc` (`input-cc+output` when it also publishes the stream) | |
| app | `control_changes.outputs` (writes setpoints) | `output-cc` (`input+output-cc` when it also reads the stream) | |
| importer | its `importer_io` profile | `output` (`input-cc+output` with `control: true`) | `dynamic_io_type_name: <profile>`, `configuration: <the io form>` |
| exporter | its `exporter_io` profile | `input` | `dynamic_io_type_name: <profile>`, `configuration: <the io form>` |
| docker | none | none | no `resources`; `system` for ports and volumes |

A SmartApp whose IO names are the platform datastream names needs no `datastreams` block on any asset: the platform maps each IO to the datastream of its name. Once one asset lists datastreams, it maps nothing by default: every asset lists every input and output, with the `way` of the table (an entry without `way` is `output`). Importers and exporters always list their streams: the operator's mapping is the deployment. Complete examples, each checked against the schema and the API model: [examples/runtime-smartapp.yaml](examples/runtime-smartapp.yaml), [examples/runtime-importer.yaml](examples/runtime-importer.yaml), [examples/runtime-exporter.yaml](examples/runtime-exporter.yaml), [examples/runtime-docker.yaml](examples/runtime-docker.yaml), and an app with custom actions, a configuration and no data streams, [examples/runtime-custom-actions.yaml](examples/runtime-custom-actions.yaml).

## Many assets: one call, never a loop

Every `kelvin` process costs about a second and 90 MB before it reaches the network; one per asset across hundreds of assets hangs the machine.

- Get the assets in one call: `kelvin asset list --asset-type beam_pump --json` (or `-n a -n b` for named ones), and write every asset into `runtime.resources` from that one output.
- Check them all with one `kelvin app validate -r runtime.yaml --assets <all names, comma-separated> --json`.
- Never run `kelvin` in a shell loop, with `xargs`, or as one call per asset. Above about 20 assets, report counts and the first few names.
- Per-asset parameters that differ go in `runtime.yaml`; the operator can also change them later in the UI.

## Updating a workload

- `kelvin workload update` replaces what you send: a `runtime` replaces the stored runtime as a whole, so send the complete file, not a delta. `custom_actions` cannot change in an update: undeploy and deploy again.
- `kelvin workload update` redeploys: the app restarts in a new pod and its in-memory state (counters, caches, open episodes) starts over, even when only `runtime.configuration` changed.
- Without a restart, with `flags.enable_runtime_update.configuration: true` in `app.yaml`: the configuration edited in the UI, or patched alone with `POST /api/v4/apps/workloads/<name>/patch` and the body `{"runtime": {"configuration": {...}}}` (the whole dictionary; the other keys keep their values; the CLI has no command for it), reaches the running app within seconds as a new manifest (`on_app_configuration`), and so does a per-asset parameter edit in the UI (`on_asset_change`). A connector that reads its map once at start needs `kelvin workload stop` then `start`.
- A new app version: upload it, then `update` (with `-f app.yaml`, `app_version` follows it).

## Rules that cost a deploy when missed

- `kelvin workload deploy` sends unknown keys through: a typo (`parameter:`, `datastream:`) is not an error and the app runs on defaults. `kelvin app validate -r runtime.yaml` catches it, and also a stream mapped to IO the app does not declare or with another `way` than `app.yaml` gives it, an IO left unmapped on an asset, a recommendation type an asset does not assign, an undeclared or mistyped parameter, an unknown `dynamic_io_type_name` and an undeclared custom action type: run it before every deploy. It does not check the `data_tags` binding (below).
- Never point two platform datastreams at the same `map_to`: the SDK and the gateway key streams by it, so they collapse into one.
- An importer has exactly one `importer_io` profile; put per-stream differences in its io configuration form.
- Every datastream the app declares must exist in the platform's datastream catalogue before a deploy, outputs included: the first publish does not create an output, the deploy fails first (`404 err_data_stream_not_found`). The CLI has no command to create one: it is created in the platform (UI or API) with the name, data type and unit `app.yaml` declares, or the output is mapped to an existing one with `map_to`. `kelvin app validate -r runtime.yaml --assets a,b` errors on each one missing, looked up through `map_to` (`datastream '<name>' does not exist on the platform`).
- Every static IO is assigned on each asset: a `runtime.resources[].datastreams` block that maps the input and leaves the output out fails the deploy (`400 io not assigned: 1 static IO assigned, 2 expected`), and so does an asset with no block when another asset has one; list the output too (`<name>: {way: output, storage: node-and-cloud}`). `kelvin app validate -r` names each one. Python, Java and C# apps alike: the platform checks the declaration, not the code.
- An app that declares `recommendations.outputs` assigns every type on each asset in `runtime.yaml` (`resources[].recommendations.<type>: {way: output}`), and no other type, or the deploy fails (`400 err_invalid_data`, `.resources[krn:asset:<a>]: recommendation missing: "<type>"`); `kelvin app validate -r` names each asset that lacks one. Create each type on the platform (UI or API) before the deploy: `kelvin app upload` does not register it and the CLI has no command for it; `kelvin app validate --assets` errors on a type the platform lacks. Python, Java and C# apps alike.
- An app that declares `data_tags` (insights) binds every name on each asset in `runtime.yaml`, with the way of its list: `resources[].data_tags.<name>: {way: output}` for a name under `data_tags.outputs`, `{way: input}` under `data_tags.inputs`. Write the `way` (an entry without one is `input`). A name left out fails the deploy (`400 err_invalid_data`, `.resources[krn:asset:<a>]: data tag missing: "<name>"`), and so do an undeclared name and another way. `kelvin app validate -r` reports such a `runtime.yaml` valid: check each asset's `data_tags` against `app.yaml` by hand. Python, Java and C# apps alike.
- An app that declares `data_quality` lists every metric on each asset in `runtime.yaml`: `resources[].data_quality.<name>: {way: output}` for a `type: asset` output; a `type: asset-datastream` one adds `datastreams:` keyed by the platform datastream name, `map_to` the app's name as for `datastreams` (`<platform name>: {map_to: <app name>}`); an input (`kelvin_stale_detection`) the same with `way: input`. A name left out fails the deploy (`400 err_invalid_data`, `data quality missing: data quality "<name>"`), and `kelvin app validate -r` reports such a `runtime.yaml` valid. The CLI copies nothing from `app.yaml` into it. A `kelvin_*` input reaches the app only once a data quality configuration on the platform (UI or API) enables that algorithm for the asset datastream. Python, Java and C# apps alike.

## When it fails

| Message | Fix |
| --- | --- |
| `Runtime config file (--runtime) is required` | add `-r runtime.yaml` |
| upload: the version already exists | bump `version` in `app.yaml` and `pyproject.toml` (Java: `pom.xml`; C#: `src/App/App.csproj`), upload again |
| not logged in, 401 | ask the user to run `kelvin auth login <instance>` |
| upload: Docker not running, registry errors | start Docker; `kelvin auth status` shows the instance |
| deploy: cluster not found | ask for the cluster; `kelvin workload list --json` shows the ones in use |
| deploy: `err_data_stream_not_found (datastreams: [<name>])` | the datastream is not in the catalogue, an output too: create it on the platform, then deploy again |
| deploy: `io not assigned: 1 static IO assigned, 2 expected` | `runtime.resources[].datastreams` leaves a declared datastream out: list every one of them |
| deploy: `err_invalid_data`, `.resources[krn:asset:<a>]: recommendation missing: "<type>"` | that asset's entry has no `recommendations: {<type>: {way: output}}`: add every declared type to every asset (and create the type on the platform if it is not there), then deploy again |
| deploy: `err_invalid_data`, `.resources[krn:asset:<a>]: data tag missing: "<name>"` | that asset's entry has no `data_tags: {<name>: {way: ...}}`: add every name `app.yaml` declares under `data_tags` to every asset, `way: output` for `outputs` and `way: input` for `inputs`, then deploy again |
| `status.state` is not running | `kelvin workload logs <name>`: a crash at start is usually a missing input, parameter or configuration key ([runtime-behaviour.md](../features/runtime-behaviour.md)) |
