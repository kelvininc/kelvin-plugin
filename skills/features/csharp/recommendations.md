# Recommendations (C#)

The page is [../recommendations.md](../recommendations.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
```csharp
using System.Collections.Concurrent;
using System.Text.Json;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <param name="open">Asset -> its open recommendation's id (one per excursion); shared with the tests.</param>
    /// <param name="status">Setpoint datastream -> last control change state; shared with the tests.</param>
    public static void Configure(
        KelvinApp app,
        ILogger logger,
        ConcurrentDictionary<string, Guid>? open = null,
        ConcurrentDictionary<Krn, ControlChangeState>? status = null)
    {
        open ??= new ConcurrentDictionary<string, Guid>();

        double Number(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;
        bool Flag(string asset, string name) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetBoolean(out var flag) && flag;

        app.On(Filter.Inputs("motor_speed").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var speed = reading.Value;
            var maxSpeed = Number(asset, "max_speed", 1800.0); // per asset, current at every message
            var target = Number(asset, "target_speed", 1500.0);
            if (speed <= maxSpeed)
            {
                open.TryRemove(asset, out _); // back in band: the next excursion may recommend again
                return;
            }
            if (open.ContainsKey(asset))
            {
                return; // this excursion has its recommendation; nothing withdraws it, it lapses or is answered
            }
            // the asset, never a datastream; the type as declared under recommendations.outputs
            var recommendation = new Recommendation(new AssetKrn(asset), "speed_reduction")
            {
                Description = FormattableString.Invariant(
                    $"Motor speed {speed:F0} rpm exceeds {maxSpeed:F0} rpm; reduce the setpoint to {target:F0} rpm."),
                ExpiresIn = TimeSpan.FromHours(1), // from the publish: unanswered, the recommendation lapses
                Confidence = 3, // optional, 1 (low) to 4 (high)
                ControlChanges =
                [
                    new ControlChange(new AssetDatastreamKrn(asset, "speed_setpoint"), target) // under control_changes.outputs
                    {
                        ExpiresIn = TimeSpan.FromMinutes(10), // counted from acceptance, not from now
                        Retries = 3,
                        RetryInterval = TimeSpan.FromSeconds(60),
                    },
                ],
                Evidences = [new MarkdownEvidence(FormattableString.Invariant($"Observed **{speed:F0} rpm**, limit **{maxSpeed:F0} rpm**.")) { Title = "Why" }],
                Metadata = JsonSerializer.SerializeToElement(new { observed_speed = speed }), // a free JSON object
                AutoAccepted = Flag(asset, "closed_loop"), // the app's own switch; false when the request is silent
            };
            open[asset] = recommendation.Id; // drawn by the constructor, kept by the publish
            LogRecommended(logger, asset, speed, recommendation.Id);
            await app.PublishAsync(recommendation, ct);
        });

        // progress of a control change the platform runs for this app: ControlChangeState.Ready, Sent, Processed, Applied, Failed, Rejected
        app.OnControlStatus((report, _) =>
        {
            if (report.Resource is not null)
            {
                status?[report.Resource] = report.State;
                LogStatus(logger, report.Resource, report.State);
            }
            return Task.CompletedTask;
        });
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "speed above limit, recommendation sent: asset={Asset} speed={Speed} id={Id}")]
    private static partial void LogRecommended(ILogger logger, string asset, double speed, Guid id);

    [LoggerMessage(Level = LogLevel.Information, Message = "control change status: {Resource} {State}")]
    private static partial void LogStatus(ILogger logger, Krn resource, ControlChangeState state);
}
```

`Recommendation` (`Kelvin.Sdk`) members; the rules across fields are checked by `PublishAsync` (`ArgumentException` naming the field):

| Member | Notes |
| --- | --- |
| `new Recommendation(new AssetKrn(asset), "speed_reduction")` | required: an `AssetKrn` only, and the type declared under `recommendations.outputs` (blank: `ArgumentException`); reads back as `Resource`, `RecommendationType` |
| `ExpiresIn` / `ExpiresAt` | one of the two or neither (both: `ArgumentException` at publish); `ExpiresIn` counts from the publish on the app's clock (`app.TimeProvider`) and goes out as the absolute `expiration_date` |
| `Description` | what the operator reads: observed value, limit, proposed value |
| `Confidence` | 1 to 4, else `ArgumentOutOfRangeException` at the initializer |
| `ControlChanges` | `ControlChange` records: `ExpiresIn` goes out as `expiration_delta` in seconds, `ExpiresAt` as the date, neither inherits the recommendation's; `RetryInterval` is `timeout`; `Id` (only when set), `TraceId`, `From`, `Queueing` pass through |
| `CustomActions` | `CustomAction` records, each with exactly one expiration of its own, absolute: `ExpiresIn` counts from the publish, not from acceptance; `Id` (only when set), `TraceId` pass through |
| `Evidences` | [evidences.md](../evidences.md) |
| `Metadata` | a free JSON object (`JsonElement`); the platform's API can replace it later |
| `AutoAccepted` | `true` sends `state: auto_accepted`; the app's own switch, from its own parameter |
| `CustomIdentifier` | the app's own key (an external ticket id, an episode key) |
| `TraceId` | on the envelope and in the payload: correlation across the actions and their reports |

A work order inside the recommendation (declared as the note under app.yaml says): `CustomActions = [new CustomAction(new AssetKrn(asset), "work_order", $"Inspect {asset}") { ExpiresIn = TimeSpan.FromDays(7), Arguments = JsonSerializer.SerializeToElement(new { priority = "high" }), TraceId = $"{asset}/2026-10-08" }]` on the same initializer; the arguments satisfy `ui_schemas/work_order.json` and the trace id comes back on the report, the correlation key ([custom-actions.md](../custom-actions.md)).

## Configuration and parameters
- `max_speed`, `target_speed`, `closed_loop` are read at every message through `app.Configuration.Assets.TryGetValue(asset, ...)` and `info.Parameters.TryGetValue(name, ...)` (`TryGetDouble`, `TryGetBoolean`; the fallback when absent); an operator edit brings a new runtime manifest and the next sample uses the new value.
- `closed_loop` sets `AutoAccepted`; expiry, retries and confidence are constants in the code above ([parameters.md](../parameters.md) to make one tunable).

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
    private readonly ConcurrentDictionary<string, Guid> _open = new();
    private readonly ConcurrentDictionary<Krn, ControlChangeState> _status = new();

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    // FromAppYaml reads the IO, not defaults.parameters: give each asset its values
    private KelvinAppTest Harness(bool closedLoop) =>
        new(app => App.Configure(app, NullLogger.Instance, _open, _status), ManifestBuilder.FromAppYaml("app.yaml")
            .AddAsset("motor-01", new Dictionary<string, ParameterValue> { ["max_speed"] = 1800.0, ["target_speed"] = 1500.0, ["closed_loop"] = closedLoop })
            .Build());

    private static async Task<IReadOnlyList<Recommendation>> RunAsync(KelvinAppTest harness, params double[] speeds)
    {
        harness.Publish(speeds.Select(s => new NumberData(new AssetDatastreamKrn("motor-01", "motor_speed"), s)));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
        return harness.GetOutputs(Filter.OfType<Recommendation>());
    }

    [Fact]
    public async Task RecommendsOncePerExcursion()
    {
        await using var harness = Harness(closedLoop: false);
        await harness.ConnectAsync(Ct);

        var recommendations = await RunAsync(harness, 1900.0, 1950.0, 1800.0, 1900.0); // the limit is in band
        Assert.Equal(2, recommendations.Count);
        var first = recommendations[0];
        Assert.Equal(new AssetKrn("motor-01"), first.Resource);
        Assert.Equal("speed_reduction", first.RecommendationType);
        Assert.False(first.AutoAccepted); // not auto-accepted: no state at all
        Assert.Equal(3, first.Confidence);
        Assert.Equal(1900.0, first.Metadata!.Value.GetProperty("observed_speed").GetDouble());
        Assert.Equal(recommendations[1].Id, _open["motor-01"]); // the id read before publishing
        var change = Assert.Single(first.ControlChanges); // nested
        Assert.Equal(new AssetDatastreamKrn("motor-01", "speed_setpoint"), change.Resource);
        Assert.Equal(1500.0, change.Value.GetDouble());
        Assert.Equal(TimeSpan.FromMinutes(10), change.ExpiresIn); // a delta from acceptance on the wire
        Assert.Null(change.ExpiresAt);
        Assert.Equal(3, change.Retries);
        Assert.Equal(TimeSpan.FromSeconds(60), change.RetryInterval); // the wire's timeout
        Assert.Equal(["markdown"], first.Evidences.Select(e => e.EvidenceType));
    }

    [Fact]
    public async Task TheClosedLoopParameterAutoAccepts()
    {
        await using var harness = Harness(closedLoop: true);
        await harness.ConnectAsync(Ct);

        Assert.True((await RunAsync(harness, 1900.0))[0].AutoAccepted);
    }

    [Fact]
    public async Task TheControlStatusIsRecorded()
    {
        var setpoint = new AssetDatastreamKrn("motor-01", "speed_setpoint");
        await using var harness = Harness(closedLoop: false);
        await harness.ConnectAsync(Ct);

        harness.Publish(new ControlChangeStatus(setpoint, ControlChangeState.Applied) { ControlChangeId = Guid.NewGuid() });
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal(ControlChangeState.Applied, _status[setpoint]);
    }

    [Fact]
    public async Task ANestedChangeWithoutExpirationInheritsTheRecommendations()
    {
        await using var harness = Harness(closedLoop: false);
        await harness.ConnectAsync(Ct);
        var change = new ControlChange(new AssetDatastreamKrn("motor-01", "speed_setpoint"), 1500.0);
        var inherits = new Recommendation(new AssetKrn("motor-01"), "speed_reduction") { ExpiresIn = TimeSpan.FromHours(1), ControlChanges = [change] };

        Assert.True(await harness.App.PublishAsync(inherits, Ct)); // the change goes out with the recommendation's date
        var nested = Assert.Single(Assert.Single(harness.GetOutputs(Filter.OfType<Recommendation>())).ControlChanges);
        Assert.Null(nested.ExpiresIn); // the record keeps both null: the inherited date is on the wire only
        Assert.Null(nested.ExpiresAt);
        var nothingToInherit = inherits with { ExpiresIn = null };
        await Assert.ThrowsAsync<ArgumentException>(async () => await harness.App.PublishAsync(nothingToInherit, Ct));
        Assert.Throws<ArgumentOutOfRangeException>(() => inherits with { Confidence = 5 });
    }
}
```

## Rules
- **Expiration.** A nested `ControlChange` takes `ExpiresIn` (sent as a delta from acceptance), `ExpiresAt`, or neither and inherits the recommendation's date on the wire (the record keeps both null); with nothing to inherit, `PublishAsync` throws `ArgumentException` naming `Recommendation.ControlChanges[i]`.
- **What comes back.** `OnControlStatus` receives the `ControlChangeStatus` messages, `OnCustomActionReport` one `CustomActionReport` per action ([custom-actions.md](../custom-actions.md)); the C# SDK has no API client, so the recommendation's own state (`pending`, `accepted`, `rejected`) is not readable from the app.
- **Relative setpoints.** Keep the last setpoint per asset in a filtered handler on the setpoint stream (`app.On(Filter.Inputs("speed_setpoint").OfType<NumberData>(), ...)`); recommend nothing until one has been seen.
- **Ids.** The constructor draws the id (random unless `Id = guid`), and `PublishAsync` sends a copy that keeps it: keep `recommendation.Id` and publish that record (a `with` copy gets a new id). Nested control changes and custom actions carry an id on the wire only when the app sets `Id`, and a trace id only when it sets `TraceId`; the recommendation's own `TraceId` lands on the envelope and in the payload.
- **Threads.** One dispatcher runs the handlers one message at a time; state another body reads too (a timer that raises the recommendation, a test) is concurrent, as `open` and `status` above.
