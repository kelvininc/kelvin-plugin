# App IO: data stream inputs and outputs (Java)

The page is [../app-io.md](../app-io.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
`src/main/java/kelvin/app/Main.java`, the `Main(KelvinApp.Builder)` convention of `kelvin app create --lang java`: the constructor registers everything on the builder it is given and builds the app, `main` passes `KelvinApp.builder()`, the tests pass the harness's builder.
```java
package kelvin.app;

import ai.kelvin.sdk.AssetInfo;
import ai.kelvin.sdk.DatastreamInfo;
import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.MessageStream;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.DataMessage;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.MessageType;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.ObjectData;
import ai.kelvin.sdk.message.StringData;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.CopyOnWriteArrayList;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  static final double MAX_TEMPERATURE = 80.0; // per asset and operator-tunable: a parameter (parameters.md)
  static final String ALERT_EVENT_ICD = "alert_event.v1"; // the schema of the alert_event object: required
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  private final Map<String, Boolean> lastState = new HashMap<>(); // one output per decision, not per sample
  private final Map<String, ArrayDeque<Double>> history = new HashMap<>(); // asset -> the last N readings
  final List<String> seen = new CopyOnWriteArrayList<>(); // the task's thread writes it, the tests read it

  Main(KelvinApp.Builder builder) {
    app =
        builder
            .onConnect(this::connected)
            .onData(Filter.inputs("temperature").as(NumberData.class), this::checkTemperature)
            .onData(Filter.inputs("flow_rate").as(NumberData.class), this::averageFlow)
            .task("every-temperature", this::everyTemperature)
            .build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    try (KelvinApp app = new Main(KelvinApp.builder()).app()) {
      app.run(); // until SIGTERM
    }
  }

  private void checkTemperature(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return; // inputs(...) matches asset datastreams only: this narrows the type for javac
    }
    String asset = input.asset();
    double value = reading.payload();
    boolean inAlert = value > MAX_TEMPERATURE;
    if (Objects.equals(lastState.get(asset), inAlert)) {
      return;
    }
    lastState.put(asset, inAlert);
    LOG.info("temperature checked: asset={} value={} alert={}", asset, value, inAlert);
    app.publish(BooleanData.of(Krn.assetDatastream(asset, "temperature_alert"), inAlert));
    String text =
        inAlert
            ? String.format(Locale.ROOT, "temperature %.1f above %.1f", value, MAX_TEMPERATURE)
            : "temperature back to normal";
    app.publish(StringData.of(Krn.assetDatastream(asset, "alert_message"), text));
    Map<String, Object> event = Map.of("temperature", value, "limit", MAX_TEMPERATURE, "alert", inAlert);
    app.publish(
        new ObjectData( // the type names the payload's schema: the platform drops an object without one
            MessageType.data("object", ALERT_EVENT_ICD),
            Message.Envelope.now(),
            Krn.assetDatastream(asset, "alert_event"),
            event));
  }

  /** Rolling average of the last N readings; N is read per message so an operator edit applies at once. */
  private void averageFlow(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    long points = Math.max(1, app.configuration().configuration().getLong("window_points").orElse(5L));
    ArrayDeque<Double> last = history.computeIfAbsent(input.asset(), asset -> new ArrayDeque<>());
    last.addLast(reading.payload());
    while (last.size() > points) {
      last.removeFirst();
    }
    double avg = last.stream().mapToDouble(Double::doubleValue).average().orElse(reading.payload());
    Krn output = Krn.assetDatastream(input.asset(), "flow_rate_avg"); // or min, max, slope of `last`
    app.publish(NumberData.of(Message.Envelope.at(reading.timestamp()), output, avg)); // the reading's time
  }

  /** The pull side: a stream opened in a task and read on the task's own thread until the app closes. */
  private void everyTemperature() {
    try (MessageStream<DataMessage> temperatures = app.stream(Filter.inputs("temperature"))) {
      for (DataMessage message : temperatures) {
        if (message.resource() instanceof Krn.AssetDatastream input) {
          seen.add(input.asset());
        }
      }
    }
  }

  private void connected() { // the first manifest's snapshot is in: its assets and their datastreams
    for (AssetInfo asset : app.configuration().assets().values()) {
      List<String> inputs =
          asset.datastreams().values().stream()
              .filter(DatastreamInfo::isInput)
              .map(DatastreamInfo::ioName)
              .sorted()
              .toList();
      LOG.info("connected: asset={} inputs={}", asset.name(), inputs);
    }
  }
}
```
`NumberData`, `StringData` and `BooleanData` are the primitive messages: `NumberData.of(Krn.assetDatastream(asset, "score"), 0.5)`. The class shows the variants too: `onConnect` on the first manifest's snapshot, a task that consumes through a stream, and a value derived from the last N readings (a per-asset `ArrayDeque`; the Java SDK has no time-based windows).

Callbacks: one per slot on the builder (a second call throws `IllegalStateException`), each on the dispatcher thread; filtered handlers as many as needed.

| Builder method | Receives | Fires | Page |
| --- | --- | --- | --- |
| `onConfiguration` | `AppConfiguration` | a later manifest that changes anything; never the first, nor one resent unchanged | [configuration.md](../configuration.md) |
| `onConnect` | nothing | once, after the first manifest (read the configuration here); tasks, timers and schedules start after it | [configuration.md](../configuration.md) |
| `onDisconnect` | nothing | once, at close, after the queued messages | [health-ha.md](../health-ha.md) |
| `onMessage` | `Message` | every message but the runtime manifest, before the typed callback | this page |
| `onData` | `DataMessage` | every data message on an asset datastream, except control changes | this page |
| `onData(filter, handler)` | the filter's type | every match, the manifest and control changes included, after the typed callback; several, in registration order | this page |
| `onControlChange` | `DataMessage` | data on a `control_changes.inputs` datastream (way `input-cc`) | [control-changes.md](../control-changes.md) |
| `onControlStatus` | `ControlChangeStatus` | progress of a control change this app sent | [control-changes.md](../control-changes.md) |
| `onCustomAction` | `CustomAction` | an action for this app to run (`custom_actions.inputs`) | [custom-actions.md](../custom-actions.md) |
| `onCustomActionReport` | `CustomActionReport` | terminal state of an action this app created | [custom-actions.md](../custom-actions.md) |
| `onInsight` | `Insight` | an insight delivered to the app (`data_tags.inputs`) | [insights.md](../insights.md) |
| `onError` | the callback's name, the `Throwable` | after a callback threw (already logged) | [runtime-behaviour.md](../runtime-behaviour.md) |

Filters (`ai.kelvin.sdk.Filter`, for `onData(filter, handler)` and `app.stream(filter)`): `inputs(names...)`, `assets(names...)`, `resource(krns...)`, `data()`, `type(X.class)`, `dataQuality()` (one kind: `assetDataQuality()`, `assetDatastreamDataQuality()`), `controlStatus()`, `customActions()`, `customActionReports()`, `insights()`, `of(X.class, predicate)`; combine with `.and(filter)`, `.and(predicate)`, `.or(filter)`, and narrow with `.as(NumberData.class)`: `Filter.inputs("temperature").and(Filter.assets("pump-001")).as(NumberData.class)`.

## Configuration and parameters
- A limit the operator tunes per asset is a parameter read per message with `app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback)` ([parameters.md](../parameters.md)); `MAX_TEMPERATURE` above is the constant to replace.
- `window_points` is app configuration: read per message through `app.configuration().configuration().getLong("window_points")`, so an edit (with `flags.enable_runtime_update.configuration: true`) applies to the next message; a copy kept in a field is refreshed in `onConfiguration` ([configuration.md](../configuration.md)).

## Test
`src/test/java/kelvin/app/MainTest.java`; run `./mvnw -B test` in the app folder (Maven's working directory, so `app.yaml` is found by its relative path).
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.ObjectData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.message.StringData;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private Main main; // the app under test, for the state its task keeps

  private KelvinAppTest harness(RuntimeManifest manifest) {
    return new KelvinAppTest(builder -> (main = new Main(builder)).app(), manifest);
  }

  private static NumberData reading(String asset, String stream, double value) {
    return NumberData.of(Krn.assetDatastream(asset, stream), value);
  }

  @Test
  void aboveTheLimitPublishesTheAlertOnce() {
    RuntimeManifest manifest = ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001").build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      harness.publish(reading("pump-001", "temperature", 95.0));
      harness.publish(reading("pump-001", "temperature", 96.0));
      harness.runUntilIdle();

      List<BooleanData> alerts = harness.outputs(Filter.type(BooleanData.class));
      assertEquals(List.of(true), alerts.stream().map(BooleanData::payload).toList());
      assertEquals(Krn.assetDatastream("pump-001", "temperature_alert"), alerts.get(0).resource());
      List<StringData> texts = harness.outputs(Filter.type(StringData.class));
      assertEquals(List.of("temperature 95.0 above 80.0"), texts.stream().map(StringData::payload).toList());
      ObjectData event = harness.outputs(Filter.type(ObjectData.class)).get(0);
      assertEquals("data;icd=alert_event.v1", event.type().toString()); // without the ICD the platform drops it
      assertEquals(Map.of("temperature", 95.0, "limit", 80.0, "alert", true), event.payload());
    }
  }

  @Test
  void theStreamSeesEveryAsset() {
    RuntimeManifest manifest =
        ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001").addAsset("pump-002").build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      harness.publish(reading("pump-001", "temperature", 20.0));
      harness.publish(reading("pump-002", "temperature", 20.0));
      harness.runUntilIdle();

      assertEquals(List.of("pump-001", "pump-002"), main.seen);
      assertTrue(harness.app().configuration().asset("pump-002").orElseThrow().datastream("flow_rate").orElseThrow().isInput());
    }
  }

  @Test
  void rollingAverageOverTheLastNPoints() {
    RuntimeManifest manifest =
        ManifestBuilder.fromAppYaml(APP_YAML).configuration(Map.of("window_points", 3)).addAsset("pump-001").build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      NumberData first = reading("pump-001", "flow_rate", 10.0);
      harness.publish(first);
      for (double value : new double[] {20.0, 30.0, 40.0}) {
        harness.publish(reading("pump-001", "flow_rate", value));
      }
      harness.runUntilIdle();

      assertEquals(List.of(10.0, 15.0, 20.0, 30.0), harness.payloads("flow_rate_avg")); // ... | (20+30+40)/3
      assertEquals(first.timestamp(), harness.outputs().get(0).timestamp(), "stamped with the reading's time");
    }
  }

  @Test
  void rollingAverageKeepsAssetsApart() {
    RuntimeManifest manifest =
        ManifestBuilder.fromAppYaml(APP_YAML)
            .configuration(Map.of("window_points", 2))
            .addAsset("pump-001")
            .addAsset("pump-002")
            .build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      harness.publish(reading("pump-001", "flow_rate", 100.0));
      harness.publish(reading("pump-002", "flow_rate", 1.0));
      harness.runUntilIdle();

      List<NumberData> averages = harness.outputs(Filter.inputs("flow_rate_avg").as(NumberData.class));
      assertEquals(Krn.assetDatastream("pump-001", "flow_rate_avg"), averages.get(0).resource());
      assertEquals(List.of(100.0, 1.0), averages.stream().map(NumberData::payload).toList());
    }
  }
}
```

## Rules
- Every `Krn.assetDatastream(asset, "<name>")` the code publishes to and every name in `Filter.inputs(...)` is an `app.yaml` name ([../app-io.md](../app-io.md#rules)): the harness logs a WARN when a test publishes on an undeclared one and says nothing about an undeclared input; nothing checks either at run time.
- Payloads are typed: `NumberData.of` takes a finite `double` (NaN and the infinities throw `IllegalArgumentException` at construction, inside the handler), `BooleanData.of` a `boolean`, `StringData.of` a `String`. An `object` stream is `new ObjectData(MessageType.data("object", icd), Message.Envelope.now(), krn, Map.of(...))`, always with the `icd`, the payload's schema ([../app-io.md](../app-io.md#rules)): `MessageType.data("object")` alone publishes and is then dropped by the platform. It arrives as `ObjectData`, whose `payload()` is the JSON tree (`Map`, `List`, `String`, `Long`, `Double`, `Boolean`) and `icd()` the schema.
- One thread runs every callback and filtered handler, `kelvin-dispatcher`, one message at a time in arrival order: state touched only there needs no lock (`lastState`, `history`). A task, timer or schedule runs on its own thread at the same time: what it shares with a callback is a concurrent collection or a `volatile` field (`seen`).
- Backpressure: the dispatcher's queue holds 1 024 messages (`queueCapacity(n)` on the builder) and each stream 1 024 (`streamCapacity(n)`); when one is full the reader waits, so a slow handler or loop slows the bus instead of growing memory (the Python SDK's queues are unbounded).
- A stream is read on a task's thread, never in a callback (the dispatcher would wait for itself); `app.stream(filter)` may be opened before or after connect and ends when it or the app closes. `Filter.inputs(...)` also matches a control change arriving on that name: a filtered handler sees every message.
- Nothing is registered after `build()`: the app is immutable; an asset added by a later manifest reaches every handler at once (filters match by name, not by the first manifest's assets).
- A data message for an asset the manifest does not name is logged once per asset and still delivered (the Python SDK drops it): look the asset up with `app.configuration().asset(name)` when it matters.
- `app.publish` is safe from any thread, `onConnect` included; it returns `false` when the write fails or the connection is down (logged; the SDK reconnects for ever, 1 s to 60 s apart) and throws `IllegalStateException` before the first manifest or after `close()`. `app.configuration()` throws it before the first manifest.
- `NumberData.of(krn, value)` stamps the wall clock (`Instant.now()`), not the app's clock nor the input's time: `NumberData.of(Message.Envelope.at(reading.timestamp()), krn, value)` for an output that describes a reading.
