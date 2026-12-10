# Parameters: per-asset tunable values (C#)

The page is [../parameters.md](../parameters.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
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
        var baselineSent = new HashSet<string>(); // assets whose baseline this app already wrote
        var lastParameters = new Dictionary<string, IReadOnlyDictionary<string, ParameterValue>>(); // to see an edit

        // A per-asset parameter of the newest runtime manifest, or the fallback (keep it equal to defaults.parameters).
        double Parameter(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var limit = Parameter(asset, "max_temperature", 80.0); // per message: the newest manifest's value
            var inAlert = reading.Value > limit;
            LogChecked(logger, asset, limit, inAlert);
            await app.PublishAsync(new BooleanData(input.WithDatastream("temperature_alert"), inAlert), ct);

            // The app writes a parameter, once per asset.
            if (Parameter(asset, "baseline_temperature", 0.0) == 0.0 && baselineSent.Add(asset))
            {
                var baseline = new AssetParameterKrn(asset, "baseline_temperature");
                await app.PublishAsync(
                    new ParameterUpdate([new ParameterChange(baseline, reading.Value, "learned from the first sample")]), // the comment is optional
                    ct);
            }
        });

        // Optional, to see an edit: keep the first manifest's parameters, then diff each change with them.
        app.OnConnect(_ =>
        {
            foreach (var asset in app.Configuration.Assets.Values)
            {
                lastParameters[asset.Name] = asset.Parameters;
            }
            return Task.CompletedTask;
        });
        app.OnConfiguration((configuration, _) =>
        {
            foreach (var asset in configuration.Assets.Values)
            {
                if (lastParameters.TryGetValue(asset.Name, out var old) && !SameValues(old, asset.Parameters))
                {
                    LogChanged(logger, asset.Name, Describe(old), Describe(asset.Parameters));
                }
                lastParameters[asset.Name] = asset.Parameters;
            }
            foreach (var removed in lastParameters.Keys.Except(configuration.Assets.Keys).ToList())
            {
                lastParameters.Remove(removed);
            }
            return Task.CompletedTask;
        });
    }

    // The dictionaries compare by reference: compare the values.
    private static bool SameValues(IReadOnlyDictionary<string, ParameterValue> a, IReadOnlyDictionary<string, ParameterValue> b) =>
        a.Count == b.Count && a.All(p => b.TryGetValue(p.Key, out var value) && value == p.Value);

    private static string Describe(IReadOnlyDictionary<string, ParameterValue> parameters) =>
        string.Join(", ", parameters.Select(p => p.Key + "=" + p.Value));

    [LoggerMessage(Level = LogLevel.Information, Message = "temperature checked: asset={Asset} limit={Limit} alert={Alert}")]
    private static partial void LogChecked(ILogger logger, string asset, double limit, bool alert);

    [LoggerMessage(Level = LogLevel.Information, Message = "parameters changed: asset={Asset} old=[{Before}] new=[{After}]")]
    private static partial void LogChanged(ILogger logger, string asset, string before, string after);
}
```

## Configuration and parameters
Each edit brings a new runtime manifest, and `app.Configuration` returns its snapshot from then on. The Code reads `app.Configuration.Assets.TryGetValue(asset, out var info) && info.Parameters.TryGetValue(name, out var value) && value.TryGetDouble(out var number)`, else the fallback, on every message, so an edit applies to the next message with no restart and no callback; `OnConfiguration` is for resetting state, not for caching the value.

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

    // FromAppYaml does not read defaults.parameters: set the asset's values explicitly.
    private static RuntimeManifest Manifest(double limit, double baseline) =>
        ManifestBuilder.FromAppYaml("app.yaml")
            .AddAsset("pump-001", new Dictionary<string, ParameterValue> { ["max_temperature"] = limit, ["baseline_temperature"] = baseline })
            .Build();

    private static async Task<KelvinAppTest> ConnectAsync(RuntimeManifest manifest)
    {
        var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    [Fact]
    public async Task UsesTheAssetParameter()
    {
        await using var harness = await ConnectAsync(Manifest(100.0, 0.0));
        harness.Publish(new NumberData(Temperature, 95.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([false], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task ARuntimeEditAppliesWithoutRestart()
    {
        await using var harness = await ConnectAsync(Manifest(100.0, 0.0));
        harness.Publish(Manifest(80.0, 0.0)); // a second manifest is a runtime parameter edit
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
        harness.Publish(new NumberData(Temperature, 95.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([true], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task WritesTheBaselineOnce()
    {
        await using var harness = await ConnectAsync(Manifest(100.0, 0.0));
        harness.Publish([new NumberData(Temperature, 70.0), new NumberData(Temperature, 72.0)]);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        var update = Assert.Single(harness.GetOutputs(Filter.OfType<ParameterUpdate>()));
        var change = Assert.Single(update.Changes); // one change per asset and parameter
        Assert.Equal(new AssetParameterKrn("pump-001", "baseline_temperature"), change.Parameter);
        Assert.Equal(70.0, change.Value.GetDouble());
        Assert.Equal("learned from the first sample", change.Comment);
    }

    [Fact]
    public async Task ALearnedBaselineIsNotWrittenAgain()
    {
        await using var harness = await ConnectAsync(Manifest(100.0, 65.0));
        harness.Publish(new NumberData(Temperature, 70.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Empty(harness.GetOutputs(Filter.OfType<ParameterUpdate>()));
    }
}
```

## Rules
- `app.Configuration.Assets` is the newest manifest's view of the assets; `info.Parameters` holds the declared parameters by name (an undeclared one is absent: the fallback applies). Keep the fallback equal to `defaults.parameters`, and never keep the value in a local to use later: a runtime edit would be missed.
- `ParameterValue` is a struct of one kind (`ValueKind`: `Boolean`, `Int64`, `Double`, `String`): `TryGetDouble` reads `80` or `80.0`, `TryGetInt64` the `Int64` kind only (`80.0` fails it), `TryGetBoolean`, `TryGetString`; each returns `false` for another kind, and `GetDouble()` and the other `Get…` throw `InvalidOperationException`, which the SDK logs and passes to `OnError` as the handler's failure (the rest of that handler's work on the message is lost; the other handlers still run). `==` compares kind and value: `80` and `80.0` differ.
- No asset-change callback: `OnConfiguration` gets the whole snapshot of a later manifest that changes anything (not of the first, which `OnConnect` reads), and does not say what changed; keep the last parameters per asset to diff them, value by value (`IReadOnlyDictionary` has no value equality). `AssetInfo` and its dictionaries are read-only; a new manifest brings new ones.
- The app writes parameters with `new ParameterUpdate([new ParameterChange(new AssetParameterKrn(asset, name), value, comment)])` (`comment` may be left out); one message sets several parameters on several assets, grouped per asset on the wire in the order the assets first appear. `value` is a `ParameterValue`: a `bool`, `long`, `double` or `string` converts implicitly (a NaN or infinite `double` throws `ArgumentException`). Write only declared parameters: `kelvin app validate` does not read the code. `new ParameterUpdate(new AppVersionKrn(app, version), changes)` targets another app version; the default is this app.
