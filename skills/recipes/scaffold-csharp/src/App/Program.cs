using Kelvin.App;
using Kelvin.Sdk;
using Microsoft.Extensions.Logging;

// One line per event on the console, with a UTC timestamp: what `kelvin workload logs` shows.
using var loggers = LoggerFactory.Create(logging => logging.AddSimpleConsole(options =>
{
    options.SingleLine = true;
    options.UseUtcTimestamp = true;
    options.TimestampFormat = "yyyy-MM-ddTHH:mm:ss.fffZ ";
}));
await using var app = new KelvinApp(loggerFactory: loggers);
App.Configure(app, loggers.CreateLogger("App"));
// Returns after SIGTERM (or SIGINT) and the ordered close: the process exits with code 0.
await app.RunAsync();
