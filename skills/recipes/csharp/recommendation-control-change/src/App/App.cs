using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

/// <summary>
/// Recommendation with an embedded control change: when motor_speed leaves its band, a speed_reduction
/// recommendation proposes a speed_setpoint lower than the current one (read back from the same stream), with
/// Markdown evidence; one per excursion, none within the per-asset cooldown, auto-accepted when closed_loop.
/// </summary>
public static partial class App
{
    /// <summary>How long the operator has to act; also the re-raise period while the speed stays out of band.</summary>
    public static readonly TimeSpan Expiration = TimeSpan.FromHours(1);

    /// <summary>Registers the handlers, logging nowhere: the tests' entry point.</summary>
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <summary>Registers the handlers: <c>Program.cs</c> passes the app, a test the harness's.</summary>
    public static void Configure(KelvinApp app, ILogger logger)
    {
        ArgumentNullException.ThrowIfNull(app);
        ArgumentNullException.ThrowIfNull(logger);
        var state = new Dictionary<string, AssetState>(); // per asset; handlers run one at a time

        AssetState StateOf(string asset) =>
            state.TryGetValue(asset, out var st) ? st : state[asset] = new AssetState();

        // Per-asset parameters of the current runtime manifest, or the fallback.
        double Number(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        bool Flag(string asset, string name) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetBoolean(out var flag) && flag;

        // The setpoint this app commands, read back so that a change can be relative to it.
        Task TrackSetpoint(NumberData reading, CancellationToken cancellationToken)
        {
            if (reading.Resource is AssetDatastreamKrn input)
            {
                StateOf(input.Asset).Setpoint = reading.Value;
            }
            return Task.CompletedTask;
        }

        async Task CheckSpeed(NumberData reading, CancellationToken cancellationToken)
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var speed = reading.Value;
            // Read on every message so that an operator edit applies at once.
            var maxSpeed = Number(asset, "max_speed", 1800.0);
            var reductionPercent = Number(asset, "speed_reduction_percent", 5.0);
            var hysteresis = Number(asset, "speed_hysteresis", 50.0); // back in band at or below max_speed - hysteresis
            var cooldown = TimeSpan.FromSeconds(Number(asset, "action_cooldown_seconds", 900.0)); // between two recommendations
            var st = StateOf(asset);

            if (speed <= maxSpeed - hysteresis)
            {
                st.Open = false; // back in band: the next excursion may recommend, after the cooldown
                return;
            }
            if (speed <= maxSpeed)
            {
                return; // inside the hysteresis band: no change either way
            }
            if (st.Setpoint is not { } setpoint)
            {
                LogNoSetpoint(logger, asset, speed);
                return; // nothing to recommend relative to; the next setpoint reading arms the asset
            }
            var now = app.TimeProvider.GetUtcNow(); // the harness's virtual clock in the tests
            if (st.RaisedAt is { } raisedAt)
            {
                var since = now - raisedAt;
                if (since < cooldown || (st.Open && since < Expiration))
                {
                    return; // too soon after the last one, or the one sent is still open
                }
            }

            var target = setpoint * (1 - reductionPercent / 100);
            st.Open = true;
            st.RaisedAt = now;
            LogRecommending(logger, asset, speed, maxSpeed, target);
            await app.PublishAsync(new Recommendation(new AssetKrn(asset), "speed_reduction") // under recommendations.outputs
            {
                Description = FormattableString.Invariant(
                    $"Motor speed {speed:F0} rpm exceeds {maxSpeed:F0} rpm; reduce the setpoint from {setpoint:F0} to {target:F0} rpm ({reductionPercent}% less)."),
                ControlChanges =
                [
                    new ControlChange(new AssetDatastreamKrn(asset, "speed_setpoint"), target) // under control_changes.outputs
                    {
                        ExpiresIn = TimeSpan.FromMinutes(10), // counted from the acceptance
                        Retries = 3,
                        RetryInterval = TimeSpan.FromSeconds(60),
                    },
                ],
                Evidences =
                [
                    new MarkdownEvidence(FormattableString.Invariant(
                        $"Observed **{speed:F0} rpm**, limit **{maxSpeed:F0} rpm**; setpoint **{setpoint:F0} rpm**.")) { Title = "Why" },
                ],
                ExpiresIn = Expiration, // counted from the publish, on the app's clock
                AutoAccepted = Flag(asset, "closed_loop"), // the app's own switch; false when the request is silent
            }, cancellationToken);
        }

        app.On(Filter.Inputs("speed_setpoint").OfType<NumberData>(), TrackSetpoint);
        app.On(Filter.Inputs("motor_speed").OfType<NumberData>(), CheckSpeed);
    }

    /// <summary>What the app keeps per asset.</summary>
    private sealed class AssetState
    {
        public double? Setpoint { get; set; } // the current speed_setpoint, read back; null until seen

        public bool Open { get; set; } // a recommendation went out during the current excursion

        public DateTimeOffset? RaisedAt { get; set; } // when, on the app's clock; null before the first one
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "speed above limit but no setpoint seen yet: asset={Asset} speed={Speed}")]
    private static partial void LogNoSetpoint(ILogger logger, string asset, double speed);

    [LoggerMessage(Level = LogLevel.Warning, Message = "speed above limit: asset={Asset} speed={Speed} max_speed={MaxSpeed} target={Target}")]
    private static partial void LogRecommending(ILogger logger, string asset, double speed, double maxSpeed, double target);
}
