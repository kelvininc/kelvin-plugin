# Sustained condition: above a limit for N minutes (C#)

The page is [../sustained-condition.md](../sustained-condition.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
A filtered handler starts a per-asset excursion at the first reading above the limit (arrival time on the app's clock) and ends it at the first reading at or below `limit - hysteresis`; a timer raises the alert once an excursion has lasted the per-asset hold. The timer raises, not the handler: a sensor that reports by exception sends nothing while the value is steady, so a check that runs only on readings could wait hours. One place raises, so an excursion alerts exactly once, stamped at its first reading's timestamp plus the hold (`CheckEvery` delays the publish, never the alert on the chart); the clear is stamped at the reading that ends it. The handler runs on the dispatcher and the timer beside it, so the state is read, written and published under one gate both await.
```csharp
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static readonly TimeSpan CheckEvery = TimeSpan.FromSeconds(10); // fixed at registration: keep it well below the shortest hold

    /// <summary>One asset's excursion, touched only under the gate.</summary>
    private sealed class AssetState
    {
        public long? StartedAt { get; set; } // app.TimeProvider.GetTimestamp() when the first reading arrived; null: no excursion
        public DateTimeOffset StartedTs { get; set; } // that reading's own timestamp: the alert is stamped StartedTs + hold
        public bool? Alert { get; set; } // the last published state; null until this process publishes one
    }

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        var state = new Dictionary<string, AssetState>();
        var gate = new SemaphoreSlim(1, 1); // the handler and the timer run concurrently: both await it

        double Number(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        async Task PublishAsync(string asset, bool alert, string text, DateTimeOffset ts, CancellationToken ct)
        {
            await app.PublishAsync(new BooleanData(new AssetDatastreamKrn(asset, "temperature_alert"), alert) { Timestamp = ts }, ct);
            await app.PublishAsync(new StringData(new AssetDatastreamKrn(asset, "alert_message"), text) { Timestamp = ts }, ct);
        }

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), TrackTemperature);
        app.AddTimer("check-hold", CheckEvery, CheckHold);

        async Task TrackTemperature(NumberData reading, CancellationToken ct)
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var limit = Number(asset, "max_temperature", 80.0);
            var hysteresis = Number(asset, "temperature_hysteresis", 2.0); // 0 turns it off
            await gate.WaitAsync(ct);
            try
            {
                if (!state.TryGetValue(asset, out var st))
                {
                    state[asset] = st = new AssetState();
                }
                // Starts above the limit, lasts until a reading drops to limit - hysteresis or below: noise around the
                // limit neither restarts the hold nor clears a raised alert.
                if (reading.Value > (st.StartedAt is null ? limit : limit - hysteresis))
                {
                    if (st.StartedAt is null)
                    {
                        st.StartedAt = app.TimeProvider.GetTimestamp();
                        st.StartedTs = reading.Timestamp;
                        LogStarted(logger, asset, reading.Value, limit);
                    }
                    return; // the timer raises once the excursion has lasted the hold
                }
                if (st.StartedAt is not null)
                {
                    LogEnded(logger, asset, reading.Value, limit, st.Alert);
                }
                st.StartedAt = null;
                if (st.Alert == false)
                {
                    return; // already published as normal
                }
                // Clears a raised alert; the first normal reading after a start also publishes the state once, so a
                // flag a previous run left raised does not stay up.
                st.Alert = false;
                await PublishAsync(asset, false, "temperature normal", reading.Timestamp, ct); // the outputs describe this reading
            }
            finally
            {
                gate.Release();
            }
        }

        async Task CheckHold(DateTimeOffset due, CancellationToken ct)
        {
            await gate.WaitAsync(ct);
            try
            {
                foreach (var (asset, st) in state)
                {
                    if (!app.Configuration.Assets.ContainsKey(asset) || st.Alert == true || st.StartedAt is not { } startedAt)
                    {
                        continue; // gone from the manifest, already raised, or no excursion
                    }
                    // Read per check: an edit applies at once.
                    var hold = TimeSpan.FromSeconds(Number(asset, "temperature_hold_seconds", 900.0));
                    if (app.TimeProvider.GetElapsedTime(startedAt) < hold)
                    {
                        continue;
                    }
                    st.Alert = true; // one raise per excursion
                    var limit = Number(asset, "max_temperature", 80.0);
                    LogRaised(logger, asset, limit, hold);
                    var text = FormattableString.Invariant($"temperature above {limit:F1} for {hold.TotalSeconds:F0} s");
                    await PublishAsync(asset, true, text, st.StartedTs + hold, ct); // where the hold elapsed, whatever CheckEvery is
                }
            }
            finally
            {
                gate.Release();
            }
        }
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "excursion started: asset={Asset} value={Value} limit={Limit}")]
    private static partial void LogStarted(ILogger logger, string asset, double value, double limit);

    [LoggerMessage(Level = LogLevel.Information, Message = "excursion ended: asset={Asset} value={Value} limit={Limit} alerted={Alerted}")]
    private static partial void LogEnded(ILogger logger, string asset, double value, double limit, bool? alerted);

    [LoggerMessage(Level = LogLevel.Warning, Message = "temperature above limit for the hold: asset={Asset} limit={Limit} hold={Hold}")]
    private static partial void LogRaised(ILogger logger, string asset, double limit, TimeSpan hold);
}
```

## Configuration and parameters
The handler and the timer read the three parameters through `app.Configuration.Assets[asset].Parameters` (with `TryGetValue` and `TryGetDouble`, a fallback otherwise) at each call; `CheckEvery` is fixed when `Configure` registers the timer.

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private const string Asset = "pump-001";
    private static readonly TimeSpan Hold = TimeSpan.FromSeconds(900); // temperature_hold_seconds in the test manifest

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static RuntimeManifest Manifest(Dictionary<string, ParameterValue>? overrides = null, params string[] assets)
    {
        var parameters = new Dictionary<string, ParameterValue>
        {
            ["max_temperature"] = 80.0,
            ["temperature_hysteresis"] = 2.0,
            ["temperature_hold_seconds"] = 900.0,
        };
        foreach (var (name, value) in overrides ?? [])
        {
            parameters[name] = value;
        }
        var builder = ManifestBuilder.FromAppYaml("app.yaml");
        foreach (var asset in assets.Length == 0 ? [Asset] : assets)
        {
            builder.AddAsset(asset, parameters);
        }
        return builder.Build();
    }

    private static async Task<KelvinAppTest> ConnectAsync(RuntimeManifest manifest)
    {
        var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    private static async Task<NumberData> PublishAsync(KelvinAppTest harness, double value, string asset = Asset)
    {
        // The harness stamps the copy it sends, not this object: set the timestamp to compare with it.
        var reading = new NumberData(new AssetDatastreamKrn(asset, "temperature"), value) { Timestamp = harness.TimeProvider.GetUtcNow() };
        harness.Publish(reading);
        await harness.RunUntilIdleAsync(cancellationToken: Ct); // deliver now, so the arrival time is this instant and not the next check
        return reading;
    }

    private static IReadOnlyList<BooleanData> Alerts(KelvinAppTest harness, string asset = Asset) =>
        harness.GetOutputs(Filter.Inputs("temperature_alert").And(Filter.Assets(asset)).OfType<BooleanData>());

    [Fact]
    public async Task AShortSpikeDoesNotAlert()
    {
        await using var harness = await ConnectAsync(Manifest(new() { ["max_temperature"] = 90.0 }));
        await PublishAsync(harness, 90.0); // the limit itself is in band; the first reading publishes normal once
        await PublishAsync(harness, 85.0); // above the default limit, below this asset's
        await PublishAsync(harness, 95.0); // the excursion starts
        await harness.RunUntilIdleAsync(Hold / 2, Ct);
        await PublishAsync(harness, 70.0); // ...and ends before the hold
        await harness.RunUntilIdleAsync(Hold * 2, Ct);
        Assert.Equal([false], harness.GetBooleans("temperature_alert", Asset));
    }

    [Fact]
    public async Task ASustainedExcursionAlertsOnceWithoutNewSamples()
    {
        await using var harness = await ConnectAsync(Manifest());
        var first = await PublishAsync(harness, 95.0); // the only sample: the timer raises, not the handler
        await harness.RunUntilIdleAsync(Hold - App.CheckEvery, Ct);
        Assert.Empty(harness.GetBooleans("temperature_alert", Asset));
        await harness.RunUntilIdleAsync(App.CheckEvery, Ct); // the check at exactly the hold
        Assert.Equal([true], harness.GetBooleans("temperature_alert", Asset));
        await PublishAsync(harness, 96.0); // still high: nothing new
        await harness.RunUntilIdleAsync(Hold * 2, Ct);

        Assert.Equal([true], harness.GetBooleans("temperature_alert", Asset));
        Assert.Equal(first.Timestamp + Hold, Alerts(harness)[0].Timestamp); // where the hold elapsed
        Assert.Equal(["temperature above 80.0 for 900 s"], harness.GetStrings("alert_message"));
    }

    [Fact]
    public async Task HysteresisThenTheFallingEdgeClearsOnceAndANewExcursionAlertsAgain()
    {
        await using var harness = await ConnectAsync(Manifest());
        await PublishAsync(harness, 81.0);
        await PublishAsync(harness, 79.0); // above 80 - 2: the hold keeps running
        await harness.RunUntilIdleAsync(Hold + App.CheckEvery, Ct);
        await PublishAsync(harness, 78.5); // inside the band: stays raised
        var back = await PublishAsync(harness, 77.9); // below the band: clears
        await PublishAsync(harness, 65.0); // still normal: nothing new
        await PublishAsync(harness, 95.0); // a second excursion waits for its own hold
        await harness.RunUntilIdleAsync(Hold + App.CheckEvery, Ct);

        Assert.Equal([true, false, true], harness.GetBooleans("temperature_alert", Asset));
        Assert.Equal(back.Timestamp, Alerts(harness)[1].Timestamp); // the clear describes its reading
        Assert.Equal("temperature normal", harness.GetOutputs(Filter.OfType<StringData>())[1].Value);
    }

    [Fact]
    public async Task AssetsAreIndependent()
    {
        await using var harness = await ConnectAsync(Manifest(null, "pump-001", "pump-002"));
        await PublishAsync(harness, 95.0, "pump-001");
        await harness.RunUntilIdleAsync(Hold / 2, Ct);
        await PublishAsync(harness, 95.0, "pump-002"); // starts half a hold later
        await harness.RunUntilIdleAsync(Hold / 2 + App.CheckEvery, Ct);
        Assert.Equal([true], harness.GetBooleans("temperature_alert", "pump-001"));
        Assert.Empty(harness.GetBooleans("temperature_alert", "pump-002"));
        await PublishAsync(harness, 70.0, "pump-001"); // clearing one leaves the other's excursion running
        await harness.RunUntilIdleAsync(Hold / 2, Ct);

        Assert.Equal([true, false], harness.GetBooleans("temperature_alert", "pump-001"));
        Assert.Equal([true], harness.GetBooleans("temperature_alert", "pump-002"));
    }

    [Fact]
    public async Task ARuntimeParameterEditApplies()
    {
        await using var harness = await ConnectAsync(Manifest());
        var first = await PublishAsync(harness, 95.0);
        await harness.RunUntilIdleAsync(Hold / 3, Ct);
        Assert.Empty(harness.GetBooleans("temperature_alert", Asset));
        // A second manifest is a runtime parameter edit: the operator shortens the hold mid-excursion.
        harness.Publish(Manifest(new() { ["temperature_hold_seconds"] = 450.0 }));
        await harness.RunUntilIdleAsync(Hold / 6 + App.CheckEvery, Ct);

        Assert.Equal([true], harness.GetBooleans("temperature_alert", Asset));
        Assert.Equal(first.Timestamp + Hold / 2, Alerts(harness)[0].Timestamp);
    }
}
```

## Rules
- The excursion starts above the limit (`>`, the limit itself is in band) and ends at or below `limit - hysteresis`; a hysteresis of 0 means any reading at or below the limit restarts the hold. For a low limit flip `>` to `<` and the band to `limit + hysteresis`. `CheckEvery` (10 s) stays well below the shortest hold.
- Two loops touch the state: the filtered handler `TrackTemperature` on the dispatcher, the timer `CheckHold` beside it on the thread pool. Both `await gate.WaitAsync(ct)` and release it in `finally`: a `lock` cannot be held across an `await`, and publishing under the gate keeps a raise and a clear of one asset in order. `app.PublishAsync` is safe from both. The first normal reading after a start publishes `false` once, which clears a flag a previous run left raised; the state lives in `Configure`'s locals, so an excursion running across a restart waits a full hold again.
- The arrival time comes from `app.TimeProvider.GetTimestamp()` and `GetElapsedTime(startedAt)` (monotonic, virtual under the harness) and the stamps from the readings' own timestamps (`Timestamp = ts` on the outputs; an output without one is stamped with the publish time): never `Stopwatch`, `Environment.TickCount64` or `DateTimeOffset.UtcNow`.
- Tests: `RunUntilIdleAsync(window, ct)` moves virtual time, the hold is never waited for; a second manifest is a runtime parameter edit. The harness stamps an unset `Timestamp` on the copy it sends, so a reading whose timestamp the test compares sets it from `harness.TimeProvider`.
- A work order or ticket on the alert is a `CustomAction` published where `CheckHold` raises ([custom-actions.md](../custom-actions.md)); a setpoint is a `Recommendation` ([recommendations.md](../recommendations.md)). For a hold over several inputs, keep the publish guard's per-asset cache and add `StartedAt` to its state ([publish-guard.md](../publish-guard.md)).
