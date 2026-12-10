# app.yaml: SmartApp manifest skeleton (C#)

The page is [../app-yaml.md](../app-yaml.md) (declaration, schema, what the operator sets, platform rules); this is its C# side.

## Code
In-memory state is lost on every restart and redeploy ([../app-yaml.md](../app-yaml.md#rules)): the code below keeps it in a file under the `persistent` volume's `target`, with the base library only (one `asset=true` line per asset, an atomic rename). Metrics are served on the `metrics.port` in the Prometheus text format by `System.Net.HttpListener`, which the runtime image has (ASP.NET Core it has not), so no package is added. `Program.cs` calls `Configure(app, logger)`, so the defaults are the production ones; `Configure(app)` serves no metrics (a pending accept would keep the harness from going idle), and the tests pass a temporary file and no port.
```csharp
using System.Net;
using System.Text;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;

namespace Kelvin.App;

public static partial class App
{
    public const string StateFile = "/data/state/last_state.txt"; // under the persistent volume's target
    public const int MetricsPort = 9090; // = defaults.system.metrics.port

    /// <summary>What /metrics serves: written by the handler, read by the server's loop, so atomic.</summary>
    public sealed class Metrics
    {
        private long _alertsPublished;

        public long AlertsPublished => Interlocked.Read(ref _alertsPublished); // served as alerts_published_total

        public void AlertPublished() => Interlocked.Increment(ref _alertsPublished);
    }

    public static void Configure(KelvinApp app) => Configure(app, NullLogger.Instance, metricsPort: null);

    /// <param name="metricsPort">The port /metrics is served on; null serves nothing (the tests).</param>
    public static void Configure(KelvinApp app, ILogger logger, string stateFile = StateFile, Metrics? metrics = null, int? metricsPort = MetricsPort)
    {
        var counters = metrics ?? new Metrics();
        var lastState = new Dictionary<string, bool>(); // lost on restart unless saved to the file

        app.OnConnect(async ct =>
        {
            // The first manifest is in; the file holds what the last run decided (none on a first start).
            lastState.Clear();
            if (File.Exists(stateFile))
            {
                var lines = await File.ReadAllLinesAsync(stateFile, ct); // throws: logged as the handler's failure, the app starts empty
                foreach (var line in lines)
                {
                    var parts = line.Split('=', 2);
                    if (parts.Length == 2 && bool.TryParse(parts[1], out var alert))
                    {
                        lastState[parts[0]] = alert;
                    }
                }
            }
            LogLoaded(logger, lastState.Count);
        });

        app.On(Filter.Inputs("temperature").OfType<NumberData>(), async (reading, ct) =>
        {
            if (reading.Resource is not AssetDatastreamKrn input)
            {
                return;
            }
            var asset = input.Asset;
            var limit = app.Configuration.Assets.TryGetValue(asset, out var info)
                && info.Parameters.TryGetValue("max_temperature", out var value)
                && value.TryGetDouble(out var number) ? number : 80.0;
            var inAlert = reading.Value > limit;
            if (lastState.TryGetValue(asset, out var last) && last == inAlert)
            {
                return;
            }
            lastState[asset] = inAlert;
            await SaveAsync(stateFile, lastState, ct);
            counters.AlertPublished();
            await app.PublishAsync(new BooleanData(input.WithDatastream("temperature_alert"), inAlert), ct);
        });

        if (metricsPort is { } port)
        {
            app.AddTask("metrics", ct => ServeMetricsAsync(port, () => counters.AlertsPublished, ct)); // ends at close
        }
    }

    /// <summary>GET /metrics in the Prometheus text format, until the token is cancelled.</summary>
    public static async Task ServeMetricsAsync(int port, Func<long> alerts, CancellationToken ct)
    {
        using var listener = new HttpListener();
        listener.Prefixes.Add(FormattableString.Invariant($"http://+:{port}/"));
        listener.Start(); // before the first await: the port is bound once this method returns its task
        using var stop = ct.Register(listener.Stop);
        while (!ct.IsCancellationRequested)
        {
            HttpListenerContext context;
            try
            {
                context = await listener.GetContextAsync();
            }
            catch (Exception e) when (ct.IsCancellationRequested && e is HttpListenerException or ObjectDisposedException)
            {
                return;
            }
            try
            {
                await RespondAsync(context, alerts(), ct);
            }
            catch (Exception e) when (e is HttpListenerException or IOException)
            {
                // the scraper hung up: serve the next one (a task that throws is not restarted)
            }
        }
    }

    private static async Task RespondAsync(HttpListenerContext context, long alerts, CancellationToken ct)
    {
        using var response = context.Response;
        if (context.Request.Url?.AbsolutePath != "/metrics")
        {
            response.StatusCode = 404;
            return;
        }
        var text = FormattableString.Invariant($"# TYPE alerts_published_total counter\nalerts_published_total {alerts}\n");
        var body = Encoding.UTF8.GetBytes(text);
        response.ContentType = "text/plain; version=0.0.4";
        response.ContentLength64 = body.Length;
        await response.OutputStream.WriteAsync(body, ct);
    }

    private static async Task SaveAsync(string file, Dictionary<string, bool> state, CancellationToken ct)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(file)!);
        var tmp = file + ".tmp";
        await File.WriteAllLinesAsync(tmp, state.Select(p => p.Key + "=" + (p.Value ? "true" : "false")), ct);
        File.Move(tmp, file, overwrite: true); // a rename: never half a file
    }

    [LoggerMessage(Level = LogLevel.Information, Message = "state loaded: assets={Assets}")]
    private static partial void LogLoaded(ILogger logger, int assets);
}
```

### Project files
`kelvin app create <name> --lang csharp` writes them (the plugin's lay-down copies the same ones); the Python files (`pyproject.toml`, `uv.lock`, `main.py`) do not exist in a C# app.
- `App.slnx`: the solution, `src/App/App.csproj` and `tests/App.Tests/App.Tests.csproj`; `dotnet test` in the app folder builds both and runs the tests. `kelvin app validate` takes a folder with a `*.slnx` (or a `*.csproj` under `src/`) for a C# app.
- `Directory.Build.props`: what the two projects share: `net10.0`, nullable and implicit usings on, `InvariantGlobalization` (the runtime image has no ICU: culture-neutral formatting, in the tests as in the container), and `KelvinSdkVersion`, the version of `Kelvin.Sdk` and of `Kelvin.Sdk.Testing` (always the same). `global.json` pins the .NET SDK (`10.0.100`, later feature bands allowed) and the test runner (`Microsoft.Testing.Platform`).
- `src/App/App.csproj`: `OutputType` `Exe`, `AssemblyName` fixed to `App` (the Dockerfile runs `/app/App.dll`), `RootNamespace` `Kelvin.App`, `<Version>` in step with `app.yaml`'s `version` (`kelvin app upload` tags the image with `app.yaml`'s; validate warns when they differ). It references `Kelvin.Sdk` and `Microsoft.Extensions.Logging.Console`; a library the code uses is a further `<PackageReference>` here. Validate errors when no project under `src/` references `Kelvin.Sdk` (directly or through a `Directory.Build.props` in the app folder) and warns when one references `Kelvin.Sdk.Testing` (the harness would ship in the image).
- `src/App/Program.cs`: the entry point, kept as the template writes it: a single-line console logger with UTC timestamps, `new KelvinApp(loggerFactory: loggers)`, `App.Configure(app, logger)`, `RunAsync`, which returns after `SIGTERM` and the ordered close (exit code 0). The app's code is `App.cs` and further files beside it, in the namespace `Kelvin.App`.
- `tests/App.Tests/App.Tests.csproj`: xUnit v3 (an executable), `Kelvin.Sdk.Testing`, a reference to `src/App`, and `app.yaml` copied to the output, where `ManifestBuilder.FromAppYaml("app.yaml")` finds it. Validate warns when `tests/` has no project.
- `Dockerfile`: two stages from the template. `mcr.microsoft.com/dotnet/sdk:10.0` runs `dotnet publish` (a cache mount keeps NuGet's downloads); `mcr.microsoft.com/dotnet/runtime:10.0-noble-chiseled` runs it, about 100 MB: no shell, a non-root user, framework-dependent (any NuGet package works, no trimming). It copies the time zone database for `Schedule.InZone`. The `ENTRYPOINT` is the exec form (`dotnet /app/App.dll`), so the app is PID 1 and gets `SIGTERM`. The image has the .NET runtime only: ASP.NET Core (Kestrel) needs the `aspnet` image instead.
- `.dockerignore` keeps `bin/`, `obj/` and `tests/` out of the build context: the image is built from `src/` alone.

## Test
A temporary directory stands in for the volume; a second harness on the same file is the restart.
```csharp
using System.Net;
using System.Net.Sockets;
using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests : IDisposable
{
    private static readonly AssetDatastreamKrn Temperature = new("pump-001", "temperature");
    private static readonly RuntimeManifest Manifest = ManifestBuilder.FromAppYaml("app.yaml")
        .AddAsset("pump-001", new Dictionary<string, ParameterValue> { ["max_temperature"] = 80.0 })
        .Build();

    private readonly DirectoryInfo _volume = Directory.CreateTempSubdirectory();

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    public void Dispose() => _volume.Delete(recursive: true);

    [Fact]
    public async Task TheStateSurvivesARestart()
    {
        var file = Path.Combine(_volume.FullName, "last_state.txt");
        var metrics = new App.Metrics();
        await using (var harness = new KelvinAppTest(app => App.Configure(app, NullLogger.Instance, file, metrics, metricsPort: null), Manifest))
        {
            await harness.ConnectAsync(Ct);
            harness.Publish(new NumberData(Temperature, 95.0));
            await harness.RunUntilIdleAsync(cancellationToken: Ct);
            Assert.Equal([true], harness.GetBooleans("temperature_alert"));
        }
        Assert.Contains("pump-001=true", await File.ReadAllTextAsync(file, Ct));
        Assert.Equal(1L, metrics.AlertsPublished);

        await using (var harness = new KelvinAppTest(app => App.Configure(app, NullLogger.Instance, file, metricsPort: null), Manifest))
        {
            await harness.ConnectAsync(Ct);
            harness.Publish(new NumberData(Temperature, 96.0));
            await harness.RunUntilIdleAsync(cancellationToken: Ct);
            Assert.Empty(harness.Outputs); // still in alert: nothing published again after the restart
        }
    }

    [Fact]
    public async Task TheMetricsAreServedInThePrometheusFormat()
    {
        int port;
        using (var probe = new TcpListener(IPAddress.Loopback, 0)) // a free port
        {
            probe.Start();
            port = ((IPEndPoint)probe.LocalEndpoint).Port;
        }
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Ct);
        var server = App.ServeMetricsAsync(port, () => 3, stop.Token);
        using var client = new HttpClient();

        var body = await client.GetStringAsync(new Uri(FormattableString.Invariant($"http://localhost:{port}/metrics")), Ct);

        Assert.Contains("alerts_published_total 3\n", body);
        await stop.CancelAsync();
        await server;
    }
}
```

## Rules
None beyond the main page's.
