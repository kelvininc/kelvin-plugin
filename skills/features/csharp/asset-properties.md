# Asset properties: platform metadata (C#)

The page is [../asset-properties.md](../asset-properties.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
```csharp
using System.Globalization;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        app.On(Filter.Inputs("temperature").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            // AssetInfo: properties, parameters, datastreams, title, type; Number is null when the platform has none
            if (!app.Configuration.Assets.TryGetValue(asset, out var info) || Number(info, "rated_temperature") is not { } rated)
            {
                LogNotSet(logger, asset, "rated_temperature");
                return; // no app-side default
            }
            if (reading.Value > rated)
            {
                var name = info.Title ?? asset; // Title is null when the platform sent none
                var text = FormattableString.Invariant($"{name}: temperature {reading.Value:F1} above rated {rated:F1}");
                await app.PublishAsync(new StringData(input.WithDatastream("alert_message"), text), ct);
            }
        });
    }

    /// <summary>A property as a number: an integer, a number, or text holding one; null when not set or not numeric.</summary>
    private static double? Number(AssetInfo asset, string name)
    {
        if (!asset.Properties.TryGetValue(name, out var value))
        {
            return null;
        }
        if (value.TryGetDouble(out var number)) // an Int64 or a Double
        {
            return number;
        }
        if (value.TryGetString(out var text) // typed as text on the platform
            && double.TryParse(text.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out number))
        {
            return number;
        }
        return null; // a boolean, a list, or text that is no number
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "property not set on the platform, skipping: asset={Asset} property={Property}")]
    private static partial void LogNotSet(ILogger logger, string asset, string property);
}
```

## Configuration and parameters
The Code reads `app.Configuration.Assets.TryGetValue(asset, out var info)` and `info.Properties.TryGetValue(name, out var value)` at decision time, so the next message uses an edited value; a missing key means not set, so log and skip rather than invent a value. A later manifest that changes anything reaches `OnConfiguration` as a whole snapshot: diff `info.Properties` with the last one kept, seeded in `OnConnect`, to react to an edit ([parameters.md](../parameters.md) shows the diff).

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly AssetDatastreamKrn Temperature = new("pump-001", "temperature");

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static RuntimeManifest Manifest(Dictionary<string, PropertyValue> properties) =>
        ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-001", properties: properties).Build();

    private static async Task<IReadOnlyList<string>> AlertsAsync(RuntimeManifest manifest, params RuntimeManifest[] edits)
    {
        await using var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);
        foreach (var edit in edits)
        {
            harness.Publish(edit); // a second manifest is a runtime property edit
            await harness.RunUntilIdleAsync(cancellationToken: Ct);
        }
        harness.Publish(new NumberData(Temperature, 95.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
        return harness.GetStrings("alert_message");
    }

    [Fact]
    public async Task UsesTheAssetProperty() =>
        Assert.Equal(["pump-001: temperature 95.0 above rated 90.0"], await AlertsAsync(Manifest(new() { ["rated_temperature"] = 90.0 })));

    [Fact]
    public async Task AMissingPropertySkipsTheDecision() =>
        Assert.Empty(await AlertsAsync(Manifest([])));

    [Fact]
    public async Task ARuntimeEditAppliesToTheNextMessage() =>
        Assert.Empty(await AlertsAsync(Manifest(new() { ["rated_temperature"] = 90.0 }), Manifest(new() { ["rated_temperature"] = 100.0 })));

    [Fact]
    public async Task APropertyTypedAsTextIsRead()
    {
        Assert.Single(await AlertsAsync(Manifest(new() { ["rated_temperature"] = "90" })));
        Assert.Empty(await AlertsAsync(Manifest(new() { ["rated_temperature"] = PropertyValue.FromList([90.0, 95.0]) }))); // a list is not a rating
    }
}
```

## Rules
- `flags.enable_runtime_update.resource_properties` is the platform's: the SDK does not act on it, and the harness applies whatever manifest a test publishes.
- Read a property from `info.Properties`, never `info.Parameters`: a property is not there, the lookup fails and the fallback applies silently.
- `AssetInfo` is a read-only view of the newest manifest: `Name`, `Krn`, `Title`, `AssetTypeName`, `AssetTypeTitle` (each `null` when the platform sent none: branch per equipment class on `AssetTypeName`), `Properties`, `Parameters`, `Datastreams` (by IO name: `DatastreamInfo` with `DatastreamName`, the platform datastream, `Unit`, `Way`, `IsInput`, `IsOutput`, `Configuration`). A runtime edit brings new ones: an `AssetInfo` kept across messages holds the old values, so look it up again.
- `PropertyValue` is a struct of one kind (`ValueKind`): the four scalar kinds it shares with `ParameterValue` (`Boolean`, `Int64`, `Double`, `String`) and `List` (`TryGetList`, items as `ParameterValue`). `TryGetDouble` reads an `Int64` or a `Double`, and each `TryGet…` returns `false` for another kind, where `GetDouble()` and the other `Get…` throw `InvalidOperationException`. A value typed as text on the platform arrives as a `String` even when it looks numeric: try both, as `Number` does.
- Tests: `AddAsset(name, parameters, properties)` sets them (a property may be a list, `PropertyValue.FromList`); `Title`, `AssetTypeName` and `AssetTypeTitle` cannot be set by `ManifestBuilder` and stay `null`, so code reading them needs a fallback.
