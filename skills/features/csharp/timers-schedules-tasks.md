# Timers, schedules and tasks (C#)

The page is [../timers-schedules-tasks.md](../timers-schedules-tasks.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
Timers, schedules and tasks register on the app with a name and a body, in `Configure`, before it starts. A body that reads the time or waits uses the clock the app runs on, `app.TimeProvider` (the system clock in production, the harness's virtual one in tests), never `DateTimeOffset.UtcNow` or a plain `Task.Delay(d)`.
```csharp
using System.Globalization;
using Kelvin.Sdk;
using Kelvin.Sdk.Scheduling;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance);

    public static void Configure(KelvinApp app, ILogger logger)
    {
        var beats = new Dictionary<string, int>(); // the timer's loop only

        // First fire one period after the start; `due` is when the fire was due, not when it ran.
        app.AddTimer("heartbeat", TimeSpan.FromSeconds(60), async (due, ct) =>
        {
            foreach (var asset in app.Configuration.Assets.Keys) // bodies get no message: iterate the assets
            {
                beats[asset] = beats.GetValueOrDefault(asset) + 1;
                await app.PublishAsync(new NumberData(new AssetDatastreamKrn(asset, "heartbeat"), beats[asset]), ct);
            }
        });

        // UTC unless .InZone(...); `due` is the fire time, in the schedule's zone.
        app.AddSchedule("daily-report", Schedule.Daily().At("08:00"), async (due, ct) =>
        {
            var day = due.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            foreach (var asset in app.Configuration.Assets.Keys)
            {
                await app.PublishAsync(new StringData(new AssetDatastreamKrn(asset, "daily_report"), $"report {day}"), ct);
            }
        });

        app.AddTask("uptime", async ct =>
        {
            var started = app.TimeProvider.GetUtcNow();
            while (true)
            {
                // Virtual under the harness; the cancellation at close ends the task quietly: let it out.
                await Task.Delay(TimeSpan.FromSeconds(60), app.TimeProvider, ct);
                try
                {
                    var seconds = (app.TimeProvider.GetUtcNow() - started).TotalSeconds;
                    foreach (var asset in app.Configuration.Assets.Keys)
                    {
                        await app.PublishAsync(new NumberData(new AssetDatastreamKrn(asset, "uptime_seconds"), seconds), ct);
                    }
                }
                catch (Exception e) when (e is not OperationCanceledException) // per iteration: one failure skips a cycle
                {
                    LogCycleFailed(logger, e);
                }
            }
        });
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "uptime cycle failed")]
    private static partial void LogCycleFailed(ILogger logger, Exception exception);
}
```

## Configuration and parameters
A timer's period and a schedule are fixed when `Configure` registers them. A cadence the operator tunes is a task loop that re-reads `app.Configuration.Configuration.GetInt64("poll_interval_seconds") ?? 60` each cycle and waits with `await Task.Delay(TimeSpan.FromSeconds(seconds), app.TimeProvider, ct)` ([configuration.md](../configuration.md)); a per-asset cadence reads the asset's parameter the same way ([parameters.md](../parameters.md)).

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly DateTimeOffset Start = new(2026, 1, 5, 7, 59, 0, TimeSpan.Zero); // a minute before the report

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static KelvinAppTest Harness() =>
        new(App.Configure, ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-01").Build(), new KelvinAppTestOptions { Start = Start });

    [Fact]
    public async Task TheTimerFiresOncePerPeriod()
    {
        await using var harness = Harness();
        await harness.ConnectAsync(Ct);
        await harness.RunUntilIdleAsync(TimeSpan.FromSeconds(61), Ct); // a window above the 60 s period: one fire
        Assert.Equal([1.0], harness.GetNumbers("heartbeat"));
        await harness.RunUntilIdleAsync(TimeSpan.FromSeconds(61), Ct); // one more period
        Assert.Equal([1.0, 2.0], harness.GetNumbers("heartbeat"));
    }

    [Fact]
    public async Task TheScheduleFiresAtItsTime()
    {
        await using var harness = Harness();
        await harness.ConnectAsync(Ct);
        await harness.RunUntilIdleAsync(TimeSpan.FromSeconds(30), Ct);
        Assert.Empty(harness.GetStrings("daily_report")); // 07:59:30, not yet
        await harness.RunUntilIdleAsync(TimeSpan.FromMinutes(2), Ct);
        Assert.Equal(["report 2026-01-05"], harness.GetStrings("daily_report"));
    }

    [Fact]
    public async Task TheTaskLoopAdvancesOnTheVirtualClock()
    {
        await using var harness = Harness();
        await harness.ConnectAsync(Ct);
        await harness.RunUntilIdleAsync(TimeSpan.FromSeconds(61), Ct);
        Assert.Equal([60.0], harness.GetNumbers("uptime_seconds"));
        Assert.Equal(Start.AddSeconds(60), harness.TimeProvider.GetUtcNow()); // the clock stops at the last fire
    }
}
```

## Rules
- `AddTimer(name, period, body)`: the period is above zero (`ArgumentOutOfRangeException` at the call, so `Configure` throws, in every test too); the first fire is one period after the start, never at it. Fire n is due at the start plus n periods and the timer never drifts: the wait after a body is what is left until the next due time, so `due` is the clock's time when the fire is on time; a due time the body ran past (a body longer than the period) is skipped with a Warning, and the body never runs twice at once.
- `AddSchedule(name, Schedule, body)`: `Schedule.Daily()` (or `Weekdays()`, `Weekends()`, `Weekly(DayOfWeek.Monday, ...)`) `.At("08:00", "17:30")` (or `.At(new TimeOnly(8, 0))`), or `Schedule.Cron("0 8 * * MON-FRI")`, read in UTC unless `.InZone(TimeZoneInfo.FindSystemTimeZoneById("Europe/London"))`; `.EveryNth(n)` fires every n-th match, `.StartingAt(start)` anchors the count (a past one is fast-forwarded without firing). Every method returns a new `Schedule`: use the result. A bad `At` text throws `ArgumentException`, a bad cron `FormatException`, an unknown zone `TimeZoneNotFoundException` from `FindSystemTimeZoneById` (the chiseled image has no zone database: keep the Dockerfile's `COPY` of `/usr/share/zoneinfo`), days without `At` (or a cron that never matches) `ArgumentException` from `AddSchedule`: all while `Configure` runs. Matches missed while a body runs are skipped with a warning, never fired late; the first fire is the next match after the start.
- `AddTask(name, body)` runs its body once: a body that returns ends the task for good (logged at Information), one that throws is logged at Error and goes to `OnError`, so a loop catches per iteration. A timer or schedule body that throws is logged, goes to `OnError`, and the next fire runs. Names are unique and not blank across the three (`ArgumentException`).
- Every body runs as its own async loop on the thread pool, started after `OnConnect` on the first manifest and never restarted, beside the handlers: state it shares with a handler needs a concurrent collection or a lock (`beats` is the timer's alone). At close the timers and schedules stop firing, then the bodies' token is cancelled and they are awaited for 3/10 of `KelvinAppOptions.ShutdownTimeout` (3 s): pass `ct` to every wait and let the `OperationCanceledException` out (it ends the body quietly), never swallow it.
- Time comes from `app.TimeProvider`: `GetUtcNow()`, `GetTimestamp()`, `Task.Delay(d, app.TimeProvider, ct)`. `DateTimeOffset.UtcNow` reads the wall clock, not the virtual one, and `Task.Delay(d)` or `Thread.Sleep` waits real time: under the harness a body asleep that way keeps the app busy and the harness throws `KelvinTestException` after 5 s of real time.
- Tests: `new KelvinAppTestOptions { Start = ... }` pins the virtual clock; `RunUntilIdleAsync(window, ct)` advances to each pending timer within the window and stops at the last fire, `AdvanceTimeAsync(d, ct)` jumps in one go. Nothing is registered after the start (`InvalidOperationException`): no body can be added to a running app.
