using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

/// <summary>
/// Control change handler: a setpoint for valve_setpoint arrives in OnControlChange, is checked against the
/// asset's min_setpoint and max_setpoint, written to the equipment and acknowledged applied, rejected or
/// failed; an applied value is mirrored on valve_position.
/// </summary>
public static partial class App
{
    /// <summary>Writes a setpoint to the equipment (a PLC, Modbus, a vendor API); throws when the write fails.</summary>
    public delegate Task SetpointWriter(string asset, double value, CancellationToken cancellationToken);

    /// <summary>Registers the handler, logging nowhere: the tests' entry point.</summary>
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <summary>Registers the handler: <c>Program.cs</c> passes the app, a test the harness's.</summary>
    /// <param name="writer">The equipment; null logs each write instead (put the real one here).</param>
    public static void Configure(KelvinApp app, ILogger logger, SetpointWriter? writer = null)
    {
        ArgumentNullException.ThrowIfNull(app);
        ArgumentNullException.ThrowIfNull(logger);
        writer ??= (asset, value, _) =>
        {
            LogWritten(logger, asset, value);
            return Task.CompletedTask;
        };

        // A per-asset parameter of the current runtime manifest, or the fallback.
        double Parameter(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        // The acknowledgement on the setpoint's datastream: the state, the reason the operator reads, and the
        // change's id, which the constructor takes from the setpoint's trace id when it is a UUID (none otherwise:
        // a written valve is never left unanswered).
        Task Ack(DataMessage setpoint, ControlChangeState state, string reason, CancellationToken cancellationToken) =>
            app.PublishAsync(new ControlChangeAck(setpoint, state) { StatusMessage = reason }, cancellationToken).AsTask();

        async Task OnSetpoint(DataMessage setpoint, CancellationToken cancellationToken)
        {
            if (setpoint.Resource is not AssetDatastreamKrn target)
            {
                return; // a control change always arrives on an asset datastream
            }
            if (setpoint is not NumberData number)
            {
                await Ack(setpoint, ControlChangeState.Rejected, "not a number", cancellationToken);
                return;
            }
            var asset = target.Asset;
            var value = number.Value;
            var low = Parameter(asset, "min_setpoint", 0.0); // read on every setpoint: an edit applies at once
            var high = Parameter(asset, "max_setpoint", 100.0);
            if (!(low <= value && value <= high)) // the limits themselves are inside
            {
                LogRejected(logger, asset, value, low, high, setpoint.TraceId);
                await Ack(setpoint, ControlChangeState.Rejected, FormattableString.Invariant($"{value} outside [{low}, {high}]"), cancellationToken);
                return;
            }
            try
            {
                await writer(asset, value, cancellationToken);
            }
            catch (Exception e)
            {
                LogWriteFailed(logger, e, asset, value);
                await Ack(setpoint, ControlChangeState.Failed, "write failed: " + e.Message, cancellationToken);
                return;
            }
            await Ack(setpoint, ControlChangeState.Applied, "applied", cancellationToken);
            await app.PublishAsync(new NumberData(target.WithDatastream("valve_position"), value), cancellationToken);
        }

        app.OnControlChange(OnSetpoint);
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "setpoint written: asset={Asset} value={Value}")]
    private static partial void LogWritten(ILogger logger, string asset, double value);

    [LoggerMessage(Level = LogLevel.Warning, Message = "setpoint rejected: asset={Asset} value={Value} low={Low} high={High} change={Change}")]
    private static partial void LogRejected(ILogger logger, string asset, double value, double low, double high, string? change);

    [LoggerMessage(Level = LogLevel.Error, Message = "setpoint write failed: asset={Asset} value={Value}")]
    private static partial void LogWriteFailed(ILogger logger, Exception exception, string asset, double value);
}
