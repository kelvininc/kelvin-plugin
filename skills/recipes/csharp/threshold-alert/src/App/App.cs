using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

/// <summary>
/// Threshold alert: each temperature reading is compared with the asset's max_temperature; the
/// temperature_alert flag and an alert_message go out when the state changes, not on every sample.
/// </summary>
public static partial class App
{
    /// <summary>Registers the handlers, logging nowhere: the tests' entry point.</summary>
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <summary>Registers the handlers: <c>Program.cs</c> passes the app, a test the harness's.</summary>
    public static void Configure(KelvinApp app, ILogger logger)
    {
        ArgumentNullException.ThrowIfNull(app);
        ArgumentNullException.ThrowIfNull(logger);
        var lastState = new Dictionary<string, bool>(); // per asset; handlers run one at a time

        // A per-asset parameter of the current runtime manifest, or the fallback.
        double Parameter(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        async Task CheckTemperature(NumberData reading, CancellationToken cancellationToken)
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var limit = Parameter(asset, "max_temperature", 80.0); // read on every reading: an edit applies at once
            var hysteresis = Parameter(asset, "temperature_hysteresis", 2.0); // 0 turns it off

            var known = lastState.TryGetValue(asset, out var last); // false before the asset's first reading
            // Raise above the limit; clear at or below limit - hysteresis, so a value hovering at the limit
            // does not flip the flag on every sample.
            var inAlert = reading.Value > (known && last ? limit - hysteresis : limit);
            if (known && last == inAlert)
            {
                return; // unchanged, nothing to publish
            }
            lastState[asset] = inAlert;

            LogChecked(logger, asset, reading.Value, limit, inAlert);
            var text = inAlert
                ? FormattableString.Invariant($"temperature {reading.Value:F1} above limit {limit:F1}")
                : "temperature back to normal";
            // The outputs describe the reading, not the moment it was processed: they keep its timestamp.
            await app.PublishAsync(
                new BooleanData(input.WithDatastream("temperature_alert"), inAlert) { Timestamp = reading.Timestamp },
                cancellationToken);
            await app.PublishAsync(
                new StringData(input.WithDatastream("alert_message"), text) { Timestamp = reading.Timestamp },
                cancellationToken);
        }

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), CheckTemperature);
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "temperature checked: asset={Asset} value={Value} limit={Limit} alert={Alert}")]
    private static partial void LogChecked(ILogger logger, string asset, double value, double limit, bool alert);
}
