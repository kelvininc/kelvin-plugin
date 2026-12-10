# Health probes and HA leader election (C#)

The page is [../health-ha.md](../health-ha.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
`Kelvin.Sdk.Health.AppHealth` serves the probes, `Kelvin.Sdk.HighAvailability.LeaderElection` runs the election; both run beside the app, which touches neither: the app's code marks readiness (`OnConnect`, `OnDisconnect`) and starts and stops the election. `Configure` takes the pair after the logger. `Program.cs`, which this app replaces, creates the platform's pair with its logger factory (without one they log nowhere: no start line, no disabled-election or failed check-in warning), starts the probes and the election before the app, stops the election after it and disposes both; the tests pass a health that serves nothing and a disabled election.
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Health;
using Kelvin.Sdk.HighAvailability;
using Microsoft.Extensions.Logging;

namespace Kelvin.App;

public static partial class App
{
    public static void Configure(KelvinApp app, ILogger logger, AppHealth health, LeaderElection leader)
    {
        leader.OnPromoted(_ =>
        {
            LogPromoted(logger);
            return Task.CompletedTask;
        });
        leader.OnDemoted(_ =>
        {
            LogDemoted(logger);
            return Task.CompletedTask;
        });
        app.OnConnect(_ =>
        {
            health.MarkReady(); // the probe answers 503 "starting" until here
            return Task.CompletedTask;
        });
        app.OnDisconnect(_ =>
        {
            health.MarkNotReady("stopping"); // at close only: a lost connection is retried on its own
            return Task.CompletedTask;
        });

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), (reading, ct) =>
            // An exception escaping the body fails liveness for good (sticky): the platform restarts the app.
            health.RunCriticalAsync("check temperature", async token =>
            {
                if (reading.Resource is not AssetDatastreamKrn input)
                {
                    return;
                }
                if (leader.IsEnabled && !leader.IsLeader)
                {
                    return; // a follower stays warm and publishes nothing; off the platform the one replica acts
                }
                var limit = app.Configuration.Assets.TryGetValue(input.Asset, out var info)
                    && info.Parameters.TryGetValue("max_temperature", out var value) ? value.GetDouble() : 80.0;
                await app.PublishAsync(new BooleanData(input.WithDatastream("temperature_alert"), reading.Value > limit), token);
            }, ct));
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "promoted: this replica publishes")]
    private static partial void LogPromoted(ILogger logger);

    [LoggerMessage(Level = LogLevel.Information, Message = "demoted: this replica only listens")]
    private static partial void LogDemoted(ILogger logger);
}
```
```csharp src/App/Program.cs
using Kelvin.Sdk;
using Kelvin.Sdk.Health;
using Kelvin.Sdk.HighAvailability;
using Microsoft.Extensions.Logging;

namespace Kelvin.App;

internal static class Program
{
    private static async Task Main()
    {
        // One line per event on the console, with a UTC timestamp: what `kelvin workload logs` shows.
        using var loggers = LoggerFactory.Create(logging => logging.AddSimpleConsole(options =>
        {
            options.SingleLine = true;
            options.UseUtcTimestamp = true;
            options.TimestampFormat = "yyyy-MM-ddTHH:mm:ss.fffZ ";
        }));
        // Disposed in reverse order: the app first, then the election, then the probes.
        using var health = new AppHealth(loggerFactory: loggers); // binds KELVIN_HEALTH_PORT, injected by the platform; unset: a logged no-op
        await using var leader = new LeaderElection(loggerFactory: loggers); // identity from the KELVIN_* variables; missing: disabled, with one warning
        await using var app = new KelvinApp(loggerFactory: loggers);
        App.Configure(app, loggers.CreateLogger("App"), health, leader);
        health.Start(); // here, before RunAsync: the probes answer before the first manifest
        leader.Start(); // beside the app; disabled (off the platform), a no-op
        try
        {
            await app.RunAsync(); // returns after SIGTERM (or SIGINT) and the ordered close: exit code 0
        }
        finally
        {
            await leader.StopAsync(); // demotes at once instead of holding the lease until it runs out
        }
    }
}
```

## Configuration and parameters
Nothing at runtime: a watchdog window, when the app arms one, is `new AppHealth(new AppHealthOptions { Watchdog = window }, loggers)` in `Program.cs`; `new LeaderElection(loggerFactory: loggers)` takes its identity from the platform-injected `KELVIN_*` variables (`new LeaderElection(new LeaderElectionOptions { ClusterName = ..., WorkloadName = ..., AppName = ..., ApiAddress = ..., ApiPort = ... }, loggers)` sets them by hand for a run against a port-forwarded Leader API, `Resource = krn` contends something other than the app).

## Test
```csharp
using Kelvin.Sdk;
using Kelvin.Sdk.Health;
using Kelvin.Sdk.HighAvailability;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests : IAsyncDisposable
{
    private static readonly AssetDatastreamKrn Temperature = new("pump-001", "temperature");

    // The app's parts as a local run has them: a health that serves nothing, a disabled election.
    private readonly AppHealth _health = new(); // never started: no port is bound
    private readonly LeaderElection _leader = new(); // no KELVIN_* variables in a test run

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    public async ValueTask DisposeAsync()
    {
        await _leader.DisposeAsync();
        _health.Dispose();
    }

    private KelvinAppTest Harness(ParameterValue limit) =>
        new(app => App.Configure(app, NullLogger.Instance, _health, _leader),
            ManifestBuilder.FromAppYaml("app.yaml")
                .AddAsset("pump-001", new Dictionary<string, ParameterValue> { ["max_temperature"] = limit })
                .Build());

    [Fact]
    public async Task ReadyWhileConnectedAndLiveAfterWork()
    {
        Assert.Equal(new ProbeResult(false, "starting"), _health.CheckReady());
        await using (var harness = Harness(80.0))
        {
            await harness.ConnectAsync(Ct);
            Assert.Equal(new ProbeResult(true, "ok"), _health.CheckReady()); // the first manifest arrived
            harness.Publish(new NumberData(Temperature, 95.0));
            await harness.RunUntilIdleAsync(cancellationToken: Ct);
            Assert.Equal(new ProbeResult(true, "ok"), _health.CheckLive());
            Assert.Equal([true], harness.GetBooleans("temperature_alert")); // no election: the one replica publishes
        }
        Assert.Equal(new ProbeResult(false, "stopping"), _health.CheckReady());
        Assert.True(_health.CheckLive().IsHealthy); // a clean stop leaves liveness alone
    }

    [Fact]
    public async Task AnExceptionInTheCriticalSectionFailsLiveness()
    {
        await using var harness = Harness("eighty"); // a string: GetDouble() throws
        await harness.ConnectAsync(Ct);
        harness.Publish(new NumberData(Temperature, 95.0));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.False(_health.CheckLive().IsHealthy);
        Assert.Equal(503, _health.CheckLive().StatusCode);
        Assert.Empty(harness.Outputs);
    }
}
```

## Rules
- `new AppHealth()` (or `AppHealth.Shared`, one per process, which logs nowhere) reads `KELVIN_HEALTH_PORT` at `Start()`: unset, the start is a no-op (logged when the health has a logger factory) and the same code runs locally. `Start()` is called once (a second call throws `InvalidOperationException`, the no-op start included; after `Stop()` it may start again); a variable that is no port throws `KelvinException`, a port it cannot bind `IOException`. The probes are answered on a dedicated background thread of the server's own, never the thread pool, so a handler that computes or blocks does not delay them, and that thread never keeps the process alive. `new AppHealthOptions { Watchdog = window }` arms the watchdog at `Start()`, and only when `Start()` binds a port: with no `Port` and `KELVIN_HEALTH_PORT` unset (a local run, a test) nothing is armed, so a test of the watchdog sets `Port = 0` (a free port) beside it. Armed, both probes fail unless `Heartbeat()` runs once per window. The SDK never beats on the app's behalf (a loop that only beats proves nothing about the code it is meant to watch): call `health.Heartbeat()` once per cycle of the loop whose progress means the app is alive, a timer's body or a task's loop, and keep the window above the worst-case connect time and that loop's slowest cycle. An app that only reacts to messages, as this one, has no such loop (an idle bus is normal) and arms no watchdog.
- The server answers `GET` (and `HEAD`) `/health/live` and `/health/ready` with `200 ok` or `503 <reason>`: use `http_get` with those paths. `tcp_socket` keeps passing after `MarkUnhealthy` or a lapsed watchdog (the port still accepts connections), and the chiseled image has no shell, `curl` or `wget` for an `exec` probe. `/health/ready` fails before the first `MarkReady()` (`starting`), after `MarkNotReady(...)`, `MarkUnhealthy(...)` and a lapsed watchdog; `/health/live` only after `MarkUnhealthy(...)` and a lapsed watchdog.
- The app never marks the health, nor starts, stops or disposes it: call `MarkReady()` in `OnConnect` (until then `/health/ready` answers `503 starting`) and `MarkNotReady("stopping")` in `OnDisconnect`, at close. A lost connection never reaches readiness: the SDK reconnects on its own and `OnDisconnect` runs at close only. When readiness should follow the data, call `MarkNotReady(...)` from a timer when no input arrived for a few input periods, and `MarkReady()` again on the next message.
- `MarkUnhealthy(reason)` is sticky (`MarkReady()` does not undo it); `MarkNotReady(reason)` is for anything recoverable (both take a string or an exception). A handler's exception is logged and the next message runs, so `health.RunCriticalAsync(label, body, ct)` is what turns a permanently failing handler into a restart: an exception escaping the body marks the app unhealthy and is rethrown; an `OperationCanceledException` while `ct` is cancelled passes untouched (a shutdown is not a broken app).
- `new LeaderElection()` reads the five platform `KELVIN_*` variables; any missing or invalid gives a disabled election (and one warning, when it has a logger factory) (`IsEnabled` false, `IsLeader` false, `Start()` a no-op), nothing throws (a bad value in `LeaderElectionOptions` throws `ArgumentException`). The app never runs it: `leader.Start()` before `app.RunAsync()` and `await leader.StopAsync()` after it (a stop demotes at once instead of holding the lease until it runs out). `leader.IsLeader` holds only while the last check-in confirmed the lease (fail-closed: an unreachable Leader API demotes within one lease); it is advisory, not a lock: read it at each decision, never cache it; nothing gates `PublishAsync` or skips a handler on a follower. One `OnPromoted` and one `OnDemoted` handler (a second registration throws `InvalidOperationException`) run on the election's own thread, and the next check-in waits for them: keep them short, and stop the app from one with `app.RequestStop()`, never `DisposeAsync`. `await leader.WaitForLeadershipAsync(timeout, ct)` waits until promoted, never in one of its handlers (the timeout is real time; `false` once it passes, always so when disabled).
- Tests: `new AppHealth()` never started and `new LeaderElection()` with no `KELVIN_*` variables in the test's environment (there is no seam to hide them), as above; `CheckLive()` and `CheckReady()` return the `ProbeResult` the endpoint would serve (`IsHealthy`, `Reason`, `StatusCode`), with no HTTP. A promoted replica needs a Leader API: `LeaderElectionOptions` with the five settings against a fake HTTP server.
