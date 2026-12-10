# Evidences (C#)

The page is [../evidences.md](../evidences.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
```csharp
using System.Text.Json;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public const int History = 20; // samples per asset kept for the chart: bounded, the message is one JSON document

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        var recent = new Dictionary<string, Queue<double>>(); // asset -> last samples: the chart's data
        var open = new HashSet<string>(); // assets with an open recommendation: one per excursion

        app.On(Filter.Inputs("motor_speed").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var speed = reading.Value;
            var maxSpeed = app.Configuration.Assets.TryGetValue(asset, out var info)
                && info.Parameters.TryGetValue("max_speed", out var value)
                && value.TryGetDouble(out var limit) ? limit : 1800.0;
            if (!recent.TryGetValue(asset, out var samples))
            {
                recent[asset] = samples = new Queue<double>();
            }
            samples.Enqueue(speed);
            while (samples.Count > History)
            {
                samples.Dequeue();
            }
            if (speed <= maxSpeed)
            {
                open.Remove(asset);
                return;
            }
            if (!open.Add(asset))
            {
                return;
            }
            Evidence[] evidences =
            [
                new MarkdownEvidence(FormattableString.Invariant($"Observed **{speed:F0} rpm**, limit **{maxSpeed:F0} rpm**.")) { Title = "Why" },
                new LineChartEvidence // a Highcharts config from values the app holds; the axes are free JSON objects
                {
                    Title = "Motor speed vs limit",
                    XAxis = JsonSerializer.SerializeToElement(new { title = new { text = "sample" } }),
                    YAxis = JsonSerializer.SerializeToElement(new { title = new { text = "rpm" } }),
                    Series =
                    [
                        new ChartSeries("motor_speed", JsonSerializer.SerializeToElement(samples)),
                        new ChartSeries("max_speed", JsonSerializer.SerializeToElement(Enumerable.Repeat(maxSpeed, samples.Count))),
                    ],
                },
                // the platform charts the stored history over the window; the app fetches nothing
                new DataExplorerEvidence("Last hour", reading.Timestamp - TimeSpan.FromHours(1), reading.Timestamp,
                [
                    new DataExplorerSelector(new AssetDatastreamKrn(asset, "motor_speed")),
                    new DataExplorerSelector(new AssetDatastreamKrn(asset, "motor_speed")) { Aggregation = Aggregation.Mean, TimeBucket = "5m" },
                ]),
            ];
            LogAbove(logger, asset, speed);
            await app.PublishAsync(new Recommendation(new AssetKrn(asset), "speed_reduction")
            {
                Description = FormattableString.Invariant($"Motor speed {speed:F0} rpm exceeds {maxSpeed:F0} rpm."),
                ExpiresIn = TimeSpan.FromHours(1),
                Evidences = evidences, // any mix of the records below, in display order
            }, ct);
        });
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "speed above limit: asset={Asset} speed={Speed}")]
    private static partial void LogAbove(ILogger logger, string asset, double speed);
}
```
Every record (`Kelvin.Sdk.Evidence`, closed), what the operator sees with the recommendation, and the minimal form; every one takes an optional `Title` initializer (`DataExplorerEvidence` requires it, first):

| Record | Wire `type` | The operator sees | Minimal form |
| --- | --- | --- | --- |
| `MarkdownEvidence` | `markdown` | the text rendered as Markdown | `new MarkdownEvidence("Observed **1900 rpm**, limit **1800 rpm**.")` |
| `ImageEvidence` | `image` | the image, with the description as caption | `new ImageEvidence("https://files.example.com/motor-01.png") { Description = "IR camera", Timestamp = taken }` |
| `IframeEvidence` | `iframe` | the page embedded in a frame | `new IframeEvidence("https://dash.example.com/motor-01") { Title = "Vendor dashboard" }` |
| `LineChartEvidence` | `line-chart` | a Highcharts line chart | `new LineChartEvidence { Series = [new ChartSeries("motor_speed", data)] }` |
| `BarChartEvidence` | `bar-chart` | a Highcharts bar chart | `new BarChartEvidence { Series = [new ChartSeries("oil_rate", data)] }` |
| `DynacardEvidence` | `dynacard` | a line chart with the axes preset to position (inch) and load (lbs) | `new DynacardEvidence { Series = [new ChartSeries("card", pairs)] }` (`[[position, load], ...]`) |
| `ChartEvidence` | `chart` | any other Highcharts config, every option in the object | `new ChartEvidence(highchartsOptions) { Title = "Custom" }` |
| `DataExplorerEvidence` | `data-explorer` | the platform's data explorer on the window with the selected streams | `new DataExplorerEvidence("Last hour", start, end, [new DataExplorerSelector(new AssetDatastreamKrn("motor-01", "torque")) { Aggregation = Aggregation.Max, TimeBucket = "1m" }])` |

## Configuration and parameters
`max_speed` is read at every message through `app.Configuration.Assets.TryGetValue(asset, ...)` and `info.Parameters.TryGetValue("max_speed", ...)` (`TryGetDouble`, 1800 when absent); `History` (the chart depth) and the one-hour `DataExplorerEvidence` window are constants.

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    [Fact]
    public async Task TheRecommendationCarriesTheEvidences()
    {
        var manifest = ManifestBuilder.FromAppYaml("app.yaml")
            .AddAsset("motor-01", new Dictionary<string, ParameterValue> { ["max_speed"] = 1800.0 })
            .Build();
        await using var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);

        harness.Publish(new[] { 1700.0, 1750.0, 1900.0 }.Select(s => new NumberData(new AssetDatastreamKrn("motor-01", "motor_speed"), s)));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        var recommendation = Assert.Single(harness.GetOutputs(Filter.OfType<Recommendation>()));
        var evidences = recommendation.Evidences; // in the order given
        Assert.Equal(["markdown", "line-chart", "data-explorer"], evidences.Select(e => e.EvidenceType));
        var why = Assert.IsType<MarkdownEvidence>(evidences[0]);
        Assert.Contains("1900 rpm", why.Markdown);
        var chart = Assert.IsType<LineChartEvidence>(evidences[1]);
        Assert.Equal(["motor_speed", "max_speed"], chart.Series.Select(s => s.Name));
        Assert.Equal([1700.0, 1750.0, 1900.0], chart.Series[0].Data.EnumerateArray().Select(v => v.GetDouble()));
        Assert.Equal("sample", chart.XAxis.GetProperty("title").GetProperty("text").GetString()); // xAxis on the wire
        var explorer = Assert.IsType<DataExplorerEvidence>(evidences[2]);
        Assert.Equal(new AssetDatastreamKrn("motor-01", "motor_speed"), explorer.Selectors[1].Resource);
        Assert.Equal("5m", explorer.Selectors[1].TimeBucket);
        Assert.Equal(TimeSpan.FromHours(1), explorer.EndTime - explorer.StartTime);
    }

    [Fact]
    public void TheRecordsCheckWhatThePlatformWouldReject()
    {
        Assert.Throws<ArgumentException>(() => new IframeEvidence("ftp://files.example.com/x"));
        var speed = new AssetDatastreamKrn("motor-01", "motor_speed");
        Assert.Throws<ArgumentException>(() => new DataExplorerSelector(speed) { TimeBucket = "5 minutes" });
        Assert.Throws<ArgumentException>(() => new DataExplorerSelector(new AssetKrn("motor-01")));
    }
}
```

## Rules
- **Platform limit.** `ImageEvidence` and `IframeEvidence` take an absolute http(s) URL with a host, `DataExplorerSelector` a `TimeBucket` like `5m` (count plus `ns`, `us`, `µs`, `ms`, `s`, `m` or `h`) and an `AssetDatastreamKrn` or a data quality KRN: anything else throws `ArgumentException` at construction, inside the handler. `Aggregation` holds the platform's aggregations (`Mean`, `Max`, `Count`, `StandardDeviation`, ..., `None`); a `null` `Aggregation` sends no `agg`. A null title, URL or selector list throws `ArgumentNullException`. The SDK sets no size limit: bound the chart data per asset, as `History` does.
- On the message an evidence is `{"type": ..., "payload": {...}}`; the record's `EvidenceType` is the wire type and the harness gives the typed record back (`evidences[1]` is a `LineChartEvidence`); a type the SDK does not know reads as `UnknownEvidence` and is written back unchanged.
- Charts are Highcharts configs, as `JsonElement`s: `LineChartEvidence` and `BarChartEvidence` take `XAxis` and `YAxis` objects (`{}` by default; camelCase keys inside, as Highcharts spells them) and any other option in `Options`, written beside them; `new ChartSeries(name, data)` takes a JSON array of numbers or `[x, y]` pairs (anything else: `ArgumentException`) and a `Type`, which a line or bar chart fills with `line` or `bar` when unset. `DynacardEvidence` carries no axes: the platform presets them. Every chart takes an optional `Timestamp`. Build the JSON with `JsonSerializer.SerializeToElement(...)`; a non-object where an object is due throws `ArgumentException`.
- A data-explorer window comes from the reading (`reading.Timestamp`, stamped by the platform) or `app.TimeProvider.GetUtcNow()`, never `DateTimeOffset.UtcNow` in code a test drives on the virtual clock.
