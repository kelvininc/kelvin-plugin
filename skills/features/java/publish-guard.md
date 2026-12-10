# Publish guard (multi-input decisions) (Java)

The page is [../publish-guard.md](../publish-guard.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
A filtered handler caches the latest value per input and asset on the dispatcher thread; a timer evaluates the guard on its own thread, so each asset's state is read and written under its lock. Arrival times are on the app's clock, which `Main` takes next to the builder.
```java
package kelvin.app;

import ai.kelvin.sdk.AppConfiguration;
import ai.kelvin.sdk.AssetInfo;
import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.DataMessage;
import ai.kelvin.sdk.schedule.Clock;
import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  static final List<String> INPUTS = List.of("pump_running", "flow_rate");
  static final Duration TICK = Duration.ofSeconds(60);
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  /** One asset's cache and guard, guarded by its own lock. */
  static final class AssetState {
    final Map<String, Object> values = new HashMap<>(); // the latest payload per input
    final Map<String, Long> seenAt = new HashMap<>(); // arrival time per input, clock.nanoTime()
    boolean active; // the condition held at the last evaluation (edge)
    Long publishedAt; // the last publish, same clock (cooldown); null: never
  }

  private final KelvinApp app;
  private final Clock clock;
  private final Map<String, AssetState> state = new ConcurrentHashMap<>();

  Main(KelvinApp.Builder builder, Clock clock) {
    this.clock = clock;
    app =
        builder
            .onConfiguration(this::dropRemovedAssets)
            .onData(Filter.inputs(INPUTS.toArray(String[]::new)), this::cacheInput)
            .timer("evaluate", TICK, this::evaluate)
            .build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    try (KelvinApp app = new Main(KelvinApp.builder(), Clock.system()).app()) {
      app.run();
    }
  }

  private void cacheInput(DataMessage message) {
    if (!(message.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    AssetState st = state.computeIfAbsent(input.asset(), a -> new AssetState());
    synchronized (st) {
      st.values.put(input.datastream(), message.payload());
      st.seenAt.put(input.datastream(), clock.nanoTime());
    }
  }

  private void evaluate() {
    long now = clock.nanoTime();
    for (Map.Entry<String, AssetState> entry : state.entrySet()) {
      String asset = entry.getKey();
      Optional<AssetInfo> info = app.configuration().asset(asset);
      AssetState st = entry.getValue();
      synchronized (st) {
        if (info.isEmpty() || !st.values.keySet().containsAll(INPUTS)) {
          continue; // 1. complete
        }
        long maxAge = nanos(info, "max_input_age_seconds", 21600);
        if (INPUTS.stream().anyMatch(name -> now - st.seenAt.get(name) > maxAge)) {
          LOG.info("skipped: stale input: asset={}", asset); // 2. fresh
          continue;
        }
        double minFlow = info.flatMap(a -> a.parameter("min_flow_rate")).map(ParameterValue::asDouble).orElse(5.0);
        boolean condition =
            Boolean.TRUE.equals(st.values.get("pump_running"))
                && st.values.get("flow_rate") instanceof Number flow
                && flow.doubleValue() < minFlow;
        boolean rising = condition && !st.active;
        st.active = condition;
        if (!condition) {
          continue; // 3. edge: nothing to publish while false
        }
        long cooldown = nanos(info, "action_cooldown_seconds", 3600);
        if (!rising && st.publishedAt != null && now - st.publishedAt < cooldown) {
          continue; // 4. cooldown
        }
        st.publishedAt = now; // decide and record under the lock, then publish
        LOG.info("dry run: asset={} flow_rate={} min_flow={} rising={}", asset, st.values.get("flow_rate"), minFlow, rising);
        app.publish(BooleanData.of(Krn.assetDatastream(asset, "dry_run_alert"), true));
      }
    }
  }

  private void dropRemovedAssets(AppConfiguration configuration) { // a changed manifest is whole: keep its assets only
    state.keySet().retainAll(configuration.assets().keySet());
  }

  private static long nanos(Optional<AssetInfo> asset, String name, double fallbackSeconds) {
    double seconds = asset.flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallbackSeconds);
    return (long) (seconds * 1e9);
  }
}
```

## Configuration and parameters
The three parameters are read through `app.configuration().asset(asset)` at every evaluation (the timer above), so an edit applies at the next tick ([parameters.md](../parameters.md)).

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.schedule.VirtualClock;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Duration AFTER_A_TICK = Main.TICK.plusSeconds(1);

  private static KelvinAppTest harness(Map<String, ?> parameters) {
    RuntimeManifest manifest = ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-01", parameters, Map.of()).build();
    VirtualClock clock = new VirtualClock();
    return new KelvinAppTest(builder -> new Main(builder, clock).app(), manifest, clock);
  }

  /** Every input of one asset back to back, as the platform delivers them. */
  private static void burst(KelvinAppTest harness, double flow) {
    harness.publish(BooleanData.of(Krn.assetDatastream("pump-01", "pump_running"), true));
    harness.publish(NumberData.of(Krn.assetDatastream("pump-01", "flow_rate"), flow));
    harness.runUntilIdle(); // the inputs land before the tick, so their arrival time is not the tick's
  }

  @Test
  void aBurstPublishesExactlyOneOutput() {
    try (KelvinAppTest harness = harness(Map.of()).connect()) {
      burst(harness, 1.0);
      harness.runUntilIdle(AFTER_A_TICK);
      assertEquals(List.of(true), harness.payloads("dry_run_alert"));
    }
  }

  @Test
  void aPersistingConditionRepublishesOncePerCooldown() {
    try (KelvinAppTest harness = harness(Map.of("action_cooldown_seconds", 120.0)).connect()) {
      burst(harness, 1.0);
      for (int tick = 0; tick < 4; tick++) { // ticks at 60, 120, 180, 240 s: publish at 60 (edge) and 180 (cooldown)
        harness.runUntilIdle(AFTER_A_TICK);
      }
      assertEquals(List.of(true, true), harness.payloads("dry_run_alert"));
    }
  }

  @Test
  void eachGuardHoldsOnItsOwn() {
    try (KelvinAppTest harness = harness(Map.of()).connect()) { // 1. complete: one input only
      harness.publish(BooleanData.of(Krn.assetDatastream("pump-01", "pump_running"), true));
      harness.runUntilIdle(AFTER_A_TICK);
      assertEquals(List.of(), harness.payloads("dry_run_alert"));
    }
    try (KelvinAppTest harness = harness(Map.of("max_input_age_seconds", 30.0)).connect()) { // 2. fresh
      burst(harness, 1.0);
      harness.runUntilIdle(AFTER_A_TICK); // the inputs are 60 s old at the tick
      assertEquals(List.of(), harness.payloads("dry_run_alert"));
    }
    try (KelvinAppTest harness = harness(Map.of()).connect()) { // 3. the condition is false
      burst(harness, 5.0); // the limit itself is not below it
      harness.runUntilIdle(AFTER_A_TICK);
      assertEquals(List.of(), harness.payloads("dry_run_alert"));
    }
  }
}
```

## Rules
- **Asset lifecycle.** There is no asset-change callback: `onConfiguration` gets every later manifest that changes, whole, so keep the assets it names (`state.keySet().retainAll(configuration.assets().keySet())`).
- **State is per process.** The Java SDK has no API client and no window pre-fill: history needed at start is not available to the app, so the guard starts empty and waits for every input again (check 1).
- **State shared by two threads.** The filtered handler runs on the dispatcher, the timer on its own thread, at the same time. Each asset's `AssetState` is read and written only under `synchronized (st)`, the map is a `ConcurrentHashMap`, and `app.publish` is safe from both. Decide and record under the lock (`publishedAt` before the publish); keep the locked section short, with no I/O or sleep in it: the dispatcher waits for the lock, and with it every message behind it.
- Arrival times come from `clock.nanoTime()` (monotonic; virtual under the harness), never `System.nanoTime()`.
