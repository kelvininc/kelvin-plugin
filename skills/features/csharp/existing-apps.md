# Existing apps: change what is there (C#)

The page is [../existing-apps.md](../existing-apps.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
A `*.csproj` under `src/`, or a `*.slnx` or `*.sln` in the app folder with no `main.py` beside it, makes it a C# app (`lay_down.py --print` run from the folder detects it and prints the C# files, and `kelvin app validate` follows the same rule); a `pom.xml` beside it makes it Java. The layout `kelvin app create <name> --lang csharp` writes:
```text
app.yaml, ui_schemas/              the declaration, as for any app
App.slnx                           the solution: src/App and tests/App.Tests
Directory.Build.props              what both projects share: net10.0, nullable, invariant globalization,
                                   KelvinSdkVersion (the version of Kelvin.Sdk and Kelvin.Sdk.Testing)
global.json                        the .NET SDK (10.0) and the test runner (Microsoft.Testing.Platform)
Dockerfile, .dockerignore          the image: dotnet publish of src/App onto the chiseled .NET runtime
src/App/App.csproj                 Kelvin.Sdk; <Version> in step with app.yaml's; AssemblyName App
src/App/Program.cs                 builds the KelvinApp, calls App.Configure(app, logger), then RunAsync
src/App/App.cs                     App.Configure(KelvinApp) registers every handler, task, timer and schedule
tests/App.Tests/App.Tests.csproj   Kelvin.Sdk.Testing and xunit.v3; copies app.yaml to its output
tests/App.Tests/AppTests.cs        the tests on the SDK's harness
```
An app written by hand may use other project names, another namespace or a `.sln`: keep what is there, and put a new class in the namespace of `App`. The Dockerfile runs `/app/App.dll`, so the app project keeps `<AssemblyName>App</AssemblyName>`.

The new handler is one more registration in `Configure`, `app.On(Filter.Inputs("suction_pressure").OfType<NumberData>(), async (reading, ct) => ...)`, next to the existing ones and in their style (a lambda, or a private static method the lambda calls). It gets its own state (a new local of `Configure`, never a key squeezed into the existing handler's dictionary), its parameters read through `app.Configuration.Assets.TryGetValue(asset, out var info)` per call, and a `[LoggerMessage]` line with the asset. Every `On…` method may be called many times, the handlers running in registration order: a second `OnData` sees every data message as the first does, so a handler for one input is a filtered `On(filter, handler)`. `Configure`'s signature stays as it is; a new dependency is a further optional parameter after the logger, so `Program.cs` and the tests keep compiling.

An app whose `Program.cs` registers the handlers itself (top-level statements, no `Configure`) cannot run on the harness: move the registrations to `App.Configure(KelvinApp)` ([testing.md](../testing.md)) when the change needs tests (it always does), keep every handler's logic as it was, and say so in the reply.

A work order, ticket or command is a `CustomAction` ([custom-actions.md](../custom-actions.md)): its outcome arrives in `OnCustomActionReport`, never from `PublishAsync` returning (`true` only says the line was written).

## Configuration and parameters
A new parameter is read through `app.Configuration.Assets[asset].Parameters` per call (`TryGetDouble` with a fallback); a new app-wide setting the way the app already reads its configuration: a local read in `OnConnect`, refreshed in `OnConfiguration`, or `app.Configuration.Configuration.GetDouble("name")` per call ([configuration.md](../configuration.md)).

## Test
With `tests/App.Tests/`: add the new handler's tests to `AppTests` (a method per behaviour) or as one new class in a file of its own beside it (`public sealed class SuctionTests`, namespace `Kelvin.App.Tests`), and leave the existing ones alone. Without: create the test project as the template has it (`tests/App.Tests/App.Tests.csproj`: `<OutputType>Exe</OutputType>`, a `ProjectReference` to the app's project, `Kelvin.Sdk.Testing` at `$(KelvinSdkVersion)` and `xunit.v3`, `app.yaml` copied to the output; `global.json` with `"test": { "runner": "Microsoft.Testing.Platform" }`), add it to the solution (`dotnet sln App.slnx add tests/App.Tests/App.Tests.csproj`), and write `AppTests.cs` from the [testing.md](../testing.md) skeleton, with a test per existing handler. `ManifestBuilder.FromAppYaml("app.yaml")` picks up the new declaration. The tests a second alarm needs: the [checklist](../testing.md#rules) on the new input (both sides of its limit and the exact limit, two assets), plus a reading on the new input that leaves the old alarm's outputs as they were (`GetBooleans("discharge_alarm")` unchanged).

Run from the app folder: `dotnet test` (a .NET 10 SDK; it restores, builds both projects and runs the tests), one class with `dotnet test --filter-class Kelvin.App.Tests.SuctionTests`; then `kelvin app validate --app-dir . --offline --json`.

## Rules
- Keep the namespace, `Configure`'s signature, the project files and `Directory.Build.props` as they are. A new library is a `<PackageReference>` in `src/App/App.csproj` (test libraries in the test project), never a DLL copied into the folder; the image is framework-dependent, so any NuGet package runs without trimming, but it has no ICU (invariant globalization) ([app-yaml.md](../app-yaml.md)).
- `kelvin app validate` on a C# app checks the project files, not the sources: an error when `src/` has no `*.csproj` or no `.cs` file, or when no project under `src/` (nor a `Directory.Build.props` or `Directory.Packages.props` it imports) references `Kelvin.Sdk`; warnings for `Kelvin.Sdk.Testing` referenced under `src/`, for a `<Version>` that differs from `app.yaml`'s, for a `Kelvin.Sdk` reference from a props file outside the app folder, and for a `tests/` with no `*.csproj`. Validate reads no code: the compiler and the tests are what check it.
