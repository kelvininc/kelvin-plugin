# Data quality (C#)

The page is [../data-quality.md](../data-quality.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
A filtered handler publishes a stream-level score per sample; a second one consumes the platform's stale flags through `Filter.AssetDatastreamDataQuality()` and publishes an asset-level score. A quality message is a `NumberData` whose resource is a quality KRN.
```csharp
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        double Parameter(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        async Task ScoreTemperature(NumberData sample, CancellationToken cancellationToken)
        {
            if (sample.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var limit = Parameter(input.Asset, "max_temperature", 80.0);
            var confidence = sample.Value >= 0.0 && sample.Value <= limit ? 1.0 : 0.0;
            await app.PublishAsync(
                new NumberData(new AssetDatastreamDataQualityKrn(input.Asset, "temperature", "temperature_confidence"), confidence)
                {
                    Timestamp = sample.Timestamp, // the score describes the sample, not the moment it was processed
                },
                cancellationToken);
        }

        async Task WatchStaleFlags(NumberData flag, CancellationToken cancellationToken)
        {
            if (flag.Resource is not AssetDatastreamDataQualityKrn { DataQuality: "kelvin_stale_detection" } metric)
            {
                return; // every stream-level quality message lands here: filter by metric name
            }
            var stale = flag.Value > 0; // assumption: non-zero means the platform flagged the stream stale
            LogStaleDetection(logger, metric.Asset, metric.Datastream, stale);
            await app.PublishAsync(
                new NumberData(new AssetDataQualityKrn(metric.Asset, "asset_confidence"), stale ? 0.0 : 1.0) { Timestamp = flag.Timestamp },
                cancellationToken);
        }

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), ScoreTemperature);
        app.On(Filter.AssetDatastreamDataQuality().OfType<NumberData>(), WatchStaleFlags);
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "stale detection: asset={Asset} stream={Stream} stale={Stale}")]
    private static partial void LogStaleDetection(ILogger logger, string asset, string stream, bool stale);
}
```

## Configuration and parameters
`max_temperature` is read through `app.Configuration.Assets[asset].Parameters` (`TryGetValue`, then `TryGetDouble`) at each sample, so an edit scores the next one with the new value.

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly DateTimeOffset SampleTime = new(2026, 10, 1, 8, 0, 0, TimeSpan.Zero);

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static async Task<KelvinAppTest> ConnectAsync(double limit = 80.0)
    {
        // Inputs, outputs and the data_quality block come straight from app.yaml.
        var manifest = ManifestBuilder.FromAppYaml("app.yaml")
            .AddAsset("pump-001", new Dictionary<string, ParameterValue> { ["max_temperature"] = limit });
        var harness = new KelvinAppTest(App.Configure, manifest.Build());
        await harness.ConnectAsync(Ct);
        return harness;
    }

    private static async Task PublishAsync(KelvinAppTest harness, params Message[] messages)
    {
        harness.Publish(messages);
        await harness.RunUntilIdleAsync(cancellationToken: Ct); // deliveries land before the assertions
    }

    private static NumberData Temperature(double value) =>
        new(new AssetDatastreamKrn("pump-001", "temperature"), value) { Timestamp = SampleTime };

    /// <summary>A platform quality input: a NumberData whose resource is a quality KRN.</summary>
    private static NumberData PlatformMetric(string name, double value) =>
        new(new AssetDatastreamDataQualityKrn("pump-001", "temperature", name), value);

    private static List<NumberData> StreamScores(KelvinAppTest harness) =>
        [.. harness.GetOutputs(Filter.AssetDatastreamDataQuality().OfType<NumberData>())];

    private static List<NumberData> AssetScores(KelvinAppTest harness) =>
        [.. harness.GetOutputs(Filter.AssetDataQuality().OfType<NumberData>())];

    [Fact]
    public async Task ScoresEachSampleAgainstTheLimit()
    {
        await using var harness = await ConnectAsync();
        await PublishAsync(harness, Temperature(50.0), Temperature(80.0), Temperature(95.0), Temperature(-1.0));

        var scores = StreamScores(harness);
        Assert.Equal([1.0, 1.0, 0.0, 0.0], scores.Select(s => s.Value)); // the limit itself still scores 1
        Assert.Equal("krn:dqad:temperature_confidence:pump-001/temperature", scores[0].Resource.ToString());
        Assert.Equal(SampleTime, scores[0].Timestamp); // stamped with the sample it scores
    }

    [Fact]
    public async Task UsesPerAssetLimit()
    {
        await using var harness = await ConnectAsync(limit: 100.0);
        await PublishAsync(harness, Temperature(95.0));

        Assert.Equal([1.0], StreamScores(harness).Select(s => s.Value));
    }

    [Fact]
    public async Task StaleFlagLowersAssetConfidenceAndClears()
    {
        await using var harness = await ConnectAsync();
        await PublishAsync(harness, PlatformMetric("kelvin_stale_detection", 1.0));
        await PublishAsync(harness, PlatformMetric("kelvin_stale_detection", 0.0));

        var confidence = AssetScores(harness);
        Assert.Equal([0.0, 1.0], confidence.Select(s => s.Value));
        Assert.Equal(new AssetDataQualityKrn("pump-001", "asset_confidence"), confidence[0].Resource);
    }

    [Fact]
    public async Task OtherQualityMetricsAreIgnored()
    {
        await using var harness = await ConnectAsync();
        await PublishAsync(
            harness,
            PlatformMetric("kelvin_outlier_detection", 1.0),
            new NumberData(new AssetDataQualityKrn("pump-001", "kelvin_score"), 0.2));

        Assert.Empty(harness.Outputs);
    }

    [Fact]
    public async Task AFlagThatIsNotANumberIsSkipped()
    {
        var stale = new AssetDatastreamDataQualityKrn("pump-001", "temperature", "kelvin_stale_detection");
        await using var harness = await ConnectAsync();
        await PublishAsync(harness, new StringData(stale, "n/a"), PlatformMetric("kelvin_stale_detection", 1.0));

        Assert.Equal([0.0], AssetScores(harness).Select(s => s.Value));
    }
}
```

## Rules
- Publish with `new NumberData(new AssetDataQualityKrn(asset, name), value)` or `new AssetDatastreamDataQualityKrn(asset, stream, name)` (`{ Timestamp = time }` to stamp it); wire form `krn:dqasset:<name>:<asset>` and `krn:dqad:<name>:<asset>/<stream>`. The constructors check the names; `Krn.Parse(s)` gives the records `AssetDataQualityKrn` (`Asset`, `DataQuality`) and `AssetDatastreamDataQualityKrn` (`Asset`, `Datastream`, `DataQuality`).
- Consume with `app.On(Filter.DataQuality()...)`, or one kind with `Filter.AssetDataQuality()` / `Filter.AssetDatastreamDataQuality()`, narrowed with `.OfType<NumberData>()`; `DataQuality` on the resource is the metric name. `Filter.Inputs(...)` and `OnData` never see quality messages. A handler that throws is logged and the next message still arrives.
- The harness warns on its logger when the app publishes a metric its runtime manifest does not declare as an output of that asset, or of that datastream for `type: asset-datastream`: the platform drops it. `ManifestBuilder.FromAppYaml` writes the `data_quality` block, so a test manifest built from `app.yaml` declares the app's metrics.
- In tests, read the scores with `harness.GetOutputs(Filter.AssetDataQuality().OfType<NumberData>())` or `Filter.AssetDatastreamDataQuality()`.
