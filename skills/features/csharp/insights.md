# Insights (data tags) (C#)

The page is [../insights.md](../insights.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
A filtered handler tracks the episode per asset (open at the first sample above the limit, closed at the first sample at or below `limit - hysteresis`) and publishes one `Insight` when it ends; `OnInsight` keeps the last `maintenance` window per asset, and an episode that overlaps it is not published.
```csharp
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    /// <summary>An open episode: the time of its first sample above the limit, and its peak.</summary>
    public sealed class Episode(DateTimeOffset start, double peak)
    {
        public DateTimeOffset Start { get; } = start;

        public double Peak { get; set; } = peak;
    }

    /// <summary>The period of a received insight.</summary>
    public sealed record Window(DateTimeOffset Start, DateTimeOffset End)
    {
        public bool Overlaps(DateTimeOffset from, DateTimeOffset to) => from <= End && to >= Start; // each starts before the other ends
    }

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <param name="episodes">Asset to its open episode; a test passes its own to read it.</param>
    /// <param name="windows">Asset to its last maintenance window; the same.</param>
    public static void Configure(
        KelvinApp app, ILogger logger, Dictionary<string, Episode>? episodes = null, Dictionary<string, Window>? windows = null)
    {
        episodes ??= new();
        windows ??= new();

        double Parameter(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        async Task DetectOverheat(NumberData reading, CancellationToken cancellationToken)
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var limit = Parameter(asset, "max_temperature", 80.0);
            var hysteresis = Parameter(asset, "temperature_hysteresis", 2.0); // 0 turns it off
            episodes.TryGetValue(asset, out var episode);
            if (reading.Value > limit)
            {
                if (episode is null)
                {
                    episodes[asset] = new Episode(reading.Timestamp, reading.Value); // open the episode
                }
                else
                {
                    episode.Peak = Math.Max(episode.Peak, reading.Value);
                }
                return;
            }
            if (episode is null || reading.Value > limit - hysteresis)
            {
                return; // in band, or an open episode inside the hysteresis band: it stays open
            }
            episodes.Remove(asset);
            var end = reading.Timestamp; // message time, never DateTimeOffset.UtcNow: the sample that ended the episode
            if (windows.TryGetValue(asset, out var window) && window.Overlaps(episode.Start, end))
            {
                LogDuringMaintenance(logger, asset, episode.Start, end);
                return;
            }
            LogEpisode(logger, asset, episode.Start, end, episode.Peak);
            await app.PublishAsync(
                new Insight(new AssetKrn(asset), "overheat", episode.Start) // as declared under data_tags.outputs
                {
                    EndTime = end,
                    Description = FormattableString.Invariant($"temperature above {limit:F1}, peak {episode.Peak:F1}"),
                    Contexts = [new DatastreamKrn("temperature")], // datastream names, not asset/datastream pairs
                },
                cancellationToken);
        }

        Task OnInsight(Insight insight, CancellationToken cancellationToken)
        {
            if (insight.TagName != "maintenance" || insight.Resource is not AssetKrn { Asset: var asset })
            {
                return Task.CompletedTask; // every insight the app receives lands here: filter by name
            }
            if (insight.Acceptance == InsightAcceptance.Snoozed) // snoozed for this asset: do not act on it
            {
                LogSnoozed(logger, asset, insight.TagName);
                return Task.CompletedTask;
            }
            windows[asset] = new Window(insight.StartTime, insight.EndTime); // a received insight has an end
            LogMaintenance(logger, asset, insight.StartTime, insight.EndTime);
            return Task.CompletedTask;
        }

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), DetectOverheat);
        app.OnInsight(OnInsight);
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "overheat during maintenance, no insight: asset={Asset} start={Start} end={End}")]
    private static partial void LogDuringMaintenance(ILogger logger, string asset, DateTimeOffset start, DateTimeOffset end);

    [LoggerMessage(Level = LogLevel.Information, Message = "overheat episode: asset={Asset} start={Start} end={End} peak={Peak}")]
    private static partial void LogEpisode(ILogger logger, string asset, DateTimeOffset start, DateTimeOffset end, double peak);

    [LoggerMessage(Level = LogLevel.Information, Message = "skipping snoozed insight: asset={Asset} tag={Tag}")]
    private static partial void LogSnoozed(ILogger logger, string asset, string tag);

    [LoggerMessage(Level = LogLevel.Information, Message = "maintenance window: asset={Asset} start={Start} end={End}")]
    private static partial void LogMaintenance(ILogger logger, string asset, DateTimeOffset start, DateTimeOffset end);
}
```

## Configuration and parameters
The handler reads both parameters through `app.Configuration.Assets[asset].Parameters` (`TryGetValue`, then `TryGetDouble`) at each sample, so an edit applies to the next one and an open episode keeps its start.

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly DateTimeOffset T0 = new(2026, 1, 1, 0, 0, 0, TimeSpan.Zero);
    private readonly Dictionary<string, App.Episode> _episodes = new();
    private readonly Dictionary<string, App.Window> _windows = new();

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static Dictionary<string, ParameterValue> Parameters(double limit) =>
        new() { ["max_temperature"] = limit, ["temperature_hysteresis"] = 2.0 };

    private static ManifestBuilder Manifest() => ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-001", Parameters(80.0));

    private async Task<KelvinAppTest> ConnectAsync(ManifestBuilder manifest)
    {
        var harness = new KelvinAppTest(app => App.Configure(app, NullLogger.Instance, _episodes, _windows), manifest.Build());
        await harness.ConnectAsync(Ct);
        return harness;
    }

    private static DateTimeOffset At(double minutes) => T0.AddMinutes(minutes);

    /// <summary>(value, minutes) pairs with explicit timestamps: the insight's interval is asserted on.</summary>
    private static async Task PublishAsync(KelvinAppTest harness, string asset, params (double Value, double Minutes)[] samples)
    {
        harness.Publish(samples.Select(s => new NumberData(new AssetDatastreamKrn(asset, "temperature"), s.Value) { Timestamp = At(s.Minutes) }));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
    }

    /// <summary>An insight the platform delivers; acceptance is the platform's, set here by the initializer.</summary>
    private static async Task ReceiveAsync(KelvinAppTest harness, string tag, double start, double end, InsightAcceptance acceptance)
    {
        harness.Publish(new Insight(new AssetKrn("pump-001"), tag, At(start)) { EndTime = At(end), Acceptance = acceptance });
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
    }

    private static List<DateTimeOffset> Intervals(KelvinAppTest harness) =>
        [.. harness.GetOutputs(Filter.OfType<Insight>()).SelectMany(i => new[] { i.StartTime, i.EndTime })];

    [Fact]
    public async Task OnePerEpisode()
    {
        await using var harness = await ConnectAsync(Manifest());
        await PublishAsync(harness, "pump-001", (60.0, 0), (80.0, 1), (95.0, 2), (97.0, 3)); // at the limit is in band; then open
        Assert.Empty(harness.Outputs);
        Assert.Equal(At(2), _episodes["pump-001"].Start);
        await PublishAsync(harness, "pump-001", (60.0, 5)); // back in band: the episode ends

        var insight = Assert.Single(harness.GetOutputs(Filter.OfType<Insight>()));
        Assert.Equal(new AssetKrn("pump-001"), insight.Resource);
        Assert.Equal("overheat", insight.TagName);
        Assert.Equal([At(2), At(5)], Intervals(harness));
        Assert.Equal([new DatastreamKrn("temperature")], insight.Contexts);
        Assert.Equal("temperature above 80.0, peak 97.0", insight.Description);
    }

    [Fact]
    public async Task HysteresisKeepsOneEpisodeNearTheLimit()
    {
        await using var harness = await ConnectAsync(Manifest());
        await PublishAsync(harness, "pump-001", (81.0, 0), (79.0, 1), (81.0, 2), (77.9, 3), (95.0, 4), (60.0, 5)); // ends at or below 80 - 2
        Assert.Equal([At(0), At(3), At(4), At(5)], Intervals(harness));
    }

    [Fact]
    public async Task TwoAssetsKeepSeparateEpisodesAndLimits()
    {
        await using var harness = await ConnectAsync(Manifest().AddAsset("pump-002", Parameters(100.0)));
        await PublishAsync(harness, "pump-001", (95.0, 0));
        await PublishAsync(harness, "pump-002", (95.0, 0), (60.0, 5)); // below this asset's limit: no episode
        await PublishAsync(harness, "pump-001", (60.0, 5));
        Assert.Equal([new AssetKrn("pump-001")], harness.GetOutputs(Filter.OfType<Insight>()).Select(i => i.Resource));
    }

    [Fact]
    public async Task AMaintenanceInsightSuppressesAnOverlappingEpisode()
    {
        await using var harness = await ConnectAsync(Manifest());
        await ReceiveAsync(harness, "maintenance", 0, 60, InsightAcceptance.Accepted);
        await PublishAsync(harness, "pump-001", (95.0, 10), (60.0, 70)); // starts inside the window, ends after it
        await PublishAsync(harness, "pump-001", (95.0, 80), (60.0, 90)); // after the window: published
        Assert.Equal([At(80), At(90)], Intervals(harness));
    }

    [Fact]
    public async Task ASnoozedOrOtherInsightIsIgnored()
    {
        await using var harness = await ConnectAsync(Manifest());
        await ReceiveAsync(harness, "maintenance", 0, 60, InsightAcceptance.Snoozed);
        await ReceiveAsync(harness, "overheat", 0, 60, InsightAcceptance.Accepted);
        await PublishAsync(harness, "pump-001", (95.0, 10), (60.0, 20));
        Assert.Empty(_windows);
        Assert.Equal([At(10), At(20)], Intervals(harness));
    }
}
```

## Rules
- `new Insight(new AssetKrn(asset), tagName, startTime)` takes the asset, a tag name (blank: `ArgumentException`) and the start; without `EndTime` the insight is a point in time (its `EndTime` is the start); a `Description` over 256 characters (`Insight.MaxDescriptionLength`) is cut by its initializer, nothing rejects it; `Contexts` holds `DatastreamKrn`s only (the type says so). The published `Insight` is what lands in the harness's outputs (`Filter.OfType<Insight>()`: `TagName`, `StartTime`, `EndTime`, `Contexts`, `Description`).
- `app.OnInsight` receives every insight delivered to the app, whatever its name: filter on `TagName`. `Resource` is typed `Krn`: match `AssetKrn` for the asset. `Acceptance` is set by the platform (`InsightAcceptance.Accepted`, `Snoozed` while the tag is snoozed for the asset, `Unknown` for a value this SDK does not know, `null` when unset); a test sets it in the initializer, as `ReceiveAsync` does.
- Build the interval from `reading.Timestamp` or `app.TimeProvider.GetUtcNow()`, never `DateTimeOffset.UtcNow`; overlap is `from <= End && to >= Start`. Both handlers run on the dispatcher, one at a time, so the dictionaries need no lock. They are locals of `Configure` (or the test's): a restart forgets an open episode.
