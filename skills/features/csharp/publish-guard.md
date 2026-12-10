# Publish guard (multi-input decisions) (C#)

The page is [../publish-guard.md](../publish-guard.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
A filtered handler caches the latest message per input and asset on the dispatcher; a timer evaluates the guard beside it, so each asset's state is read and written under its own lock. Arrival times are on the app's clock, `app.TimeProvider` (virtual under the harness).
```csharp
using System.Collections.Concurrent;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static readonly TimeSpan Tick = TimeSpan.FromSeconds(60);
    private static readonly string[] Inputs = ["pump_running", "flow_rate"];

    /// <summary>One asset's cache and guard, read and written under its <see cref="Gate"/>.</summary>
    private sealed class AssetState
    {
        public Lock Gate { get; } = new();

        public Dictionary<string, DataMessage> Values { get; } = new(); // the latest message per input

        public Dictionary<string, long> SeenAt { get; } = new(); // arrival per input, app.TimeProvider.GetTimestamp()

        public bool Active { get; set; } // the condition held at the last evaluation (edge)

        public long? PublishedAt { get; set; } // the last publish, same clock (cooldown); null: never
    }

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        var state = new ConcurrentDictionary<string, AssetState>();
        var time = app.TimeProvider;

        Task DropRemovedAssets(AppConfiguration configuration, CancellationToken ct) // a changed manifest is whole: keep its assets only
        {
            foreach (var asset in state.Keys.Where(asset => !configuration.Assets.ContainsKey(asset)))
            {
                state.TryRemove(asset, out _);
            }
            return Task.CompletedTask;
        }

        Task CacheInput(DataMessage message, CancellationToken ct)
        {
            if (message.Resource is AssetDatastreamKrn input)
            {
                var st = state.GetOrAdd(input.Asset, _ => new AssetState());
                lock (st.Gate)
                {
                    st.Values[input.Datastream] = message;
                    st.SeenAt[input.Datastream] = time.GetTimestamp();
                }
            }
            return Task.CompletedTask;
        }

        async Task Evaluate(DateTimeOffset due, CancellationToken ct)
        {
            var now = time.GetTimestamp();
            foreach (var (asset, st) in state)
            {
                if (!app.Configuration.Assets.TryGetValue(asset, out var info))
                {
                    continue;
                }
                double Parameter(string name, double fallback) =>
                    info.Parameters.TryGetValue(name, out var value) && value.TryGetDouble(out var number) ? number : fallback;
                lock (st.Gate)
                {
                    if (!Inputs.All(st.Values.ContainsKey))
                    {
                        continue; // 1. complete
                    }
                    var maxAge = TimeSpan.FromSeconds(Parameter("max_input_age_seconds", 21600));
                    if (Inputs.Any(name => time.GetElapsedTime(st.SeenAt[name], now) > maxAge))
                    {
                        LogStale(logger, asset); // 2. fresh
                        continue;
                    }
                    var minFlow = Parameter("min_flow_rate", 5.0);
                    var flow = st.Values["flow_rate"] is NumberData number ? number.Value : double.NaN;
                    var condition = st.Values["pump_running"] is BooleanData { Value: true } && flow < minFlow;
                    var rising = condition && !st.Active;
                    st.Active = condition;
                    if (!condition)
                    {
                        continue; // 3. edge: nothing to publish while false
                    }
                    var cooldown = TimeSpan.FromSeconds(Parameter("action_cooldown_seconds", 3600));
                    if (!rising && st.PublishedAt is { } last && time.GetElapsedTime(last, now) < cooldown)
                    {
                        continue; // 4. cooldown
                    }
                    st.PublishedAt = now; // decide and record under the lock, publish after it
                    LogDryRun(logger, asset, flow, minFlow, rising);
                }
                await app.PublishAsync(new BooleanData(new AssetDatastreamKrn(asset, "dry_run_alert"), true), ct);
            }
        }

        app.OnConfiguration(DropRemovedAssets);
        app.On(Filter.Inputs(Inputs), CacheInput);
        app.AddTimer("evaluate", Tick, Evaluate);
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "skipped: stale input: asset={Asset}")]
    private static partial void LogStale(ILogger logger, string asset);

    [LoggerMessage(Level = LogLevel.Information, Message = "dry run: asset={Asset} flow_rate={Flow} min_flow={MinFlow} rising={Rising}")]
    private static partial void LogDryRun(ILogger logger, string asset, double flow, double minFlow, bool rising);
}
```

## Configuration and parameters
The three parameters are read through `app.Configuration.Assets[asset].Parameters` (`TryGetValue`, then `TryGetDouble`) at every evaluation (the timer above), so an edit applies at the next tick ([parameters.md](../parameters.md)).

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly TimeSpan AfterATick = App.Tick + TimeSpan.FromSeconds(1);

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static async Task<KelvinAppTest> ConnectAsync(Dictionary<string, ParameterValue>? parameters = null)
    {
        var manifest = ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-01", parameters).Build();
        var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    /// <summary>Every input of one asset back to back, as the platform delivers them.</summary>
    private static async Task BurstAsync(KelvinAppTest harness, double flow)
    {
        harness.Publish(new BooleanData(new AssetDatastreamKrn("pump-01", "pump_running"), true));
        harness.Publish(new NumberData(new AssetDatastreamKrn("pump-01", "flow_rate"), flow));
        await harness.RunUntilIdleAsync(cancellationToken: Ct); // the inputs land before the tick, so their arrival time is not the tick's
    }

    [Fact]
    public async Task ABurstPublishesExactlyOneOutput()
    {
        await using var harness = await ConnectAsync();
        await BurstAsync(harness, 1.0);
        await harness.RunUntilIdleAsync(AfterATick, Ct);
        Assert.Equal([true], harness.GetBooleans("dry_run_alert"));
    }

    [Fact]
    public async Task APersistingConditionRepublishesOncePerCooldown()
    {
        await using var harness = await ConnectAsync(new() { ["action_cooldown_seconds"] = 120.0 });
        await BurstAsync(harness, 1.0);
        for (var tick = 0; tick < 4; tick++) // ticks at 60, 120, 180, 240 s: publish at 60 (edge) and 180 (cooldown)
        {
            await harness.RunUntilIdleAsync(AfterATick, Ct);
        }
        Assert.Equal([true, true], harness.GetBooleans("dry_run_alert"));
    }

    [Fact]
    public async Task EachGuardHoldsOnItsOwn()
    {
        await using (var harness = await ConnectAsync()) // 1. complete: one input only
        {
            harness.Publish(new BooleanData(new AssetDatastreamKrn("pump-01", "pump_running"), true));
            await harness.RunUntilIdleAsync(AfterATick, Ct);
            Assert.Empty(harness.GetBooleans("dry_run_alert"));
        }
        await using (var harness = await ConnectAsync(new() { ["max_input_age_seconds"] = 30.0 })) // 2. fresh
        {
            await BurstAsync(harness, 1.0);
            await harness.RunUntilIdleAsync(AfterATick, Ct); // the inputs are 60 s old at the tick
            Assert.Empty(harness.GetBooleans("dry_run_alert"));
        }
        await using (var harness = await ConnectAsync()) // 3. the condition is false
        {
            await BurstAsync(harness, 5.0); // the limit itself is not below it
            await harness.RunUntilIdleAsync(AfterATick, Ct);
            Assert.Empty(harness.GetBooleans("dry_run_alert"));
        }
    }
}
```

## Rules
- **Asset lifecycle.** There is no asset-change callback: `app.OnConfiguration` gets each later manifest that changes anything, whole (`AppConfiguration.Assets`), so keep the assets it names and drop the others from the cache.
- **State is per process.** The C# SDK has no API client and no window pre-fill: history needed at start is not available to the app, so the guard starts empty and waits for every input again (check 1).
- **State shared by two loops.** The filtered handler runs on the dispatcher, the timer body beside it on the thread pool, at the same time. Each asset's `AssetState` is read and written only under `lock (st.Gate)`, the map is a `ConcurrentDictionary`, and `app.PublishAsync` is safe from both. A `lock` cannot hold across an `await`: decide and record under it (`PublishedAt` before the publish), then publish after it. Keep the locked section short, with no I/O or wait in it: the dispatcher waits for the lock, and with it every message behind it.
- Arrival times come from `app.TimeProvider.GetTimestamp()` and `GetElapsedTime(start, end)` (monotonic; virtual under the harness), never `Stopwatch` or `Environment.TickCount64`.
