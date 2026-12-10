# Configuration: app-level settings (C#)

The page is [../configuration.md](../configuration.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
Read the configuration into one immutable value in `OnConnect`, and again in `OnConfiguration`, which runs when a later manifest changes it; log old and new when they differ, never restart, never block.
```csharp
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    /// <summary>The values the handlers read, replaced as a whole when the configuration changes.</summary>
    private sealed record Settings(string AlertPrefix, double MaxTemperature)
    {
        public static Settings Of(Configuration configuration) =>
            new(configuration.GetString("alert_prefix") ?? "ALERT", configuration.GetDouble("max_temperature") ?? 80.0);
    }

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        var settings = new Settings("ALERT", 80.0);

        void Apply(AppConfiguration configuration)
        {
            var old = settings;
            var current = Settings.Of(configuration.Configuration); // the whole new configuration, not a diff
            Volatile.Write(ref settings, current); // a task or timer reads it with Volatile.Read
            if (current != old)
            {
                LogConfiguration(logger, old, current);
            }
        }

        // Once connected, then whenever a later manifest changes it.
        app.OnConnect(_ =>
        {
            Apply(app.Configuration);
            return Task.CompletedTask;
        });
        app.OnConfiguration((configuration, _) =>
        {
            Apply(configuration);
            return Task.CompletedTask;
        });

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), async (reading, ct) =>
        {
            var current = settings;
            if (reading.Value > current.MaxTemperature && reading.Resource is AssetDatastreamKrn input)
            {
                var text = FormattableString.Invariant($"{current.AlertPrefix}: temperature {reading.Value:F1}");
                await app.PublishAsync(new StringData(input.WithDatastream("alert_message"), text), ct);
            }
        });
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "configuration: old={Old} new={Current}")]
    private static partial void LogConfiguration(ILogger logger, Settings old, Settings current);
}
```

## Configuration and parameters
The Code reads each key with a typed getter of `Configuration` and a fallback (`GetString("alert_prefix") ?? "ALERT"`) when connected (`OnConnect`) and takes an update in `OnConfiguration`; `app.Configuration.Configuration` is the newest anywhere else. `config.yaml` (a local run) and the flag are on [../configuration.md](../configuration.md).

## Test
```csharp
using System.Text.Json.Nodes;
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly AssetDatastreamKrn Temperature = new("pump-001", "temperature");

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    // FromAppYaml seeds the configuration from defaults.configuration; WithConfiguration replaces it whole.
    private static RuntimeManifest Manifest(JsonObject configuration) =>
        ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-001").WithConfiguration(configuration).Build();

    private static async Task<KelvinAppTest> ConnectAsync(RuntimeManifest manifest)
    {
        var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    [Fact]
    public async Task UsesTheConfiguration()
    {
        await using var harness = await ConnectAsync(Manifest(new JsonObject { ["alert_prefix"] = "HOT", ["max_temperature"] = 50.0 }));
        harness.Publish(new NumberData(Temperature, 60.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal(["HOT: temperature 60.0"], harness.GetStrings("alert_message"));
    }

    [Fact]
    public async Task ARuntimeEditAppliesWithoutRestart()
    {
        await using var harness = await ConnectAsync(Manifest(new JsonObject { ["alert_prefix"] = "ALERT", ["max_temperature"] = 80.0 }));
        harness.Publish(Manifest(new JsonObject { ["alert_prefix"] = "ALERT", ["max_temperature"] = 50.0 }));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
        harness.Publish(new NumberData(Temperature, 60.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal(["ALERT: temperature 60.0"], harness.GetStrings("alert_message"));
    }

    [Fact]
    public async Task AKeyTheConfigurationLacksTakesTheFallback()
    {
        await using var harness = await ConnectAsync(Manifest(new JsonObject { ["alert_prefix"] = "WARN" }));
        harness.Publish(new NumberData(Temperature, 80.0)); // the fallback limit, 80.0, is not exceeded
        harness.Publish(new NumberData(Temperature, 85.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal(["WARN: temperature 85.0"], harness.GetStrings("alert_message"));
    }
}
```

## Rules
- The first runtime manifest runs `OnConnect`, never `OnConfiguration`: read the configuration there (`app.Configuration`). A later manifest runs `OnConfiguration` only when it differs from the last one in any part (the configuration, an asset, a parameter or property edit, a datastream), so it can run with the configuration unchanged: compare with your own copy to log the old value. A manifest resent unchanged (a redeploy, a reconnect) runs neither. `KelvinAppTest` and `ManifestBuilder` never read `config.yaml`: a test sets the configuration with `.WithConfiguration(new JsonObject { ... })`, which replaces `defaults.configuration` whole.
- `Configuration` reads a key by path, nested keys joined by dots (`GetString("mqtt.host")`): `GetString`, `GetDouble` (an integer or a number), `GetInt64` (no fraction: `2.0` reads, `2.5` throws), `GetBoolean`; each returns `null` when the key is missing or JSON `null`, and throws `InvalidOperationException` when the value has another kind. `Get<T>(path, JsonTypeInfo<T>)` reads a sub-tree into a type of the app's, through its source-generated `JsonSerializerContext` (`Get<T>(path)` by reflection, `snake_case` keys onto PascalCase properties), and throws `KelvinException` when it does not fit; `Raw` is the whole section as a `JsonElement`. Keep the fallback equal to `defaults.configuration`.
- Handlers run one at a time, so a local only they touch needs nothing. A task, timer or schedule body runs beside them on the thread pool: a value written in a handler and read there is an immutable record swapped whole, written with `Volatile.Write` and read with `Volatile.Read`, as above.
