# Control changes (C#)

The page is [../control-changes.md](../control-changes.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
```csharp
using System.Collections.Concurrent;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <param name="status">The last state per commanded datastream, for the tests.</param>
    public static void Configure(KelvinApp app, ILogger logger, ConcurrentDictionary<Krn, ControlChangeState>? status = null)
    {
        var open = new HashSet<string>(); // assets with a pressure excursion already acted on

        double Parameter(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        // INPUT: a plain value on a control_changes.inputs datastream
        app.OnControlChange(async (setpoint, ct) =>
        {
            if (setpoint is not NumberData { Resource: AssetDatastreamKrn target } number)
            {
                await app.PublishAsync(new ControlChangeAck(setpoint, ControlChangeState.Rejected), ct); // not a number
                return;
            }
            var low = Parameter(target.Asset, "min_setpoint", 0.0);
            var high = Parameter(target.Asset, "max_setpoint", 100.0);
            if (number.Value < low || number.Value > high)
            {
                LogRejected(logger, target, number.Value, low, high, setpoint.TraceId);
                await app.PublishAsync(new ControlChangeAck(setpoint, ControlChangeState.Rejected), ct);
                return;
            }
            // Write the setpoint to the equipment here (PLC, Modbus, API); acknowledge ControlChangeState.Failed when that throws.
            LogApplied(logger, target, number.Value, setpoint.TraceId);
            await app.PublishAsync(new ControlChangeAck(setpoint, ControlChangeState.Applied), ct);
        });

        // OUTPUT: standalone (default: embed it in a Recommendation)
        app.On(Filter.Inputs("pressure").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            if (reading.Value <= Parameter(asset, "max_pressure", 50.0))
            {
                open.Remove(asset); // back in band: the next excursion may act again
                return;
            }
            if (!open.Add(asset))
            {
                return; // the stream fires on every sample: one control change per excursion
            }
            // declared under control_changes.outputs
            var change = new ControlChange(new AssetDatastreamKrn(asset, "pump_speed_setpoint"), Parameter(asset, "safe_pump_speed", 800.0))
            {
                ExpiresIn = TimeSpan.FromMinutes(10), // from the publish, on the app's clock: an absolute date on the wire
                Retries = 3,
                RetryInterval = TimeSpan.FromSeconds(60), // sent as timeout, whole seconds
            }; // the id is drawn here and kept by the publish
            LogSent(logger, asset, change.Id);
            await app.PublishAsync(change, ct);
        });

        // progress of the changes this app sent: ControlChangeState.Ready, Sent, Processed, Applied, Failed, Rejected
        app.OnControlStatus((report, _) =>
        {
            if (status is not null && report.Resource is not null)
            {
                status[report.Resource] = report.State; // also report.StatusMessage, report.ControlChangeId
            }
            return Task.CompletedTask;
        });
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "control change rejected: {Target} {Value} outside [{Low}, {High}] (change {Change})")]
    private static partial void LogRejected(ILogger logger, Krn target, double value, double low, double high, string? change);

    [LoggerMessage(Level = LogLevel.Information, Message = "control change applied: {Target} {Value} (change {Change})")]
    private static partial void LogApplied(ILogger logger, Krn target, double value, string? change);

    [LoggerMessage(Level = LogLevel.Warning, Message = "pressure above limit, setpoint sent: asset={Asset} control_change_id={Id}")]
    private static partial void LogSent(ILogger logger, string asset, Guid id);
}
```
`From = new ValuePoint(value, timestamp)` on the change records the stream's value when the change was created ("from 750 to 800" in the UI; `value` is a `JsonElement`, `JsonSerializer.SerializeToElement(750.0)`). Set it only when the app reads the commanded stream back (declared under `data_streams.inputs` as well; keep its last `NumberData` per asset in a filtered handler on that name); never invent it. Test: publish the commanded stream's reading first, then the excursion, and assert `change.From!.Value.GetDouble()` on the `ControlChange` output.

## Configuration and parameters
- `min_setpoint` / `max_setpoint` bound the commands the app accepts on `valve_setpoint`; `max_pressure` and `safe_pump_speed` drive the standalone change. All are per asset, read on every message through `app.Configuration.Assets.TryGetValue(asset, out var info)`, then `info.Parameters.TryGetValue(name, out var value)` and `value.TryGetDouble(...)` (an asset the manifest does not name gets the fallback), so an operator edit (a new runtime manifest) applies to the next command or sample. A control change already sent keeps its value: nothing re-issues it.
- Expiry and retries are constants in the code; make them parameters when the request wants them tunable ([parameters.md](../parameters.md)).

## Test
```csharp
using System.Collections.Concurrent;
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly Dictionary<string, ParameterValue> Parameters = new()
    {
        ["min_setpoint"] = 0.0,
        ["max_setpoint"] = 100.0,
        ["max_pressure"] = 50.0,
        ["safe_pump_speed"] = 800.0,
    };

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    // FromAppYaml declares control_changes.inputs as input-cc and control_changes.outputs as output-cc
    private static KelvinAppTest Harness(ConcurrentDictionary<Krn, ControlChangeState>? status = null) =>
        new(app => App.Configure(app, NullLogger.Instance, status), ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-01", Parameters).Build());

    /// <summary>A setpoint as the platform delivers it: a plain data message whose trace id is the change's id.</summary>
    private static NumberData Setpoint(Guid changeId, double value) =>
        new(new AssetDatastreamKrn("pump-01", "valve_setpoint"), value) { TraceId = changeId.ToString() };

    [Fact]
    public async Task SetpointsAreAcknowledgedAgainstTheLimits()
    {
        var applied = Guid.NewGuid();
        await using var harness = Harness();
        await harness.ConnectAsync(Ct);

        // the limit itself is inside
        harness.Publish([Setpoint(applied, 55.0), Setpoint(Guid.NewGuid(), 100.0), Setpoint(Guid.NewGuid(), 150.0)]);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        var acks = harness.GetOutputs(Filter.OfType<ControlChangeAck>());
        Assert.Equal([ControlChangeState.Applied, ControlChangeState.Applied, ControlChangeState.Rejected], acks.Select(a => a.State));
        Assert.Equal(applied, acks[0].ControlChangeId); // the setpoint's trace id
        Assert.Equal(new AssetDatastreamKrn("pump-01", "valve_setpoint"), acks[0].Resource);
    }

    [Fact]
    public async Task OnePressureExcursionSendsOneControlChange()
    {
        await using var harness = Harness();
        await harness.ConnectAsync(Ct);

        // at the limit is in band
        harness.Publish(new[] { 60.0, 65.0, 50.0, 60.0 }.Select(p => new NumberData(new AssetDatastreamKrn("pump-01", "pressure"), p)));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        var changes = harness.GetOutputs(Filter.OfType<ControlChange>());
        Assert.Equal(2, changes.Count);
        var change = changes[0];
        Assert.Equal(new AssetDatastreamKrn("pump-01", "pump_speed_setpoint"), change.Resource);
        Assert.Equal(800.0, change.Value.GetDouble());
        Assert.Equal(3, change.Retries);
        Assert.Equal(TimeSpan.FromSeconds(60), change.RetryInterval);
        Assert.Equal(TimeSpan.FromMinutes(10), change.ExpiresIn); // from the publish: absolute on the wire
    }

    [Fact]
    public async Task TheControlStatusIsRecorded()
    {
        var status = new ConcurrentDictionary<Krn, ControlChangeState>();
        var speed = new AssetDatastreamKrn("pump-01", "pump_speed_setpoint");
        await using var harness = Harness(status);
        await harness.ConnectAsync(Ct);

        harness.Publish(new ControlChangeStatus(speed, ControlChangeState.Applied) { ControlChangeId = Guid.NewGuid() });
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal(ControlChangeState.Applied, status[speed]);
    }
}
```

## Rules
- **Standalone wire shape.** `new ControlChange(resource, value)` takes an `AssetDatastreamKrn` and a `double` (finite, else `ArgumentException`), `bool`, `string` or `JsonElement`, and needs exactly one of `ExpiresIn` / `ExpiresAt`: `PublishAsync` throws `ArgumentException` naming the field otherwise. `ExpiresIn` counts from the publish on the app's clock (`app.TimeProvider`, virtual in the tests) and goes out as the absolute `expiration_date`; zero or negative throws `ArgumentOutOfRangeException` at the initializer. `RetryInterval` goes out as `timeout` in whole seconds (a fraction or a negative value throws `ArgumentOutOfRangeException`), `Retries` is zero or more; `Queueing = QueueingMode.Enqueue | Next | Immediate` when the request asks.
- **Ids.** The constructor draws the message id (random unless `Id = guid`); `PublishAsync` sends a copy that keeps it, the id the statuses carry as `ControlChangeId`: read `change.Id` before publishing. A `with` copy is a new message with a new id.
- **Who sees what.** The setpoint reaches `OnControlChange` as a plain `NumberData`, `BooleanData` or `StringData`: the SDK routes it there when the current manifest declares the datastream `input-cc` or `input-cc+output`, so tests declare it (`FromAppYaml` does; else `ManifestBuilder.AddControlChangeInput(name, dataType)`); undeclared, it goes to `OnData`. A filtered `app.On(Filter.Inputs(...))` handler sees it too. `setpoint.TraceId` is the change's id: log it. `new ControlChangeAck(setpoint, state)` answers on the setpoint's datastream (`ArgumentException` when that is not an asset datastream) and sets `ControlChangeId` from the trace id when it is a hyphenated GUID; it also takes `StatusMessage`, `Before` / `After` (`ValuePoint`) and `Metadata` initializers. Acknowledge with `Applied`, `Rejected` or `Failed`; never on a datastream the app receives no control changes on (the harness logs a warning). A `ControlChange` record never reaches an app this way: `Filter.OfType<ControlChange>()` matches what a sender publishes.
- **Status.** `OnControlStatus` receives `ControlChangeStatus`: `State`, a `ControlChangeState` (`Ready`, `Sent`, `Processed`, `Applied`, `Failed`, `Rejected`; `Unknown` for a state the SDK does not know), `StatusMessage`, `ControlChangeId` (`Guid?`), `Before` / `After`. It observes and needs no acknowledgement; the excursion guard is the `open` set above, from the app's own inputs. `open` is a plain set because only handlers touch it (one dispatcher, one message at a time); `status` is shared with the test, so it is concurrent.
- **`From`** is `new ValuePoint(value, timestamp, source)` (the source optional), sent as `payload.from`, standalone and inside a recommendation alike.
