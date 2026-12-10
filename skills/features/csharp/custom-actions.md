# Custom actions (C#)

The page is [../custom-actions.md](../custom-actions.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
The app tracks each work order's expiration on its own clock, `app.TimeProvider` (virtual under the harness, [timers-schedules-tasks.md](../timers-schedules-tasks.md)).
```csharp
using System.Text.Json;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static readonly TimeSpan Expiration = TimeSpan.FromDays(1); // how long the executor has to finish a work order

    /// <summary>A work order raised and not reported yet.</summary>
    public sealed record Pending(string Asset, DateTimeOffset ExpiresAt);

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    /// <param name="pending">Action id to its work order while no report came; a test passes its own to read it.</param>
    public static void Configure(KelvinApp app, ILogger logger, Dictionary<Guid, Pending>? pending = null)
    {
        pending ??= new();
        var covered = new HashSet<string>(); // assets whose excursion has a work order, open or done

        double Parameter(string asset, string name, double fallback) =>
            app.Configuration.Assets.TryGetValue(asset, out var info)
            && info.Parameters.TryGetValue(name, out var value)
            && value.TryGetDouble(out var number) ? number : fallback;

        async Task PublishStatus(string asset, string status, CancellationToken ct) =>
            await app.PublishAsync(new StringData(new AssetDatastreamKrn(asset, "work_order_status"), status), ct);

        async Task DropExpired(CancellationToken ct) // reports come at most once: forget work orders past their expiration
        {
            var now = app.TimeProvider.GetUtcNow();
            foreach (var (id, order) in pending.Where(entry => entry.Value.ExpiresAt <= now).ToList())
            {
                pending.Remove(id);
                covered.Remove(order.Asset); // outcome unknown: the next sample above the limit raises again
                LogExpired(logger, order.Asset, id);
                await PublishStatus(order.Asset, "expired", ct);
            }
        }

        async Task CheckVibration(NumberData reading, CancellationToken ct)
        {
            await DropExpired(ct);
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var limit = Parameter(asset, "max_vibration", 5.0);
            if (reading.Value <= limit)
            {
                covered.Remove(asset); // back in band: the next excursion gets its own work order
                return;
            }
            if (!covered.Add(asset))
            {
                return;
            }
            var expiresAt = app.TimeProvider.GetUtcNow() + Expiration; // computed once and kept: the app drops the order then
            var order = new CustomAction(
                new AssetKrn(asset),
                "work_order", // as declared under custom_actions.outputs
                FormattableString.Invariant($"Inspect {asset}: vibration {reading.Value:F1} mm/s"))
            {
                ExpiresAt = expiresAt,
                // must satisfy ui_schemas/work_order.json
                Arguments = JsonSerializer.SerializeToElement(new Dictionary<string, string> { ["priority"] = "high", ["equipment_id"] = asset }),
            }; // the constructor draws the id the report comes back with
            pending[order.Id] = new Pending(asset, expiresAt); // record before publishing
            LogRaised(logger, asset, reading.Value, limit);
            await app.PublishAsync(order, ct); // true means it left the app, not that a ticket exists
            await PublishStatus(asset, "open", ct); // the outcome comes from the report
        }

        async Task OnWorkOrderReport(CustomActionReport report, CancellationToken ct)
        {
            if (!pending.Remove(report.ActionId, out var order))
            {
                return; // created before a restart, already expired here, or delivered twice
            }
            LogEnded(logger, order.Asset, report.State, report.Response?.GetRawText());
            if (report.State == CustomActionState.Failed)
            {
                covered.Remove(order.Asset); // nothing was done: the next sample above the limit raises again
            }
            await PublishStatus(order.Asset, Status(report.State), ct);
        }

        async Task ExecuteAction(CustomAction action, CancellationToken ct) // one branch per custom_actions.inputs type
        {
            if (action.ActionType != "restart_pump") // the SDK delivers every type it receives, declared or not
            {
                LogUnknown(logger, action.ActionType, action.Resource);
                await app.PublishAsync(action.CreateResult(false, $"unknown action type {action.ActionType}"), ct);
                return;
            }
            CustomActionResult result;
            try
            {
                result = action.CreateResult(true, $"{action.ActionType} done", RestartPump(action));
            }
            catch (Exception e) when (e is not OperationCanceledException) // acknowledge a failure: the creator reads it in its report
            {
                LogFailed(logger, e, action.ActionType, action.Resource);
                result = action.CreateResult(false, $"{action.ActionType} failed: {e.Message}");
            }
            await app.PublishAsync(result, ct);
        }

        JsonElement RestartPump(CustomAction action)
        {
            // Do the work (PLC write, vendor API); throw when it fails. The return value is the creator's response.
            var reason = action.Arguments is { } arguments && arguments.TryGetProperty("reason", out var r) ? r.GetString() : null;
            LogRestarted(logger, action.Resource, reason);
            return JsonSerializer.SerializeToElement(new Dictionary<string, bool> { ["restarted"] = true });
        }

        app.On(Filter.Inputs("vibration").OfType<NumberData>(), CheckVibration);
        app.OnCustomActionReport(OnWorkOrderReport); // one per created action, terminal state, at most once
        app.OnCustomAction(ExecuteAction); // the platform asks this app to run an action (custom_actions.inputs)
    }

    private static string Status(CustomActionState state) => state switch
    {
        CustomActionState.Completed => "completed",
        CustomActionState.Failed => "failed",
        CustomActionState.Cancelled => "cancelled",
        _ => "unknown",
    };

    [LoggerMessage(Level = LogLevel.Warning, Message = "vibration above limit, work order raised: asset={Asset} value={Value} limit={Limit}")]
    private static partial void LogRaised(ILogger logger, string asset, double value, double limit);

    [LoggerMessage(Level = LogLevel.Warning, Message = "work order expired without a report: asset={Asset} action_id={ActionId}")]
    private static partial void LogExpired(ILogger logger, string asset, Guid actionId);

    [LoggerMessage(Level = LogLevel.Information, Message = "work order ended: asset={Asset} state={State} response={Response}")]
    private static partial void LogEnded(ILogger logger, string asset, CustomActionState state, string? response);

    [LoggerMessage(Level = LogLevel.Warning, Message = "unknown custom action type: {Type} on {Resource}")]
    private static partial void LogUnknown(ILogger logger, string type, Krn? resource);

    [LoggerMessage(Level = LogLevel.Error, Message = "custom action failed: {Type} on {Resource}")]
    private static partial void LogFailed(ILogger logger, Exception exception, string type, Krn? resource);

    [LoggerMessage(Level = LogLevel.Information, Message = "pump restarted: resource={Resource} reason={Reason}")]
    private static partial void LogRestarted(ILogger logger, Krn? resource, string? reason);
}
```
`CustomActionReport` (what `OnCustomActionReport` receives): `ActionId` (the correlation key of a standalone action), `ActionType`, `Title`, `State` (`Completed`, `Failed`, `Cancelled` on a report; the enum also has `Pending`, `Ready`, `InProgress`, and `Unknown` for a state this SDK does not know), `ExpiresAt`, `CreatedAt` / `CreatedBy` / `UpdatedAt` / `UpdatedBy` (audit times and KRN strings), `Description`, `Arguments` (the action's payload: a key put there correlates too), `Response` (`null` when the executor reported none), `FailureReason` (`None`, `Other`, `ReportedFailed`, `Expired`, `Lost`, `ExecutorGone`, `Unknown`), `StatusMessage`, `StatusLogs`, `ActionTimestamp`, and `ActionTraceId` (the trace id set on the action).

## Configuration and parameters
- `max_vibration` is per asset, read through `app.Configuration.Assets[asset].Parameters` (`TryGetValue`, then `TryGetDouble`) at every sample; an operator edit (a new runtime manifest) applies to the next sample and changes nothing about a work order already raised.
- `Expiration` and the work order's `priority` are constants; make them parameters when the request wants them tunable ([parameters.md](../parameters.md)). A minimum time between two work orders for one asset is the `action_cooldown_seconds` guard of [publish-guard.md](../publish-guard.md).

## Test
```csharp
using System.Text.Json;
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly AssetKrn Pump = new("pump-01");
    private readonly Dictionary<Guid, App.Pending> _pending = new();

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static JsonElement Json(string text) => JsonElement.Parse(text);

    private async Task<KelvinAppTest> ConnectAsync()
    {
        // The SDK routes actions and reports by message type: the manifest's custom_actions are for the platform.
        var manifest = ManifestBuilder.FromAppYaml("app.yaml")
            .AddAsset("pump-01", new Dictionary<string, ParameterValue> { ["max_vibration"] = 5.0 })
            .Build();
        var options = new KelvinAppTestOptions { Start = new DateTimeOffset(2026, 1, 5, 8, 0, 0, TimeSpan.Zero) };
        var harness = new KelvinAppTest(app => App.Configure(app, NullLogger.Instance, _pending), manifest, options);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    private static async Task<IReadOnlyList<CustomAction>> VibrationAsync(KelvinAppTest harness, double value)
    {
        harness.Publish(new NumberData(new AssetDatastreamKrn("pump-01", "vibration"), value));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
        return harness.GetOutputs(Filter.OfType<CustomAction>());
    }

    private static CustomActionReport Report(KelvinAppTest harness, Guid actionId, CustomActionState state)
    {
        var now = harness.TimeProvider.GetUtcNow(); // what the platform fills; a test adds what the executor reported
        return new CustomActionReport(Pump, actionId, "work_order", "Inspect", state)
        {
            ExpiresAt = now + App.Expiration,
            CreatedAt = now,
            CreatedBy = "krn:user:tester",
            UpdatedAt = now,
            UpdatedBy = "krn:user:tester",
        };
    }

    [Fact]
    public async Task OneWorkOrderPerExcursionWithItsId()
    {
        await using var harness = await ConnectAsync();
        Assert.Empty(await VibrationAsync(harness, 5.0)); // at the limit is in band
        var orders = await VibrationAsync(harness, 7.0);
        var raisedAt = harness.TimeProvider.GetUtcNow();
        Assert.Single(await VibrationAsync(harness, 8.0)); // same excursion: nothing new
        var order = orders[0];
        Assert.Equal("work_order", order.ActionType);
        Assert.Equal<Krn?>(Pump, order.Resource);
        Assert.True(JsonElement.DeepEquals(Json("""{"priority":"high","equipment_id":"pump-01"}"""), order.Arguments!.Value));
        Assert.Equal(raisedAt + App.Expiration, order.ExpiresAt); // the app's clock, not the wall clock
        Assert.Equal([order.Id], _pending.Keys); // the id on the wire is the one the app keeps
        Assert.Equal(["open"], harness.GetStrings("work_order_status"));
    }

    [Fact]
    public async Task ACompletedReportClosesItUntilTheNextExcursion()
    {
        await using var harness = await ConnectAsync();
        var orderId = (await VibrationAsync(harness, 7.0))[0].Id;
        var completed = Report(harness, orderId, CustomActionState.Completed) with { Response = Json("""{"ticket":"WO-17"}""") };
        harness.Publish(completed);
        harness.Publish(completed); // the SDK does not deduplicate: the handler does
        harness.Publish(Report(harness, Guid.NewGuid(), CustomActionState.Completed)); // not this app's
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
        Assert.Empty(_pending);
        Assert.Single(await VibrationAsync(harness, 8.0)); // same excursion, its work order is done
        await VibrationAsync(harness, 3.0); // back in band
        Assert.Equal(2, (await VibrationAsync(harness, 7.0)).Count); // a new excursion gets a new work order
        Assert.Equal(["open", "completed", "open"], harness.GetStrings("work_order_status"));
    }

    [Fact]
    public async Task AFailedReportRaisesAgainOnTheNextSample()
    {
        await using var harness = await ConnectAsync();
        var orderId = (await VibrationAsync(harness, 7.0))[0].Id;
        harness.Publish(Report(harness, orderId, CustomActionState.Failed) with { StatusMessage = "no technician" });
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
        Assert.Equal(2, (await VibrationAsync(harness, 8.0)).Count); // still above, nothing was done: raise again
        Assert.Equal(["open", "failed", "open"], harness.GetStrings("work_order_status"));
    }

    [Fact]
    public async Task AWorkOrderWithoutReportExpiresAndIsRaisedAgain()
    {
        await using var harness = await ConnectAsync();
        await VibrationAsync(harness, 7.0);
        await harness.AdvanceTimeAsync(App.Expiration / 2, Ct);
        Assert.Single(await VibrationAsync(harness, 8.0)); // still open
        await harness.AdvanceTimeAsync(App.Expiration, Ct);
        var orders = await VibrationAsync(harness, 8.0); // expired without a report: dropped, raised again
        Assert.Equal(2, orders.Count);
        Assert.Equal([orders[1].Id], _pending.Keys);
        Assert.Equal(["open", "expired", "open"], harness.GetStrings("work_order_status"));
    }

    [Fact]
    public async Task AnActionSentToTheAppIsAnswered()
    {
        var restart = new CustomAction(Pump, "restart_pump", "Restart") { ExpiresIn = TimeSpan.FromMinutes(5), Arguments = Json("""{"reason":"stall"}""") };
        var unknown = new CustomAction(Pump, "open_valve", "Open") { ExpiresIn = TimeSpan.FromMinutes(5) };
        await using var harness = await ConnectAsync();
        harness.Publish(restart); // what the platform sends
        harness.Publish(unknown);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        var results = harness.GetOutputs(Filter.OfType<CustomActionResult>());
        Assert.Equal([true, false], results.Select(r => r.Success));
        Assert.Equal(restart.Id, results[0].ActionId); // the result carries the action's id
        Assert.Equal("restart_pump done", results[0].ResultMessage);
        Assert.True(JsonElement.DeepEquals(Json("""{"restarted":true}"""), results[0].Response!.Value));
        Assert.Equal("unknown action type open_valve", results[1].ResultMessage);
    }
}
```

## Rules
- **Reports.** `app.OnCustomActionReport` receives each `CustomActionReport`: remove the pending entry by `ActionId` and ignore an id that is not pending; `DropExpired` forgets entries at the action's own expiration. `Response` may be `null` even when `Completed`.
- **Correlation.** Standalone: the constructor draws `Id` (or `Id = guid` in the initializer chooses it; a `with` copy gets a new one), and `order.Id` comes back as the report's `ActionId`. Nested in a recommendation (`new Recommendation(...) { CustomActions = [new CustomAction(...)] }`) the id stays off the wire unless given (`Id = ...`): correlate on `TraceId` (the report's `ActionTraceId`) or a key in `Arguments`.
- **Outcome.** `await app.PublishAsync(order, ct)` returning `true` is the send, not the outcome; the outcome is the report.
- **Excursion guard.** A report closes the pending entry, it does not re-arm the trigger: guard on the excursion (`covered`, cleared back in band), or every report is followed by another work order on the next sample. `ExpiresIn` counts from the publish on `app.TimeProvider`, and the app never sees the date it gave: for an expiry the app tracks itself, compute `app.TimeProvider.GetUtcNow() + Expiration` once, set it as `ExpiresAt` and keep it.
- **Inputs.** `app.OnCustomAction` receives every `CustomAction` the platform sends, declared type or not (`ActionType`, `Title`, `Arguments`, `Resource`, `Id`, `TraceId`): answer an unknown type and a failure with `action.CreateResult(false, message)`. `action.CreateResult(success, message, response)` carries the action's resource, id and trace id, and `response` reaches the creator in its report; `new CustomActionResult(resource, actionId, success) { ResultMessage = ... }` builds one without the action in hand.
- **Constructors.** `new CustomAction(resource, actionType, title)`, with an optional `Description` (what the action does) in the initializer: a blank type is `ArgumentException`; exactly one of `ExpiresIn` and `ExpiresAt`, else `PublishAsync` throws `ArgumentException`; a zero or negative `ExpiresIn` is `ArgumentOutOfRangeException`. `Arguments` and `Response` are `JsonElement` objects (`ArgumentException` otherwise; `JsonSerializer.SerializeToElement` builds one). `new CustomActionReport(resource, actionId, actionType, title, state)`, for tests, takes the rest in its initializer, as `Report(...)` above.
- **Knobs.** An app that only creates work orders drops `custom_actions.inputs`, `restart_pump`, `ExecuteAction`, `RestartPump`, `ui_schemas/restart_pump.json` and the last test; one that only executes: [Execute only](../custom-actions.md#rules). For operator approval first, nest the action in a recommendation ([recommendations.md](../recommendations.md)). For "above the limit for N minutes, then a work order", start from [sustained-condition.md](../sustained-condition.md) and raise it where `CheckHold` raises the flag.
