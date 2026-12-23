# Key-value store (C#)

The page is [../store.md](../store.md) (declaration, what the operator sets, platform rules); this is its C# side.

## Code
`Kelvin.Sdk.Store.KelvinStore` is the client; `Configure` takes it after the logger, so a test passes one on the harness's in-memory `FakeStore`. A filtered handler publishes the increase since the reading kept in the store, then stores the new reading. `Program.cs`, which this app replaces, creates the platform's store with its logger factory and disposes it after the app.
```csharp
using System.Text.Json;
using Kelvin.Sdk;
using Kelvin.Sdk.Store;
using Microsoft.Extensions.Logging;

namespace Kelvin.App;

public static partial class App
{
    // One key space for the whole cluster: start keys with what the data belongs to (KELVIN_APP_NAME: the app, across
    // its workloads; KELVIN_WORKLOAD_NAME: one workload; plus the asset for an asset's). Here: per asset, any workload.
    public static readonly string Prefix =
        (Environment.GetEnvironmentVariable("KELVIN_APP_NAME") is { Length: > 0 } name ? name : "meter-increments") + ".";

    public static void Configure(KelvinApp app, ILogger logger, KelvinStore store)
    {
        // The increase since the previous reading. That reading lives in the store, so after a restart or a redeploy
        // the first reading gives the increase over the downtime instead of starting over.
        async Task PublishIncrement(NumberData reading, CancellationToken cancellationToken)
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var key = $"{Prefix}{input.Asset}.last_total"; // an asset name with two dots in a row makes it invalid: ArgumentException
            var total = reading.Value;
            JsonElement? previous;
            try
            {
                previous = await store.GetAsync(key, cancellationToken); // null: never stored
            }
            catch (StoreUnavailableException ex) // the API is down after the client's retries, or there is no store
            {
                LogSkipped(logger, input.Asset, ex.Message);
                return;
            }
            if (previous is { ValueKind: JsonValueKind.Number } stored && stored.TryGetDouble(out var last) && total >= last)
            {
                var increment = total - last;
                var output = new NumberData(input.WithDatastream("meter_increment"), increment) { Timestamp = reading.Timestamp };
                if (!await app.PublishAsync(output, cancellationToken))
                {
                    LogNotPublished(logger, input.Asset, increment);
                    return; // disconnected: the stored reading stays, so nothing is lost
                }
                LogPublished(logger, input.Asset, total, increment);
            }
            else // first reading, or one below the stored reading: a meter reset (a late, out-of-order reading looks the same)
            {
                LogBaseline(logger, input.Asset, total);
            }
            try
            {
                await store.PutAsync(key, total, cancellationToken: cancellationToken); // after the publish: never ahead of the outputs
            }
            catch (StoreUnavailableException ex) // if it did not land, each reading counts this increase again until a put does
            {
                LogNotStored(logger, input.Asset, ex.Message);
            }
        }

        app.On(Filter.Inputs("meter_total").OfType<NumberData>(), PublishIncrement);
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "store unavailable; reading skipped, the next one covers it: asset={Asset} error={Error}")]
    private static partial void LogSkipped(ILogger logger, string asset, string error);

    [LoggerMessage(Level = LogLevel.Warning, Message = "increment not published; the next reading covers it: asset={Asset} increment={Increment}")]
    private static partial void LogNotPublished(ILogger logger, string asset, double increment);

    [LoggerMessage(Level = LogLevel.Information, Message = "increment published: asset={Asset} total={Total} increment={Increment}")]
    private static partial void LogPublished(ILogger logger, string asset, double total, double increment);

    [LoggerMessage(Level = LogLevel.Information, Message = "baseline stored: asset={Asset} total={Total}")]
    private static partial void LogBaseline(ILogger logger, string asset, double total);

    [LoggerMessage(Level = LogLevel.Warning, Message = "store unavailable; reading may not be stored: asset={Asset} error={Error}")]
    private static partial void LogNotStored(ILogger logger, string asset, string error);
}
```
```csharp src/App/Program.cs
using Kelvin.Sdk;
using Kelvin.Sdk.Store;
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
        // Disposed in reverse order: the app first, then the store. No I/O here; off the platform the store is
        // disabled, with one warning, and every call throws. A short timeout: each handler awaits its calls, and the
        // next message waits with it.
        using var store = new KelvinStore(new KelvinStoreOptions { Timeout = TimeSpan.FromSeconds(2) }, loggers);
        await using var app = new KelvinApp(loggerFactory: loggers);
        App.Configure(app, loggers.CreateLogger("App"), store);
        await app.RunAsync(); // returns after SIGTERM (or SIGINT) and the ordered close: exit code 0
    }
}
```

## Configuration and parameters
Nothing: `new KelvinStore()` takes no settings from the operator (the platform gives the deployment the address), and `KelvinStoreOptions.Timeout` (per request, default 10 s) is its only knob.

## Test
```csharp
using System.Collections.Concurrent;
using Kelvin.Sdk;
using Kelvin.Sdk.Store;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly string Key = App.Prefix + "meter-01.last_total";

    private readonly FakeStore _fake = new(); // the Store API in memory; the real client runs on it

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private readonly ConcurrentQueue<HandlerError> _failures = new(); // what a handler threw: logged, then dropped

    private async Task<KelvinAppTest> ConnectAsync(KelvinStore store)
    {
        var manifest = ManifestBuilder.FromAppYaml("app.yaml").AddAsset("meter-01").AddAsset("meter-02").Build();
        var harness = new KelvinAppTest(
            app =>
            {
                App.Configure(app, NullLogger.Instance, store);
                app.OnError((error, _) =>
                {
                    _failures.Enqueue(error);
                    return Task.CompletedTask;
                });
            },
            manifest);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    private static async Task ReadAsync(KelvinAppTest harness, string asset, double total)
    {
        harness.Publish(new NumberData(new AssetDatastreamKrn(asset, "meter_total"), total));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
    }

    [Fact]
    public async Task TheFirstReadingIsStoredAsTheBaseline()
    {
        using var store = _fake.CreateStore();
        await using (var harness = await ConnectAsync(store))
        {
            await ReadAsync(harness, "meter-01", 100.0);
            Assert.Empty(harness.GetNumbers("meter_increment"));
        }
        Assert.Equal(100.0, _fake.Entries[Key].Value.GetDouble());
        Assert.Equal(["GET /v1/keys/" + Key, "PUT /v1/keys/" + Key], _fake.Requests);
    }

    [Fact]
    public async Task ARestartResumesFromTheStoredReading()
    {
        using (var store = _fake.CreateStore())
        await using (var harness = await ConnectAsync(store))
        {
            await ReadAsync(harness, "meter-01", 100.0);
        }
        // A restart or a redeploy: a new app and a new client, nothing left in memory; one fake is the platform's store.
        using var restartedStore = _fake.CreateStore();
        await using var restarted = await ConnectAsync(restartedStore);
        await ReadAsync(restarted, "meter-01", 112.5);

        Assert.Equal([12.5], restarted.GetNumbers("meter_increment", "meter-01"));
        Assert.Equal(112.5, _fake.Entries[Key].Value.GetDouble());
    }

    [Fact]
    public async Task AMeterResetStartsANewBaseline()
    {
        using var store = _fake.CreateStore();
        await using var harness = await ConnectAsync(store);
        foreach (var total in new[] { 100.0, 5.0, 7.0 })
        {
            await ReadAsync(harness, "meter-01", total);
        }

        Assert.Equal([2.0], harness.GetNumbers("meter_increment"));
    }

    [Fact]
    public async Task EachAssetKeepsItsOwnReading()
    {
        using var store = _fake.CreateStore();
        await using var harness = await ConnectAsync(store);
        await ReadAsync(harness, "meter-01", 100.0);
        await ReadAsync(harness, "meter-02", 50.0);
        await ReadAsync(harness, "meter-01", 110.0);
        await ReadAsync(harness, "meter-02", 55.0);

        Assert.Equal([10.0], harness.GetNumbers("meter_increment", "meter-01"));
        Assert.Equal([5.0], harness.GetNumbers("meter_increment", "meter-02"));
        Assert.Equal([Key, App.Prefix + "meter-02.last_total"], _fake.Entries.Keys);
    }

    [Fact]
    public async Task AReadingWhileTheStoreIsDownIsSkipped()
    {
        using var store = _fake.CreateStore();
        await using var harness = await ConnectAsync(store);
        await ReadAsync(harness, "meter-01", 100.0);
        for (var attempt = 0; attempt < 3; attempt++) // the client retries a 503: three attempts in all
        {
            _fake.FailNext(503, "err_store_unavailable");
        }
        await ReadAsync(harness, "meter-01", 112.5); // nothing published, nothing stored
        await ReadAsync(harness, "meter-01", 120.0); // counts from the stored 100.0

        Assert.Equal([20.0], harness.GetNumbers("meter_increment"));
        Assert.Empty(_failures); // the handler caught it: nothing thrown
    }

    [Fact]
    public async Task WithoutTheStoreTheAppStillRuns()
    {
        using var store = new KelvinStore(); // as off the platform: disabled, every call throws StoreUnavailableException
        Assert.False(store.IsEnabled);
        await using var harness = await ConnectAsync(store);
        await ReadAsync(harness, "meter-01", 100.0);
        await ReadAsync(harness, "meter-01", 112.5);

        Assert.Empty(harness.GetNumbers("meter_increment"));
        Assert.Empty(_failures);
    }
}
```

## Rules
- **Not tied to `KelvinApp`.** `new KelvinStore()` needs no app object: any program on the SDK uses it the same way. Dispose it after the app (`using` before the app's `await using`); a call after `Dispose` throws `ObjectDisposedException`.
- **Disabled off the platform.** Without the address the platform injects, construction logs `Shared store disabled: ...` once (on the logger factory it is given; none, nowhere), `IsEnabled` is `false` and every call throws `StoreUnavailableException` after checking its arguments. A missing address never throws at construction: catch the exception per call.
- **Awaited calls.** No thread waits on the API, but a handler that awaits the store holds the next message back until it returns: up to three attempts of the timeout (opening the connection gets half of it), hence the short `Timeout` in `Program.cs`; a loop that calls it often belongs in a task (`app.AddTask`, [../timers-schedules-tasks.md](../timers-schedules-tasks.md)). Pass the handler's token: the app's close cancels the call (`OperationCanceledException`).
- **The calls.** `PutAsync(key, value)`, `CreateAsync(key, value)` (`KeyExistsException`) and `UpdateAsync(key, value, revision)` (`RevisionMismatchException`; `StoreKeyNotFoundException` when missing or expired) return the new revision; each takes `ttl:` (a `TimeSpan` of whole seconds, `TimeSpan.Zero` for none) and `cancellationToken:` by name. A value is a `JsonNode?`, so a `double`, `string`, `bool` or `long` goes as it is; a type of the app's own goes with its `JsonTypeInfo<T>` (a `JsonSerializerContext`), never through reflection. `GetAsync(key)` returns `JsonElement?`: `null` for a missing or expired key, an element of kind `Null` for a stored `null`; read a number with `ValueKind` and `TryGetDouble`. A `double` given as the value, or in a `JsonObject` or `JsonArray` the app builds, goes out with its fraction (`14.0`, not `14`), so a reader in any language gets a float back; a type of the app's own goes out as its `JsonTypeInfo<T>` writes it, a whole `double` as `14`. `GetAsync(key, typeInfo)` reads a type of the app's own (a plain `KelvinException`, not a `StoreException`, when the value does not fit it), `GetEntryAsync(key)` the `StoreEntry` (`Value`, `Revision` for `UpdateAsync`, `Updated`). `DeleteAsync(key)` on a missing key is no error; `ListKeysAsync(prefix)` lists sorted names.
- **Store after the effect.** Put the new state after the publish it records went out: `PublishAsync` returns `false` while disconnected and a put that times out may have landed, so putting first loses an increase; putting after only counts one again, on every reading until a put lands.
- **Errors**, all `StoreException` (a `KelvinException`) subclasses carrying the API's `Status`, `ErrorName`, `Title`, `Description`, `Solution`: `KeyExistsException` and `RevisionMismatchException` (both `StoreConflictException`), `StoreKeyNotFoundException`, `InvalidRequestException`, `ValueTooLargeException`, `TooManyKeysException`, `StoreFullException`, `StoreUnavailableException` (no address, a watch that ended, or a connection refused or not opened in time, or a 503, after three attempts in all; a timeout once connected throws at once). Catch the class the flow expects; never catch `StoreException` and go on as if the write landed. A bad key, prefix, ttl or revision, NaN or an infinity throws `ArgumentException` before any request.
- **Watch.** `await foreach (var change in store.WatchAsync(prefix, includeCurrent: true, ct))` in a task: `change.Kind` is `StoreEventKind.Put`, `Delete` or `Expired`, with one `Ready` (empty `Key`) after the current values when `includeCurrent` is `true`; `change.Value` is the `JsonElement`. The loop never ends by itself: it throws `StoreUnavailableException` when the stream ends or is silent for 60 s, so catch it inside the task's loop, wait on `app.TimeProvider` (`Task.Delay(delay, app.TimeProvider, ct)`), watch again with `includeCurrent: true` and skip an event whose `Revision` is not newer than the last one applied to its key (per key: the replay does not come in revision order). A key deleted or expired meanwhile sends nothing: note every key the replay sends, skipped or not, and at `Ready` drop from a copy of the keys the ones not among them. Leaving the `await foreach` gives the watch's slot back; the token or the store's `Dispose` ends it.
- **Tests.** `FakeStore` (`Kelvin.Sdk.Testing`) is the API in memory: `CreateStore()` is an enabled client on it, with no retry delay, and several are several workloads, or one workload before and after a restart. `Put`, `Delete` and `Expire(key)` act as another workload (an open watch sees them), `Entries` and `Requests` show what the app did, `FailNext(status, errorName)`, `FailNextUnreachable()` and `TimeOutNext(applied)` script the next requests, `EndWatches()` drops every open watch. A task waiting on a fake watch counts as idle, so `RunUntilIdleAsync` returns once it waits for the next change.
