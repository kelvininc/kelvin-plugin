# Recommendations (Java)

The page is [../recommendations.md](../recommendations.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.ControlChange;
import ai.kelvin.sdk.message.ControlChangeStatus;
import ai.kelvin.sdk.message.Evidence;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Recommendation;
import java.time.Duration;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  final Map<String, UUID> open = new ConcurrentHashMap<>(); // asset -> its open recommendation: one per excursion
  final Map<Krn, ControlChangeStatus.State> status = new ConcurrentHashMap<>(); // setpoint stream -> last state

  Main(KelvinApp.Builder builder) {
    app =
        builder
            .onData(Filter.inputs("motor_speed").as(NumberData.class), this::checkSpeed)
            .onControlStatus(this::onStatus) // progress of a control change the platform runs for this app
            .build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    try (KelvinApp app = new Main(KelvinApp.builder()).app()) {
      app.run();
    }
  }

  private void checkSpeed(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double speed = reading.payload();
    double maxSpeed = number(asset, "max_speed", 1800.0); // per asset, current at every message
    double target = number(asset, "target_speed", 1500.0);
    if (speed <= maxSpeed) {
      open.remove(asset); // back in band: the next excursion may recommend again
      return;
    }
    if (open.containsKey(asset)) {
      return; // this excursion has its recommendation; nothing withdraws it, it lapses or is answered
    }
    Recommendation recommendation =
        Recommendation.builder()
            .resource(Krn.asset(asset)) // the asset, never a datastream
            .type("speed_reduction") // as declared under recommendations.outputs
            .description(
                String.format(
                    Locale.ROOT, "Motor speed %.0f rpm exceeds %.0f rpm; reduce the setpoint to %.0f rpm.", speed, maxSpeed, target))
            .expiresIn(Duration.ofHours(1)) // from now: unanswered, the recommendation lapses
            .confidence(3) // optional, 1 (low) to 4 (high)
            .controlChange(
                ControlChange.builder() // a builder, not a built message: the recommendation nests it
                    .resource(Krn.assetDatastream(asset, "speed_setpoint")) // under control_changes.outputs
                    .value(target)
                    .expiresIn(Duration.ofMinutes(10)) // counted from acceptance, not from now
                    .retries(3)
                    .retryInterval(Duration.ofSeconds(60)))
            .evidence(new Evidence.Markdown("Why", String.format(Locale.ROOT, "Observed **%.0f rpm**, limit **%.0f rpm**.", speed, maxSpeed)))
            .metadata(Map.of("observed_speed", speed)) // a free JSON object, stored with the recommendation
            .autoAccepted(flag(asset, "closed_loop")) // the app's own switch; false when the request is silent
            .build();
    open.put(asset, recommendation.id()); // build() minted the id: publish this object
    LOG.warn("speed above limit, recommendation sent: asset={} speed={} id={}", asset, speed, recommendation.id());
    app.publish(recommendation);
  }

  private void onStatus(ControlChangeStatus report) { // ready, sent, processed, applied, failed, rejected
    if (report.resource() != null) {
      status.put(report.resource(), report.state());
      LOG.info("control change status: {} {}", report.resource(), report.state());
    }
  }

  private double number(String asset, String name, double fallback) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }

  private boolean flag(String asset, String name) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asBoolean).orElse(false);
  }
}
```

`Recommendation.builder()` and where each call lands on the record (`ai.kelvin.sdk.message.Recommendation`), checked at `build()`:

| Builder call | On the record | Notes |
| --- | --- | --- |
| `resource(Krn.asset(asset))` | `resource()`, `payload().resource()` | required (`IllegalStateException` at `build()`); takes a `Krn.Asset` only |
| `type("speed_reduction")` | `recommendationType()` | required; declared under `recommendations.outputs`; `type()` is the wire type |
| `expiresIn(Duration)` / `expiresAt(Instant)` | `expirationDate()`, absolute | one of the two or neither; `expiresIn` resolves at `build()` on the wall clock: to count from the app's clock, `expiresAt(clock.now().plus(d))` |
| `description(String)` | `description()` | what the operator reads: observed value, limit, proposed value |
| `confidence(int)` | `confidence()` | 1 to 4, else `IllegalArgumentException` at the call |
| `controlChange(ControlChange.Builder)` | `actions().controlChanges()` | `expiresIn` becomes `expirationDelta()` in seconds, `expiresAt` the date, neither inherits the recommendation's; `retryInterval` is `timeout()`; `id`, `traceId`, `from(ValuePoint)`, `queueing(Queueing)` (both in `ai.kelvin.sdk.message`) pass through when set |
| `customAction(CustomAction.Builder)` | `actions().customActions()` | its expiration is required and absolute: `expiresIn` resolves from now at `build()`, not from acceptance; `id`, `traceId` pass through when set |
| `evidence(Evidence)` / `evidences(List)` | `evidences()` | [evidences.md](../evidences.md) |
| `metadata(Map)` | `metadata()` | a free JSON object; the platform's API can replace it later |
| `autoAccepted(boolean)` | `state()`: `AUTO_ACCEPTED`, else `null` | the app's own switch, from its own parameter |
| `customIdentifier(String)` | `customIdentifier()` | the app's own key (an external ticket id, an episode key) |
| `traceId(String)` | `traceId()` and `payload().traceId()` | correlation across the actions and their reports |

A work order inside the recommendation (declared as the note under app.yaml says): `.customAction(CustomAction.builder().resource(Krn.asset(asset)).type("work_order").title("Inspect " + asset).expiresIn(Duration.ofDays(7)).arguments(Map.of("priority", "high")).traceId(asset + "/2026-10-08"))` on the same builder; the arguments satisfy `ui_schemas/work_order.json` and the trace id comes back on the report, the correlation key ([custom-actions.md](../custom-actions.md)).

## Configuration and parameters
- `max_speed`, `target_speed`, `closed_loop` are read through `app.configuration().asset(asset)` at every message (`asDouble()`, `asBoolean()`); an operator edit brings a new runtime manifest and the next sample uses the new value.
- `closed_loop` sets `autoAccepted` on the builder; expiry, retries and confidence are constants in the code above ([parameters.md](../parameters.md) to make one tunable).

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.ControlChange;
import ai.kelvin.sdk.message.ControlChangeStatus;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Recommendation;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private Main main;

  // fromAppYaml reads the IO, not defaults.parameters: give each asset its values
  private KelvinAppTest harness(boolean closedLoop) {
    Map<String, Object> parameters = Map.of("max_speed", 1800.0, "target_speed", 1500.0, "closed_loop", closedLoop);
    RuntimeManifest manifest = ManifestBuilder.fromAppYaml(APP_YAML).addAsset("motor-01", parameters, Map.of()).build();
    return new KelvinAppTest(builder -> (main = new Main(builder)).app(), manifest);
  }

  private static List<Recommendation> run(KelvinAppTest harness, double... speeds) {
    for (double speed : speeds) {
      harness.publish(NumberData.of(Krn.assetDatastream("motor-01", "motor_speed"), speed));
    }
    harness.runUntilIdle();
    return harness.outputs(Filter.type(Recommendation.class));
  }

  @Test
  void recommendsOncePerExcursion() {
    try (KelvinAppTest harness = harness(false).connect()) {
      List<Recommendation> recommendations = run(harness, 1900.0, 1950.0, 1800.0, 1900.0); // the limit is in band
      assertEquals(2, recommendations.size());
      Recommendation first = recommendations.get(0);
      assertEquals(Krn.asset("motor-01"), first.resource());
      assertEquals("speed_reduction", first.recommendationType());
      assertNull(first.state(), "not auto-accepted: no state at all");
      assertEquals(3, first.confidence());
      assertEquals(Map.of("observed_speed", 1900.0), first.metadata());
      assertEquals(recommendations.get(1).id(), main.open.get("motor-01"), "the id read before publishing");
      Recommendation.RecommendationControlChange change = first.actions().controlChanges().get(0); // nested
      assertEquals(Krn.assetDatastream("motor-01", "speed_setpoint"), change.resource());
      assertEquals(1500.0, change.payload());
      assertEquals(600.0, change.expirationDelta(), "seconds from acceptance");
      assertNull(change.expirationDate());
      assertEquals(3, change.retries());
      assertEquals(60, change.timeout()); // the builder's retryInterval
      assertEquals(List.of("markdown"), first.evidences().stream().map(e -> e.type()).toList());
    }
  }

  @Test
  void theClosedLoopParameterAutoAccepts() {
    try (KelvinAppTest harness = harness(true).connect()) {
      assertEquals(Recommendation.State.AUTO_ACCEPTED, run(harness, 1900.0).get(0).state());
    }
  }

  @Test
  void theControlStatusIsRecorded() {
    Krn setpoint = Krn.assetDatastream("motor-01", "speed_setpoint");
    try (KelvinAppTest harness = harness(false).connect()) {
      ControlChangeStatus.Payload applied = ControlChangeStatus.Payload.of(ControlChangeStatus.State.APPLIED, UUID.randomUUID());
      harness.publish(new ControlChangeStatus(Message.Envelope.now(), setpoint, applied));
      harness.runUntilIdle();

      assertEquals(ControlChangeStatus.State.APPLIED, main.status.get(setpoint));
    }
  }

  @Test
  void aNestedChangeWithoutExpirationInheritsTheRecommendations() {
    ControlChange.Builder change = ControlChange.builder().resource(Krn.assetDatastream("motor-01", "speed_setpoint")).value(1500.0);
    Recommendation recommendation =
        Recommendation.builder().resource(Krn.asset("motor-01")).type("speed_reduction").expiresIn(Duration.ofHours(1)).controlChange(change).build();
    Recommendation.RecommendationControlChange nested = recommendation.actions().controlChanges().get(0);
    assertEquals(recommendation.expirationDate(), nested.expirationDate());
    assertNull(nested.expirationDelta());
    Recommendation.Builder nothingToInherit = Recommendation.builder().resource(Krn.asset("motor-01")).type("speed_reduction").controlChange(change);
    assertThrows(IllegalStateException.class, nothingToInherit::build);
    assertThrows(IllegalArgumentException.class, () -> Recommendation.builder().confidence(5));
  }
}
```

## Rules
- **Expiration.** The nested `ControlChange.Builder` takes `expiresIn` (sent as a delta from acceptance), `expiresAt`, or neither and inherits the recommendation's date; with nothing to inherit, `build()` throws `IllegalStateException`. Every instant on the wire is cut to microseconds: a decoded `expirationDate()` can differ from the `Instant` built by less than one.
- **What comes back.** `onControlStatus` receives the `ControlChangeStatus` messages, `onCustomActionReport` one `CustomActionReport` per action ([custom-actions.md](../custom-actions.md)); the Java SDK has no API client, so the recommendation's own state (`pending`, `accepted`, `rejected`) is not readable from the app.
- **Relative setpoints.** Keep the last setpoint per asset in a filtered handler on the setpoint stream (`Filter.inputs("speed_setpoint").as(NumberData.class)`); recommend nothing until one has been seen.
- **Ids.** `build()` mints the id (random unless `.id(uuid)`): keep `recommendation.id()` from the built message and publish that object. Nested control changes and custom actions keep an id and a trace id only when the app sets them (`id(...)`, `traceId(...)` on their builders); the recommendation's own `traceId(...)` lands on the envelope and in the payload.
- **Threads.** The handler runs on the dispatcher thread; state another thread reads too (a timer that raises the recommendation, a test) is a concurrent map, as `open` and `status` above.
