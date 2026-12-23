# Testing with the harness (C#)

The page is [../testing.md](../testing.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

`Kelvin.Sdk.Testing`: `KelvinAppTest` runs the app on an in-memory stream instead of the platform's socket and on a `VirtualTimeProvider` instead of the wall clock, so handlers, timers, schedules and tasks run instantly and deterministically under any test framework (xUnit v3 in the template), with no port and no real wait. A test builds the runtime manifest from the app's own `app.yaml`, publishes inputs, runs until the app is idle or advances time, and asserts on what the app published.

## Code
The harness builds the `KelvinApp` itself, on its stream and its clock, and hands it to the app's code to register the handlers, tasks and timers, as `Program.cs` does on the real one. The convention, which `kelvin app create --lang csharp` writes: a `static void Configure(KelvinApp app)` in `src/App/App.cs`, plus a `Configure(KelvinApp, ILogger)` overload that `Program.cs` calls with its logger. The template's app: every number on `motor_temperature` goes out on `production_index` times the configuration's `factor` (`defaults.configuration.factor: 2.0` in its `app.yaml`).
```csharp
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public const string Input = "motor_temperature";
    public const string Output = "production_index";

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        ArgumentNullException.ThrowIfNull(app);
        ArgumentNullException.ThrowIfNull(logger);
        var factor = 1.0; // touched only by handlers, which run one at a time

        // The configuration once connected, and again whenever a later manifest changes it.
        Task Apply(AppConfiguration configuration)
        {
            factor = configuration.Configuration.GetDouble("factor") ?? 1.0;
            LogConfiguration(logger, configuration.Assets.Count, factor);
            return Task.CompletedTask;
        }
        app.OnConnect(_ => Apply(app.Configuration));
        app.OnConfiguration((configuration, _) => Apply(configuration));

        app.On(Filter.Inputs(Input).OfType<NumberData>(), async (reading, cancellationToken) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            // The output describes the same moment as the reading, so it keeps the reading's timestamp.
            var output = new NumberData(input.WithDatastream(Output), reading.Value * factor) { Timestamp = reading.Timestamp };
            if (await app.PublishAsync(output, cancellationToken))
            {
                LogPublished(logger, input, reading.Value, Output, output.Value);
            }
        });
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "Configuration: {Assets} assets, factor {Factor}")]
    private static partial void LogConfiguration(ILogger logger, int assets, double factor);

    [LoggerMessage(Level = LogLevel.Information, Message = "{Input} {Reading} -> {Output} {Value}")]
    private static partial void LogPublished(ILogger logger, Krn input, double reading, string output, double value);
}
```
A test passes `App.Configure` (the one-argument overload). `Configure` registers on the app it is given and never builds a `KelvinApp` of its own: an app built inside is not the harness's, and its handlers never see the test's messages. A loop over `app.OpenStream(filter)` lives in a task (`app.AddTask("loop", ...)`) so the harness runs it; `Program.cs` never loops. Every `ConnectAsync` after a `DisconnectAsync` builds a new app and calls `Configure` again, so keep the app's state in locals of `Configure` that the handlers capture, never in statics. The clock is `app.TimeProvider` (the harness's virtual one): no clock parameter. A dependency the app needs beyond the SDK (an `AppHealth`, a client) is a further optional parameter after the logger, which the test fills with a stand-in through a lambda, `app => App.Configure(app, NullLogger.Instance, stub)` ([health-ha.md](../health-ha.md)).

The scaffold provides the project: `tests/App.Tests/App.Tests.csproj` references the app's project, `Kelvin.Sdk.Testing` (`$(KelvinSdkVersion)`, the SDK's version, set in `Directory.Build.props`) and `xunit.v3`, and copies `app.yaml` to its output folder, where `ManifestBuilder.FromAppYaml("app.yaml")` resolves a relative path (`AppContext.BaseDirectory`). `src/App/App.csproj` never references the harness: it would ship in the image. `global.json` selects Microsoft.Testing.Platform as the runner. Run from the app folder: `dotnet test` (one class: `dotnet test --filter-class Kelvin.App.Tests.AppTests`, one method: `dotnet test --filter-method "*.TheFactorComesFromTheConfiguration"`).

## Test
The shape every test class uses: the manifest from `app.yaml` plus the assets the test needs, a harness in `await using`, connect, publish, run until idle, assert. The same class shows the options, a CSV replay, a synthetic signal and random values.
```csharp
using System.Text.Json.Nodes;
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Kelvin.Sdk.Testing.Sources;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly AssetDatastreamKrn Input = new("pump-001", App.Input);

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    // FromAppYaml reads no parameter defaults: give each asset its values (AddAsset's second argument).
    private static ManifestBuilder Manifest() => ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-001");

    [Fact]
    public async Task PublishesTheReadingTimesTheFactorOfAppYaml()
    {
        await using var harness = new KelvinAppTest(App.Configure, Manifest().Build());
        await harness.ConnectAsync(Ct);

        harness.Publish(new NumberData(Input, 21.5));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([43.0], harness.GetNumbers(App.Output)); // factor 2.0 in defaults.configuration
        var output = Assert.Single(harness.GetOutputs(Filter.OfType<NumberData>()));
        Assert.Equal(Input.WithDatastream(App.Output), output.Resource);
        Assert.Empty(harness.UndeclaredOutputs); // every stream the app wrote is an output in app.yaml
    }

    [Fact]
    public async Task TheFactorComesFromTheConfiguration()
    {
        var manifest = Manifest().WithConfiguration(new JsonObject { ["factor"] = 3.0 }).Build();
        await using var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);

        harness.Publish(new NumberData(Input, 21.5));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([64.5], harness.GetNumbers(App.Output));
    }

    [Fact]
    public async Task AnUnstampedReadingIsStampedFromTheVirtualClock()
    {
        var start = new DateTimeOffset(2026, 1, 5, 7, 59, 0, TimeSpan.Zero); // pinned: a dated or schedule test
        var options = new KelvinAppTestOptions { Start = start, RealTimeTimeout = TimeSpan.FromSeconds(10) };
        await using var harness = new KelvinAppTest(App.Configure, Manifest().Build(), options);
        await harness.ConnectAsync(Ct);

        harness.Publish(new NumberData(Input, 10.0)); // no Timestamp: the harness stamps it from the clock
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([20.0], harness.GetNumbers(App.Output));
        Assert.Equal(start, harness.Outputs[0].Timestamp); // the reading's, kept by the app
        Assert.Equal(start, harness.TimeProvider.GetUtcNow()); // no timer due: the clock did not move
    }

    [Fact]
    public async Task ReplaysARecording()
    {
        // A real recording is a file of the test project, copied to its output like app.yaml.
        var data = Path.Combine(Directory.CreateTempSubdirectory().FullName, "motor_temps.csv");
        await File.WriteAllTextAsync(
            data,
            "timestamp,asset_name,motor_temperature\n2024-01-01T00:00:00Z,pump-001,21.5\n2024-01-01T00:00:01Z,pump-001,10\n",
            Ct);
        await using var harness = new KelvinAppTest(App.Configure, Manifest().Build())
            .AddSource(new CsvSource(data) { NowOffset = true }); // before connect
        await harness.ConnectAsync(Ct);
        await harness.RunUntilIdleAsync(TimeSpan.FromSeconds(30), Ct); // above rows x interval, or the last rows never arrive
        await harness.DisconnectAsync(Ct);

        Assert.Equal([43.0, 20.0], harness.GetNumbers(App.Output)); // readable after the disconnect
    }

    [Fact]
    public async Task ScalesASineSampleBySample()
    {
        var sine = new SyntheticSource(new SineWave(20, TimeSpan.FromSeconds(60)) { Offset = 75 }, "pump-001", App.Input)
        {
            Duration = TimeSpan.FromSeconds(60),
        };
        await using var harness = new KelvinAppTest(App.Configure, Manifest().Build()).AddSource(sine);
        await harness.ConnectAsync(Ct);
        await harness.RunUntilIdleAsync(TimeSpan.FromSeconds(90), Ct);

        Assert.Equal(60, harness.Inputs.Count); // what the sources fed, with anything the test published
        Assert.Equal(150.0, harness.GetNumbers(App.Output)[0], 9); // t = 0: 75 times 2
        Assert.Equal(190.0, harness.GetNumbers(App.Output)[15], 9); // t = 15 s: the peak, 95 times 2
    }

    [Fact]
    public async Task RandomReadingsStayInTheirRange()
    {
        var random = new RandomSource("pump-001", App.Input) { Seed = 7, Count = 10, Min = 60, Max = 90 };
        await using var harness = new KelvinAppTest(App.Configure, Manifest().Build()).AddSource(random);
        await harness.ConnectAsync(Ct);
        await harness.RunUntilIdleAsync(TimeSpan.FromSeconds(15), Ct);

        Assert.Equal(10, harness.GetNumbers(App.Output).Count);
        Assert.All(harness.GetNumbers(App.Output), value => Assert.InRange(value, 120.0, 180.0));
    }
}
```

The manifest is what the harness exposes to the app: assets, inputs, outputs, control changes, custom actions, data quality metrics and the app configuration. A message for an asset the manifest does not name is still delivered, with one `Message for unknown asset` warning per asset. A message the app publishes on a datastream the manifest does not let it write is a warning of the `Kelvin.Sdk.Testing` logger, once per asset and stream (or data quality metric), naming the asset's declared outputs (`The app published on a datastream ...: data on pump-001/x, which is not an output of pump-001 (its outputs: ...)`): the message is still in `Outputs`, and the warning alone fails nothing; an undeclared input passes silently. `harness.UndeclaredOutputs` lists each warning's reason, so one test asserts it empty (the first one above) and a misspelled output fails the run. The harness writes warnings and errors to standard error by default (`KelvinAppTestOptions.LoggerFactory` takes another factory), and `dotnet test` shows them for a failing test only. So declare everything through `FromAppYaml` and add only what the test needs:

| Need | Call |
| --- | --- |
| the app's own declaration | `ManifestBuilder.FromAppYaml("app.yaml")` (reads `data_streams`, `control_changes`, `custom_actions`, `data_quality`, `defaults.configuration`; adds no asset) |
| an asset, its parameters, its properties | `.AddAsset("pump-001", new Dictionary<string, ParameterValue> { ["max_temperature"] = 80.0 }, new Dictionary<string, PropertyValue> { ["location"] = "site-a" })`; a property may be a list (`PropertyValue.FromList([1.0, 2.0])`), a parameter may not; `.AddAsset("pump-001")` for neither |
| the app configuration | `.WithConfiguration(new JsonObject { ["window"] = 60 })` (app-wide; replaces `defaults.configuration` whole) |
| a stream the operator maps at deploy | `.AddDatastream(name, "number", DatastreamWay.Input, unit, new JsonObject { ... })` |
| a stream without an `app.yaml` | `.AddInput(name, "number")`, `.AddOutput(...)`, `.AddControlChangeInput(...)`, `.AddControlChangeOutput(...)`, `.AddCustomAction(type, CustomActionWay.Input)`, `.AddDataQualityOutput(name, streams...)`, `.AddDataQualityInput(...)` (no stream: asset-level); a repeated name replaces |

Always `.Build()` last and pass the `RuntimeManifest`, never the builder. `defaults.parameters` is not read: every asset gets its values from `AddAsset`. Parameter values convert implicitly from `double`, `long`, `bool` and `string`; a `double` reads back as one, and `TryGetDouble` also reads a whole number. When the app ties `AutoAccepted` to a boolean parameter of its own, set it `false` to assert the manual path (`AutoAccepted` is `false`) and `true` for the auto-accepted one.

How to drive each handler and what to assert on:

| Handler on the app | Drive the test with | Assert on |
| --- | --- | --- |
| `OnData`, `On(filter, handler)`, `OnMessage` | `harness.Publish(new NumberData(krn, 95.0))`, then `RunUntilIdleAsync` | `GetNumbers("stream")` (`GetNumbers("stream", "pump-001")` for one asset; `GetStrings` and `GetBooleans` alike), `GetOutputs(Filter.OfType<...>())` |
| `AddTimer("name", TimeSpan.FromSeconds(N), body)` | `RunUntilIdleAsync(TimeSpan.FromSeconds(N + 1))` (the first fire is one period after the start; `N * k + 1` for k fires) | output count, values, the `DateTimeOffset` the body got |
| `AddSchedule("name", Schedule..., body)` | `KelvinAppTestOptions.Start` pinned before the match, then `RunUntilIdleAsync(window)` across it, or `AdvanceTimeAsync(duration, ct)` | outputs at the expected boundaries |
| `AddTask("name", body)` waiting on `Task.Delay(d, app.TimeProvider, ct)` | `RunUntilIdleAsync(above d)` | outputs, logs |
| `AddTask` looping over `app.OpenStream(filter)` | `Publish` N messages, then `RunUntilIdleAsync` | the outputs, in order |
| `OnControlChange` | publish a `NumberData` (or `StringData`, `BooleanData`) on the control-change datastream with `TraceId = id.ToString()`, never a `ControlChange` | `GetOutputs(Filter.OfType<ControlChangeAck>())`: `State`, `ControlChangeId` |
| `OnControlStatus` | publish `new ControlChangeStatus(krn, ControlChangeState.Applied) { ControlChangeId = id }` | what the handler records |
| `OnCustomAction` / `OnCustomActionReport` | publish a `CustomAction` / `CustomActionReport` (constructor plus object initializer) | `GetOutputs(Filter.OfType<CustomActionResult>())`, what the handler does next |
| `OnConfiguration` | publish a second manifest that changes something (`harness.Publish(Manifest()...Build())`), or `ReconnectAsync(manifest)` for a redeploy; never the first | the reaction |
| recommendations, insights, parameters | trigger the handler | `GetOutputs(Filter.OfType<Recommendation>())`, `Insight`, `ParameterUpdate` |

Harness facts:
- Always `await using var harness = new KelvinAppTest(App.Configure, manifest[, options]);` then `await harness.ConnectAsync(Ct)`. The clock starts at `KelvinAppTestOptions.Start`, 2000-01-01 UTC by default: pin it for a dated or schedule test (the harness takes no clock; `harness.TimeProvider` reads it). After publishing, `RunUntilIdleAsync` before reading `Outputs`: the dispatcher handles inputs on its own loop, so reading earlier is a race. `Outputs` is every message published since connect, in order, accumulating, each as sent (an unset `Timestamp` stamped); `GetOutputs(filter)` casts the matches; `GetNumbers("stream", asset)` is the values on a datastream, on any asset when `asset` is omitted. `Inputs` is everything sent since connect, the sources' messages included, each as the app received it: read back from its wire form, so an equal message, not the test's instance, with the timestamp cut to microseconds (a message with no wire form is an `ArgumentException` at `Publish`).
- `RunUntilIdleAsync(window)` waits for the app to be idle (every input handled, every task, timer, schedule and source waiting on the clock or on a stream), then advances the clock to the earliest pending timer as long as it falls within the window, waits again, and so on; the clock stops at the last fire, not at the end of the window. The default window is 5 s. `AdvanceTimeAsync(d)` jumps in one go: step through fires with `RunUntilIdleAsync`, jump with `AdvanceTimeAsync`.
- The clock is a `VirtualTimeProvider` (public, for a unit test without the harness: `new VirtualTimeProvider(start)`, `Advance(d)` fires every timer due on the way, `SetUtcNow(t)` moves the wall clock alone and wakes nobody, `PendingTimers`, `UntilNextTimer`; its local zone is UTC). Idle detection counts a `PeriodicTimer` only until its first tick: loop on `Task.Delay(d, app.TimeProvider, ct)`. A timeout (`CancelAfter`) is not a wait: the body waits only on what it awaits. `harness.App` is the app under test (its `Configuration`, `IsConnected`), `harness.Manifest` what `ConnectAsync` delivers.
- Virtual: timers, schedules, `Task.Delay(d, app.TimeProvider, ct)`, `app.TimeProvider.GetUtcNow()`, a message's unset `Timestamp` (stamped at publish, by the app or by `harness.Publish`), an `ExpiresIn` (counted from the publish on the app's clock), an `AppHealth` built with `timeProvider: app.TimeProvider`. Real: `Task.Delay(d)` without the provider, `Thread.Sleep`, `DateTimeOffset.UtcNow`, file I/O, HTTP. A handler or task waiting on real time keeps the app busy; past `RealTimeTimeout` (5 s) of real time `ConnectAsync`, `RunUntilIdleAsync` and `AdvanceTimeAsync` throw `KelvinTestException` saying what is busy. A data source that throws fails the test the same way, at the next `RunUntilIdleAsync`, `AdvanceTimeAsync` or `DisconnectAsync` (`DisposeAsync` only logs it). An exception thrown by a handler of the app does not: the app logs it (`Handler <name> failed`), runs `OnError` and goes on, as on the platform, so assert on what the handler should have published, or record what `OnError` gets.
- A task that loops over a stream lags the dispatcher by its queue: when a test publishes inputs and then a new manifest, `RunUntilIdleAsync` between the two, or the loop may see the new configuration for the old inputs.
- `DisconnectAsync` (or the end of the `await using`) stops the sources and closes the app in order, `OnDisconnect` included; `Outputs` stays readable after. A `ConnectAsync` after it builds a fresh app through `Configure`. Every `Publish` comes after `ConnectAsync`, every `AddSource` before it (`InvalidOperationException` otherwise). `Kelvin.Sdk.Testing` runs only with the `Kelvin.Sdk` of its own version (`KelvinTestException` at construction otherwise).
- Outputs are read against the manifest like on the platform: data goes to an output (`Output`, `ControlChangeInputAndOutput`), a `ControlChange` to a control-change output (`ControlChangeOutput`, `InputAndControlChangeOutput`), a `ControlChangeAck` to a control-change input (`ControlChangeInput`, `ControlChangeInputAndOutput`); anything else is the warning above. `FromAppYaml` gives a stream under both `data_streams` and `control_changes` the combined way. Nothing checks this at run time: `PublishAsync` sends the message.

Recorded or synthetic inputs: give the harness an `IDataSource` instead of hand-building messages (`Kelvin.Sdk.Testing.Sources`; options are object initializers); sources start once the app is connected and idle, and stop at disconnect. A source of your own implements `GenerateAsync(TimeProvider, CancellationToken)` and waits on the given clock.

| Source | Feeds | Pace |
| --- | --- | --- |
| `new CsvSource(path)` | one message per cell: a number becomes `NumberData`, `true`/`false` `BooleanData`, other text `StringData`; a blank cell nothing | one row per `Interval` (default 1 s virtual), or the rows' own gaps with `Playback = true` |
| `new SyntheticSource(pattern, "pump-001", "temperature")` | `NumberData` from `new SineWave(amplitude, period) { Offset, Phase }`, `SquareWave` (`DutyCycle`), `RampWave(min, max, period)`, `ConstantWave(value)`, `NoiseWave(baseWave, standardDeviation) { Seed }` | `SampleRate` (default 1 s); `Duration` or until disconnect; the first sample at the start |
| `new RandomSource("pump-001", "temperature", "pressure")` | random `NumberData` in `[Min, Max)` (default 0 to 100), or `ValueType = RandomValueType.Boolean` or `String`; `Seed` for a repeatable run (drawn when null) | one per `Interval`; `Count` or until disconnect |

- A relative CSV path resolves from the test's output folder, as `app.yaml` does: keep a recording at `tests/App.Tests/data/x.csv`, copy it in the test project (`<None Include="data/x.csv" CopyToOutputDirectory="PreserveNewest" />`) and read `new CsvSource("data/x.csv")`. The file must exist when the source is built (`FileNotFoundException`). The header is `timestamp` (ISO-8601 or epoch seconds), `asset_name` and one column per stream; `AssetColumn`, `TimestampColumn` rename the first two, `Asset = "pump-001"` fills rows without an asset, `Columns` keeps some columns, `ColumnMapping = new Dictionary<string, string> { ["temp_c"] = "temperature" }` renames one to its stream.
- Each message carries its row's timestamp: a 2024 row stays 2024, so an app that compares `message.Timestamp` with the clock sees it as old. `NowOffset = true` moves the first row to the virtual now and keeps the gaps; `IgnoreTimestamps = true` stamps every row with the virtual now; `Playback = true` also waits out the gaps (set the window above the recording's span).
- A source's asset must be in the manifest (`AddAsset`), or the app warns about it like any other message.

Which filter picks an output (every data kind serves both inputs and outputs; every other output is its own record), and where an object-initializer property lands:

| Published by the app | Filter with | Read |
| --- | --- | --- |
| `new NumberData(krn, v)`, `new BooleanData(...)`, `new StringData(...)` | `Filter.OfType<NumberData>()`, or `GetNumbers("stream")` | `Value` |
| `new ObjectData(krn, json, icd)` | `Filter.OfType<ObjectData>()` | `Value`, `Icd`; `Type` prints `data;icd=<icd>` |
| `new Recommendation(assetKrn, type) { ... }` | `Filter.OfType<Recommendation>()` | `RecommendationType`, `Description`, `ExpiresIn`/`ExpiresAt`, `ControlChanges` (`Value`, `ExpiresIn`, `Retries`, `RetryInterval`), `Evidences`, `AutoAccepted` |
| `new ControlChange(krn, value) { ... }` | `Filter.OfType<ControlChange>()` | `Value` (a `JsonElement`), `ExpiresIn`/`ExpiresAt`, `Retries`, `RetryInterval` |
| `new ControlChangeAck(setpoint, state)` | `Filter.OfType<ControlChangeAck>()` | `State`, `ControlChangeId` (the setpoint's trace id), `Resource` |
| `new CustomAction(krn, type, title) { ... }` / `action.CreateResult(...)` | `Filter.OfType<CustomAction>()` / `Filter.OfType<CustomActionResult>()` | `ActionType`, `Title`, `Arguments` / `ActionId`, `Success`, `ResultMessage` |
| `new Insight(assetKrn, tagName, start) { ... }` | `Filter.OfType<Insight>()` | `TagName`, `StartTime`, `EndTime`, `Contexts` |
| `new ParameterUpdate([new ParameterChange(parameterKrn, value)])` | `Filter.OfType<ParameterUpdate>()` | `Changes`: `Parameter`, `Value`, `Comment` |

## Rules
- The checklist of [../testing.md](../testing.md#rules) names the handlers `OnData`, `On(filter, handler)`, `OnControlChange`, `OnCustomAction`, `OnCustomActionReport`, `OnInsight`, `OnConfiguration`, `OnConnect`, and every `AddTask`, `AddTimer` and `AddSchedule`.
- State lives in locals of `Configure`, never in statics: each connect configures a new app. No `Thread.Sleep`, no `Task.Delay` without `app.TimeProvider` and no `DateTimeOffset.UtcNow` in tests or in the code they drive; a timer test uses `RunUntilIdleAsync(window)`, a dated test a pinned `Start`.
- No NaN or infinity reaches a handler: the wire is JSON, and `NumberData` refuses them when built (`ArgumentException`: `... is not a valid JSON number`), in a test too. A handler needs no guard for them, and the tests no case.
- An external system the code calls sits behind an interface `Configure` takes as a further parameter; the test passes its own implementation and asserts the request it built.
- `dotnet test` passes in the app folder and `kelvin app validate --offline` reports no errors (validate warns when `tests/` holds no `*.csproj`).
