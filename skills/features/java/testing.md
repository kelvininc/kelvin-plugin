# Testing with the harness (Java)

The page is [../testing.md](../testing.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

`ai.kelvin:kelvin-sdk-testing`: `KelvinAppTest` runs the app on an in-memory stream instead of the platform's socket and on a `VirtualClock` instead of the wall clock, so callbacks, timers, schedules and tasks run instantly and deterministically under JUnit, with no port and no real wait. A test builds the runtime manifest from the app's own `app.yaml`, publishes inputs, runs until the app is idle or advances time, and asserts on what the app published.

## Code
A `KelvinApp` is immutable once built, so the harness cannot swap its connection afterwards: it hands the app's code a `KelvinApp.Builder` that already carries the in-memory stream and the virtual clock, and the code completes it. The convention, which `kelvin app create --lang java` writes: a `Main(KelvinApp.Builder)` constructor that registers the callbacks, calls `build()` and keeps the app in a field, with `main` passing a fresh builder. The template's app: every number on `motor_temperature` goes out on `production_index` times the configuration's `factor` (`defaults.configuration.factor: 2.0` in its `app.yaml`).
```java
package kelvin.app;

import ai.kelvin.sdk.AppConfiguration;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.DataMessage;
import ai.kelvin.sdk.message.NumberData;

public final class Main {
  static final String INPUT = "motor_temperature";
  static final String OUTPUT = "production_index";

  private final KelvinApp app;
  private volatile double factor = 1.0;

  Main(KelvinApp.Builder builder) {
    app = builder.onConnect(this::connected).onConfiguration(this::configure).onData(this::onData).build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    try (KelvinApp app = new Main(KelvinApp.builder()).app()) {
      app.run();
    }
  }

  private void connected() {
    configure(app.configuration());
  }

  private void configure(AppConfiguration configuration) {
    factor = configuration.configuration().getDouble("factor").orElse(1.0);
  }

  private void onData(DataMessage message) {
    if (message instanceof NumberData number
        && number.resource() instanceof Krn.AssetDatastream input
        && INPUT.equals(input.datastream())) {
      app.publish(NumberData.of(Krn.assetDatastream(input.asset(), OUTPUT), number.payload() * factor));
    }
  }
}
```
A test passes `builder -> new Main(builder).app()`. An app whose code builds its own `KelvinApp.builder()` fails the test at `connect()` with the reason (`the app is not on the harness's transport`) instead of hanging on a socket. A loop over `app.stream(filter)` lives in a task (`.task("loop", this::loop)`) so the harness runs it; `main` never loops. A dependency the app needs beyond the SDK (a `Health`, a `LeaderElection`, a `Clock`, a client) is another constructor parameter, which the test fills with a stand-in ([timers-schedules-tasks.md](../timers-schedules-tasks.md), [health-ha.md](../health-ha.md)).

The scaffold provides the project: `pom.xml` declares `ai.kelvin:kelvin-sdk-testing` (the same version as `ai.kelvin:kelvin-sdk`) and `org.junit.jupiter:junit-jupiter` in test scope (never compile scope: they would ship in the image) and the surefire plugin. The test class is `src/test/java/kelvin/app/MainTest.java`, in the package of `Main`, so the package-private constructor and `app()` are reachable. Run from the app folder, Maven's working directory, where `Path.of("app.yaml")` resolves: `./mvnw -B test` (one class: `-Dtest=MainTest`, one method: `-Dtest='MainTest#theFactorComesFromTheConfiguration'`).

## Test
The shape every test class uses: the manifest from `app.yaml` plus the assets the test needs, a harness in try-with-resources, publish, run until idle, assert. The same class shows the JUnit extension (a connected harness per test method), a CSV replay and a synthetic signal.
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.testing.KelvinAppExtension;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import ai.kelvin.sdk.testing.sources.CsvSource;
import ai.kelvin.sdk.testing.sources.SineWave;
import ai.kelvin.sdk.testing.sources.SyntheticSource;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.RegisterExtension;
import org.junit.jupiter.api.io.TempDir;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Krn INPUT = Krn.assetDatastream("pump-001", Main.INPUT);

  // fromAppYaml reads no parameter defaults: give each asset its values.
  private static ManifestBuilder manifest() {
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", Map.of(), Map.of());
  }

  private static KelvinAppTest harness(RuntimeManifest manifest) {
    return new KelvinAppTest(builder -> new Main(builder).app(), manifest);
  }

  @Test
  void publishesTheReadingTimesTheFactorOfAppYaml() {
    try (KelvinAppTest harness = harness(manifest().build()).connect()) {
      harness.publish(NumberData.of(INPUT, 21.5));
      harness.runUntilIdle();

      assertEquals(List.of(43.0), harness.payloads(Main.OUTPUT)); // factor 2.0 in defaults.configuration
      NumberData output = harness.outputs(Filter.type(NumberData.class)).get(0);
      assertEquals(Krn.assetDatastream("pump-001", Main.OUTPUT), output.resource());
    }
  }

  @Test
  void theFactorComesFromTheConfiguration() {
    RuntimeManifest manifest = manifest().configuration(Map.of("factor", 3.0)).build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      harness.publish(NumberData.of(INPUT, 21.5));
      harness.runUntilIdle();

      assertEquals(List.of(64.5), harness.payloads(Main.OUTPUT));
    }
  }

  // Tests that run the same app on the same manifest: the extension connects one harness per method.
  @RegisterExtension
  static final KelvinAppExtension APP =
      KelvinAppExtension.of(builder -> new Main(builder).app(), () -> manifest().build());

  @Test
  void anotherReading(KelvinAppTest harness) {
    harness.publish(NumberData.of(INPUT, 10.0));
    harness.runUntilIdle();
    assertEquals(List.of(20.0), harness.payloads(Main.OUTPUT));
  }

  @Test
  void replaysARecording(@TempDir Path dir) throws IOException {
    Path data = dir.resolve("motor_temps.csv"); // a real recording lives under src/test/resources/
    Files.writeString(
        data,
        "timestamp,asset_name,motor_temperature\n2024-01-01T00:00:00Z,pump-001,21.5\n2024-01-01T00:00:01Z,pump-001,10\n");
    KelvinAppTest harness = harness(manifest().build()).addSource(new CsvSource(data).nowOffset()); // before connect
    try (harness) {
      harness.connect();
      harness.runUntilIdle(Duration.ofSeconds(30)); // above rows x interval, or the last rows never arrive
    }
    assertEquals(List.of(43.0, 20.0), harness.payloads(Main.OUTPUT)); // readable after the disconnect
  }

  @Test
  void scalesASineSampleBySample() {
    SyntheticSource sine =
        new SyntheticSource(new SineWave(20, Duration.ofSeconds(60), 75), "pump-001", Main.INPUT)
            .duration(Duration.ofSeconds(60));
    try (KelvinAppTest harness = harness(manifest().build()).addSource(sine).connect()) {
      harness.runUntilIdle(Duration.ofSeconds(90));

      assertEquals(60, harness.inputs().size()); // what the sources fed, with anything the test published
      assertEquals(150.0, (Double) harness.payloads(Main.OUTPUT).get(0), 1e-9); // t = 0: 75 times 2
      assertEquals(190.0, (Double) harness.payloads(Main.OUTPUT).get(15), 1e-9); // t = 15: the peak, 95 times 2
    }
  }
}
```

The manifest is what the harness exposes to the app: assets, inputs, outputs, control changes, custom actions, data quality metrics and the app configuration. A message for an asset the manifest does not name is still delivered, with one `Message for unknown asset` warning per asset. A message the app publishes on a datastream the manifest does not let it write is a WARN line of the `ai.kelvin.sdk.testing` logger, once per asset and stream (or data quality metric), naming the asset, the stream and the asset's declared outputs: the test still passes and `./mvnw test` prints the line; an undeclared input passes silently. So declare everything through `fromAppYaml` and add only what the test needs:

| Need | Call |
| --- | --- |
| the app's own declaration | `ManifestBuilder.fromAppYaml(APP_YAML)` (reads `data_streams`, `control_changes`, `custom_actions`, `data_quality`, `defaults.configuration`; adds no asset) |
| an asset, its parameters, its properties | `.addAsset("pump-001", Map.of("max_temperature", 80.0), Map.of("location", "site-a"))`; a property may be a list, a parameter may not; `addAsset("pump-001")` for neither |
| the app configuration | `.configuration(Map.of("window", 60))` (app-wide; replaces `defaults.configuration` whole) |
| a stream the operator maps at deploy | `.addDatastream(name, "number", RuntimeManifest.Way.INPUT, unit, Map.of(...))` |
| a stream without an `app.yaml` | `.addInput(name, "number")`, `.addOutput(...)`, `.addControlChangeInput(...)`, `.addControlChangeOutput(...)`, `.addCustomAction(type, RuntimeManifest.Direction.INPUT_CA)`, `.addDataQualityOutput(name)` / `.addDataQualityInput(name, datastreams...)` (no datastream: a metric of the asset); a repeated name replaces |

Always `.build()` last and pass the `RuntimeManifest`, never the builder. `defaults.parameters` is not read: every asset gets its values from `addAsset`. Parameter values are JSON scalars: a `Double` for a `number` parameter (`asDouble()` also reads an integer), a `Boolean`, a `String`. When the app ties `autoAccepted` to a boolean parameter of its own, set it `false` to assert the manual path (`state()` is `null`) and `true` for `Recommendation.State.AUTO_ACCEPTED`.

How to drive each handler and what to assert on:

| Handler on the builder | Drive the test with | Assert on |
| --- | --- | --- |
| `onData`, `onData(filter, handler)`, `onMessage` | `harness.publish(NumberData.of(krn, 95.0))`, then `runUntilIdle()` | `payloads("stream")`, `outputs(Filter.type(...))` |
| `timer("name", Duration.ofSeconds(N), body)` | `runUntilIdle(Duration.ofSeconds(N + 1))` (the first fire is one period after connect; `N * k + 1` for k fires) | output count, payloads, `clock().now()` at the last fire |
| `schedule("name", Schedule..., body)` | a `VirtualClock` pinned before the match (`new VirtualClock(Instant.parse("2026-01-05T07:59:00Z"))`), then `runUntilIdle(window)` across it, or `advanceTime(...)` | outputs at the expected boundaries |
| `task("name", body)` sleeping on `clock.sleep(d)` | `runUntilIdle(Duration above d)` | outputs, logs |
| `task` looping over `app.stream(filter)` | `publish` N messages, then `runUntilIdle()` | the outputs, in order |
| `onControlChange` | publish a `NumberData` (or `StringData`, `BooleanData`) on the control-change datastream with the change id as the envelope's trace id, never a `ControlChange` | `outputs(Filter.type(ControlChangeAck.class))`: `state()`, `controlChangeId()` |
| `onControlStatus` | publish a `new ControlChangeStatus(Message.Envelope.now(), krn, ControlChangeStatus.Payload.of(state, id))` | what the handler records |
| `onCustomAction` / `onCustomActionReport` | publish a `CustomAction` / `CustomActionReport` (both have builders) | `outputs(Filter.type(CustomActionResult.class))`, what the handler does next |
| `onConfiguration` | publish a second manifest that differs (`harness.publish(builder.build())`); never the first | the reaction |
| recommendations, insights, parameters | trigger the handler | `outputs(Filter.type(Recommendation.class))`, `Insight.class`, `Parameters.class` |

Harness facts:
- Always `try (KelvinAppTest harness = new KelvinAppTest(builder -> new Main(builder).app(), manifest).connect())`; the two-argument constructor starts the clock at the real now, the three-argument one takes a `VirtualClock`, the one to pass to a `Main` that reads the time. After publishing, `runUntilIdle()` before reading `outputs()`: the dispatcher handles inputs on its own thread, so reading earlier is a race. `outputs()` is every message published since connect, in order, accumulating; `outputs(Filter)` casts the matches; `payloads("stream")` is the values on a datastream, on any asset.
- `runUntilIdle(window)` waits for the app to be idle (every input handled, every task, timer and schedule thread asleep on the clock or waiting on a stream), then advances the clock to the earliest pending sleep as long as it ends within the window, waits again, and so on; the clock stops at the last fire, not at the end of the window. The default window is 5 s. `advanceTime(d)` jumps in one go: step through fires with `runUntilIdle`, jump with `advanceTime`.
- Virtual: timers, schedules, a task's `clock.sleep`, a `Health` built on the harness clock. Real: `Thread.sleep`, file I/O, HTTP, `Instant.now()`, `X.of(krn, value)` timestamps and the builders' `expiresIn` (resolved on the wall clock; `expiresAt(clock.now().plus(d))` counts from the app's clock): assert them loosely. A callback or task waiting on real time keeps the app busy; past 5 s of real time `runUntilIdle` and `advanceTime` fail the test with an `AssertionError` that says what is busy (`idleTimeout(Duration)` changes the bound). A data source that throws fails the test the same way, at the next `runUntilIdle` or at `close()`. An exception thrown by a callback of the app does not: the app logs it and goes on, as on the platform, so assert on what the callback should have published.
- A task that loops over a stream lags the dispatcher by its queue: when a test publishes inputs and then a new manifest, `runUntilIdle()` between the two, or the loop may see the new configuration for the old inputs.
- The app under test logs through `slf4j-simple` to stderr; `Callback onData failed` with a trace means a handler threw: the SDK logs it and goes on, and the test passes unless it asserts on the outputs.
- `disconnect()` (or the end of the try) closes the app in order, `onDisconnect` included; `outputs()` stays readable after. A `connect()` after it builds a fresh app through the same function. Every `publish` comes after `connect()`, every `addSource` before it.
- Outputs are read against the manifest like on the platform: data goes to an output (`OUTPUT`, `INPUT_CC_OUTPUT`), a `ControlChange` to a control-change output (`OUTPUT_CC`, `INPUT_OUTPUT_CC`), a `ControlChangeAck` to a control-change input (`INPUT_CC`, `INPUT_CC_OUTPUT`); anything else is logged at WARN as the app publishes it (`the app published on a datastream the runtime manifest does not let it write: ...`), and the message is still in `outputs()`. Data on a data quality metric goes to a `data_quality` output of that asset of the same kind (a `krn:dqad` one lists the stream), anything else is the WARN `the app published a data quality metric the runtime manifest does not let it write: ...`; `fromAppYaml` writes the block. `fromAppYaml` gives a stream under both `data_streams` and `control_changes` the combined way. Nothing checks this at run time: `publish` sends the message.

Recorded or synthetic inputs: give the harness a data source instead of hand-building messages (`ai.kelvin.sdk.testing.sources`); sources start when the app is connected and stop at disconnect.

| Source | Feeds | Pace |
| --- | --- | --- |
| `new CsvSource(path)` | one message per cell: a number becomes `NumberData`, `true`/`false` `BooleanData`, other text `StringData`; a blank cell nothing | one row per `.withTiming(...)` (default 1 s virtual), or the rows' own gaps with `.playback()` |
| `new SyntheticSource(pattern, "pump-001", "temperature")` | `NumberData` from `new SineWave(amplitude, period, offset)`, `SquareWave`, `RampWave`, `ConstantWave`, `NoiseWave(base, stdDev, seed)` | `.sampleRate(...)` (default 1 s); `.duration(...)` or until disconnect; the first sample at connect |
| `new RandomSource("pump-001", "temperature", "pressure")` | random `NumberData` (`.withRange(min, max)`), or `.withValueType(...)` boolean or string; seed 1 unless `.withSeed(...)` | one per `.withTiming(...)`; `.withCount(N)` or until disconnect |

- Keep a recording under `src/test/resources/` and name it from the app folder (`Path.of("src", "test", "resources", "x.csv")`). The header is `timestamp` (ISO-8601 or epoch seconds), `asset_name` and one column per stream; `.assetColumn(...)`, `.timestampColumn(...)` rename the first two, `.withAsset("pump-001")` fills rows without an asset, `.withColumns(...)` keeps some columns, `.withColumnMapping(Map.of("temp_c", "temperature"))` renames one to its stream.
- Each message carries its row's timestamp: a 2024 row stays 2024, so an app that compares `message.timestamp()` with the clock sees it as old. `.nowOffset()` moves the first row to the virtual now and keeps the gaps; `.ignoreTimestamps()` stamps every row with the virtual now; `.playback()` also waits out the gaps (set the window above the recording's span).
- A source's asset must be in the manifest (`addAsset`), or the app warns about it like any other message.

Which filter picks an output (every data kind serves both inputs and outputs; every other output is its own record), and where a builder field lands:

| Published by the app | Filter with | Read |
| --- | --- | --- |
| `NumberData.of(...)`, `BooleanData.of(...)`, `StringData.of(...)` | `Filter.type(NumberData.class)`, or `payloads("stream")` | `payload()` |
| `new ObjectData(MessageType.data("object", icd), ...)` | `Filter.type(ObjectData.class)` | `payload()`, `icd()`; `type()` prints `data;icd=<icd>` |
| `Recommendation.builder()...build()` | `Filter.type(Recommendation.class)` | `recommendationType()`, `description()`, `expirationDate()`, `actions().controlChanges()` (`payload()`, `expirationDelta()` in seconds, `retries()`, `timeout()`), `evidences()`, `state()` |
| `ControlChange.builder()...build()` | `Filter.type(ControlChange.class)` | `value()`, `expirationDate()`, `retries()`, `timeout()` |
| `ControlChangeAck.of(setpoint, state)` | `Filter.type(ControlChangeAck.class)` | `state()`, `controlChangeId()` (the setpoint's trace id), `resource()` |
| `CustomAction.builder()` / `action.result(...)` | `Filter.type(CustomAction.class)` / `Filter.type(CustomActionResult.class)` | `actionType()`, `title()`, `arguments()` / `actionId()`, `success()`, `message()` |
| `Insight.builder()...build()` | `Filter.type(Insight.class)` | `tagName()`, `startDate()`, `endDate()`, `contexts()` |
| `Parameters.builder()...build()` | `Filter.type(Parameters.class)` | `resourceParameters()`: one group per asset |

## Rules
- The checklist of [../testing.md](../testing.md#rules) names the handlers `onData`, `onData(filter, handler)`, `onControlChange`, `onCustomAction`, `onCustomActionReport`, `onInsight`, `onConfiguration`, and every `task`, `timer` and `schedule`.
- State lives in instance fields of `Main`, never in statics: each test builds a new one. No `Thread.sleep` and no `Instant.now()` in tests or in the code they drive; a timer test uses `runUntilIdle(window)`, a dated test a pinned `VirtualClock`.
- No NaN or infinity reaches a handler: the wire is JSON, and `NumberData` refuses them when built (`IllegalArgumentException`: `payload nan is not a valid JSON number`), in a test too. A handler needs no guard for them, and the tests no case.
- An external system the code calls sits behind an interface the constructor takes; the test passes its own implementation and asserts the request it built.
- `./mvnw -B test` passes in the app folder and `kelvin app validate --offline` reports no errors (validate warns when `src/test/java` holds no `*Test.java`).
