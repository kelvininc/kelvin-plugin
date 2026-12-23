# App IO: data stream inputs and outputs (C#)

The page is [../app-io.md](../app-io.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
`src/App/App.cs`, the convention of `kelvin app create --lang csharp`: `App.Configure(app)` registers every handler, task and stream on the `KelvinApp` it is given before it starts; `Program.cs` passes a new one and runs it, the tests pass the harness's. State lives in locals the handlers capture.
```csharp
using System.Collections.Concurrent;
using System.Text.Json;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public const double MaxTemperature = 80.0; // per asset and operator-tunable: a parameter (parameters.md)
    public const string AlertEventIcd = "alert_event.v1"; // the schema of the alert_event object: required

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <param name="seen">Where the stream task records each asset it reads, for the tests.</param>
    public static void Configure(KelvinApp app, ILogger logger, ConcurrentQueue<string>? seen = null)
    {
        var lastState = new Dictionary<string, bool>(); // one output per decision, not per sample
        var history = new Dictionary<string, Queue<double>>(); // asset -> the last N readings

        app.OnConnect((_) =>
        {
            // The first manifest's snapshot is in: its assets and their datastreams.
            foreach (var asset in app.Configuration.Assets.Values)
            {
                var inputs = asset.Datastreams.Values.Where(d => d.IsInput).Select(d => d.IoName).Order();
                LogConnected(logger, asset.Name, string.Join(", ", inputs));
            }
            return Task.CompletedTask;
        });

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return; // Inputs(...) matches asset datastreams only: this narrows the type
            }
            var inAlert = reading.Value > MaxTemperature;
            if (lastState.TryGetValue(input.Asset, out var last) && last == inAlert)
            {
                return;
            }
            lastState[input.Asset] = inAlert;
            LogChecked(logger, input.Asset, reading.Value, inAlert);
            await app.PublishAsync(new BooleanData(input.WithDatastream("temperature_alert"), inAlert), ct);
            var text = inAlert
                ? FormattableString.Invariant($"temperature {reading.Value:F1} above {MaxTemperature:F1}")
                : "temperature back to normal";
            await app.PublishAsync(new StringData(input.WithDatastream("alert_message"), text), ct);
            var alertEvent = JsonSerializer.SerializeToElement(new { temperature = reading.Value, limit = MaxTemperature, alert = inAlert });
            // The ICD names the payload's schema: the platform drops an object without one.
            await app.PublishAsync(new ObjectData(input.WithDatastream("alert_event"), alertEvent, AlertEventIcd), ct);
        });

        // Rolling average of the last N readings; N is read per message so an operator edit applies at once.
        app.On(Filter.Inputs("flow_rate").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var points = Math.Max(1, app.Configuration.Configuration.GetInt64("window_points") ?? 5);
            if (!history.TryGetValue(input.Asset, out var last))
            {
                history[input.Asset] = last = new Queue<double>();
            }
            last.Enqueue(reading.Value);
            while (last.Count > points)
            {
                last.Dequeue();
            }
            // or the min, max, slope of `last`; the reading's time, not the time it was handled
            var average = new NumberData(input.WithDatastream("flow_rate_avg"), last.Average()) { Timestamp = reading.Timestamp };
            await app.PublishAsync(average, ct);
        });

        // The pull side: a stream opened before the start, read by a task until the app closes.
        var temperatures = app.OpenStream(Filter.Inputs("temperature"));
        app.AddTask("every-temperature", async ct =>
        {
            await foreach (var message in temperatures.ReadAllAsync(ct))
            {
                if (message.Resource is AssetDatastreamKrn input)
                {
                    seen?.Enqueue(input.Asset);
                }
            }
        });
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "connected: asset={Asset} inputs=[{Inputs}]")]
    private static partial void LogConnected(ILogger logger, string asset, string inputs);

    [LoggerMessage(Level = LogLevel.Information, Message = "temperature checked: asset={Asset} value={Value} alert={Alert}")]
    private static partial void LogChecked(ILogger logger, string asset, double value, bool alert);
}
```
`NumberData`, `StringData` and `BooleanData` are the primitive messages: `new NumberData(new AssetDatastreamKrn(asset, "score"), 0.5)`, or `input.WithDatastream("score")` from an input's KRN. The class shows the variants too: `OnConnect` on the first manifest's snapshot, a task that consumes through a stream, and a value derived from the last N readings (a per-asset `Queue<double>`; the C# SDK has no time-based windows).

Handlers: each `On…` method takes a `Func<…, CancellationToken, Task>`, may be called many times (the handlers run in registration order), and only before the app starts (later is `InvalidOperationException`). A handler with nothing to await returns `Task.CompletedTask`.

| Method | Receives | Fires | Page |
| --- | --- | --- | --- |
| `OnConnect` | nothing | once, when connected with the first runtime manifest (read `app.Configuration` there); tasks, timers and schedules start after it; a reconnect runs it no more | [configuration.md](../configuration.md) |
| `OnConfiguration` | `AppConfiguration` | a later runtime manifest that changes anything; never the first, never one resent unchanged | [configuration.md](../configuration.md) |
| `OnDisconnect` | nothing | once, at close, after the queued messages | [health-ha.md](../health-ha.md) |
| `OnMessage` | `Message` | every message but the runtime manifest, before the typed handlers | this page |
| `OnData` | `DataMessage` | every data message on an asset datastream, except control changes | this page |
| `On(filter, handler)` | the filter's type | every match, the manifest and control changes included, after the typed handlers; several, in registration order | this page |
| `OnControlChange` | `DataMessage` | data on a `control_changes.inputs` datastream (way `input-cc`) | [control-changes.md](../control-changes.md) |
| `OnControlStatus` | `ControlChangeStatus` | progress of a control change this app sent | [control-changes.md](../control-changes.md) |
| `OnCustomAction` | `CustomAction` | an action for this app to run (`custom_actions.inputs`) | [custom-actions.md](../custom-actions.md) |
| `OnCustomActionReport` | `CustomActionReport` | terminal state of an action this app created | [custom-actions.md](../custom-actions.md) |
| `OnInsight` | `Insight` | an insight delivered to the app (`data_tags.inputs`) | [insights.md](../insights.md) |
| `OnError` | `HandlerError` (the handler's name, the exception) | after a handler, task, timer or schedule threw (already logged) | [runtime-behaviour.md](../runtime-behaviour.md) |

Filters (`Kelvin.Sdk.Filter`, for `app.On(filter, handler)` and `app.OpenStream(filter)`): `Inputs(names)`, `Assets(names)`, `Resources(krns)`, `Data()`, `OfType<T>()`, `DataQuality()` (one kind: `AssetDataQuality()`, `AssetDatastreamDataQuality()`), `ControlStatus()`, `CustomActions()`, `CustomActionReports()`, `Insights()`, `Where<T>(predicate)`; combine with `.And(filter)`, `.Or(filter)`, `.Where(predicate)`, and narrow with `.OfType<NumberData>()`: `Filter.Inputs("temperature").And(Filter.Assets("pump-001")).OfType<NumberData>()`.

## Configuration and parameters
- A limit the operator tunes per asset is a parameter read per message: `app.Configuration.Assets.TryGetValue(asset, out var info) && info.Parameters.TryGetValue(name, out var value) && value.TryGetDouble(out var limit)`, else a fallback ([parameters.md](../parameters.md)); `MaxTemperature` above is the constant to replace.
- `window_points` is app configuration: read per message through `app.Configuration.Configuration.GetInt64("window_points")` (`null` when absent), so an edit (with `flags.enable_runtime_update.configuration: true`) applies to the next message; a copy kept in a local is read in `OnConnect` and refreshed in `OnConfiguration` ([configuration.md](../configuration.md)).

## Test
`tests/App.Tests/AppTests.cs`, xUnit v3 on `Kelvin.Sdk.Testing`; run `dotnet test` in the app folder (the test project copies `app.yaml` to its output, where `ManifestBuilder.FromAppYaml("app.yaml")` finds it).
```csharp
using System.Collections.Concurrent;
using System.Text.Json.Nodes;
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static NumberData Reading(string asset, string stream, double value) =>
        new(new AssetDatastreamKrn(asset, stream), value);

    [Fact]
    public async Task AboveTheLimitPublishesTheAlertOnce()
    {
        var manifest = ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-001").Build();
        await using var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);

        harness.Publish([Reading("pump-001", "temperature", 95.0), Reading("pump-001", "temperature", 96.0)]);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([true], harness.GetBooleans("temperature_alert"));
        var alert = Assert.Single(harness.GetOutputs(Filter.OfType<BooleanData>()));
        Assert.Equal(new AssetDatastreamKrn("pump-001", "temperature_alert"), alert.Resource);
        Assert.Equal(["temperature 95.0 above 80.0"], harness.GetStrings("alert_message"));
        var alertEvent = Assert.Single(harness.GetOutputs(Filter.OfType<ObjectData>()));
        Assert.Equal("data;icd=alert_event.v1", alertEvent.Type.ToString()); // without the ICD the platform drops it
        Assert.True(alertEvent.Value.GetProperty("alert").GetBoolean());
    }

    [Fact]
    public async Task TheStreamSeesEveryAsset()
    {
        var seen = new ConcurrentQueue<string>();
        var manifest = ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-001").AddAsset("pump-002").Build();
        await using var harness = new KelvinAppTest(app => App.Configure(app, NullLogger.Instance, seen), manifest);
        await harness.ConnectAsync(Ct);

        harness.Publish([Reading("pump-001", "temperature", 20.0), Reading("pump-002", "temperature", 20.0)]);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal(["pump-001", "pump-002"], seen);
        Assert.True(harness.App.Configuration.Assets["pump-002"].Datastreams["flow_rate"].IsInput);
    }

    [Fact]
    public async Task RollingAverageOverTheLastNPoints()
    {
        var manifest = ManifestBuilder.FromAppYaml("app.yaml")
            .WithConfiguration(new JsonObject { ["window_points"] = 3 })
            .AddAsset("pump-001")
            .Build();
        await using var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);
        var first = Reading("pump-001", "flow_rate", 10.0) with { Timestamp = new DateTimeOffset(2026, 1, 5, 8, 0, 0, TimeSpan.Zero) };

        harness.Publish([first, .. new[] { 20.0, 30.0, 40.0 }.Select(v => Reading("pump-001", "flow_rate", v))]);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([10.0, 15.0, 20.0, 30.0], harness.GetNumbers("flow_rate_avg")); // ... | (20+30+40)/3
        Assert.Equal(first.Timestamp, harness.Outputs[0].Timestamp); // stamped with the reading's time
    }

    [Fact]
    public async Task RollingAverageKeepsAssetsApart()
    {
        var manifest = ManifestBuilder.FromAppYaml("app.yaml")
            .WithConfiguration(new JsonObject { ["window_points"] = 2 })
            .AddAsset("pump-001")
            .AddAsset("pump-002")
            .Build();
        await using var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);

        harness.Publish([Reading("pump-001", "flow_rate", 100.0), Reading("pump-002", "flow_rate", 1.0)]);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([100.0], harness.GetNumbers("flow_rate_avg", "pump-001"));
        Assert.Equal([1.0], harness.GetNumbers("flow_rate_avg", "pump-002"));
    }
}
```

## Rules
- Every datastream name the code publishes to (`new AssetDatastreamKrn(asset, "<name>")`, `input.WithDatastream("<name>")`) and every name in `Filter.Inputs(...)` is an `app.yaml` name ([../app-io.md](../app-io.md#rules)): the harness logs a warning when a test publishes on an undeclared one and says nothing about an undeclared input; nothing checks either at run time.
- Payloads are typed: `NumberData` takes a finite `double` (NaN and the infinities throw `ArgumentException` at construction, inside the handler), `BooleanData` a `bool`, `StringData` a `string`. An `object` stream is `new ObjectData(krn, json, icd)`, always with the `icd`, the payload's schema ([../app-io.md](../app-io.md#rules)): without it the message publishes and is then dropped by the platform. Its `Value` is a `JsonElement`, its `Icd` the schema.
- One async loop, the dispatcher, runs every handler, one message at a time in arrival order, awaiting each handler's `Task` before the next: state touched only by handlers needs no lock (`lastState`, `history`). A task, timer or schedule body runs beside it: what it shares with a handler is a concurrent collection (`seen`).
- Backpressure: the dispatcher's queue holds 1 024 messages and each stream 1 024 (`new KelvinApp(new KelvinAppOptions { QueueCapacity = n, StreamCapacity = n })`); when one is full the reader waits, so a slow handler or loop slows the bus instead of growing memory (the Python SDK's queues are unbounded).
- A stream is read by a task, never in a handler (the read would wait for the dispatcher running the handler, and throws there); `app.OpenStream(filter)` may be opened before or after the start and ends when it is disposed, when the app closes, or when the task that reads it ends (with a Warning). `Filter.Inputs(...)` also matches a control change arriving on that name: a filtered handler sees every message.
- Nothing is registered after `StartAsync`/`RunAsync` (`InvalidOperationException`); an asset added by a later manifest reaches every handler at once (filters match by name, not by the first manifest's assets).
- A data message for an asset the manifest does not name is logged once per asset and still delivered (the Python SDK drops it): look the asset up with `app.Configuration.Assets.TryGetValue(name, out var info)` when it matters.
- `await app.PublishAsync(message, ct)` is safe from anywhere; it returns `false` while the connection is down (logged; the SDK reconnects for ever, 1 s to 60 s apart), throws `InvalidOperationException` before the first runtime manifest (`OnConnect` may publish) or once the close started, and `ArgumentException` for a message that breaks a rule across fields. `app.Configuration` throws `InvalidOperationException` before the first manifest.
- A message with no `Timestamp` is stamped at publish from the app's clock (`app.TimeProvider`: virtual time in the tests), not with the input's time: set `Timestamp = reading.Timestamp` on an output that describes a reading.
