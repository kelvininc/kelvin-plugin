# Sustained condition: above a limit for N minutes (Java)

The page is [../sustained-condition.md](../sustained-condition.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
A filtered handler starts a per-asset excursion at the first reading above the limit (arrival time on the app's clock) and ends it at the first reading at or below `limit - hysteresis`; a timer raises the alert once an excursion has lasted the per-asset hold. The timer raises, not the handler: a sensor that reports by exception sends nothing while the value is steady, so a check that runs only on readings could wait hours. One place raises, so an excursion alerts exactly once, stamped at its first reading's timestamp plus the hold (`CHECK_EVERY` delays the publish, never the alert on the chart); the clear is stamped at the reading that ends it. The handler runs on the dispatcher thread and the timer on its own, so each asset's state is read and written under its lock.
```java
package kelvin.app;

import ai.kelvin.sdk.AssetInfo;
import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import ai.kelvin.sdk.schedule.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  static final Duration CHECK_EVERY = Duration.ofSeconds(10); // fixed at build: keep it well below the shortest hold
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  /** One asset's excursion, guarded by its own lock. */
  static final class AssetState {
    long startedAt = -1; // clock.nanoTime() when the excursion's first reading arrived; -1: no excursion
    Instant startedTs; // that reading's own timestamp: the alert is stamped startedTs + hold
    Boolean alert; // the last published state; null until this process publishes one
  }

  private final KelvinApp app;
  private final Clock clock;
  private final Map<String, AssetState> state = new ConcurrentHashMap<>();

  Main(KelvinApp.Builder builder, Clock clock) {
    this.clock = clock;
    app =
        builder
            .onData(Filter.inputs("temperature").as(NumberData.class), this::trackTemperature)
            .timer("check-hold", CHECK_EVERY, this::checkHold)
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

  private void trackTemperature(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double value = reading.payload();
    Optional<AssetInfo> info = app.configuration().asset(asset);
    double limit = number(info, "max_temperature", 80.0);
    double hysteresis = number(info, "temperature_hysteresis", 2.0); // 0 turns it off
    AssetState st = state.computeIfAbsent(asset, a -> new AssetState());
    synchronized (st) {
      // Starts above the limit, lasts until a reading drops to limit - hysteresis or below: noise around the
      // limit neither restarts the hold nor clears a raised alert.
      if (value > (st.startedAt >= 0 ? limit - hysteresis : limit)) {
        if (st.startedAt < 0) {
          st.startedAt = clock.nanoTime();
          st.startedTs = reading.timestamp();
          LOG.info("excursion started: asset={} value={} limit={}", asset, value, limit);
        }
        return; // checkHold raises once the excursion has lasted the hold
      }
      if (st.startedAt >= 0) {
        LOG.info("excursion ended: asset={} value={} limit={} alerted={}", asset, value, limit, st.alert);
      }
      st.startedAt = -1;
      st.startedTs = null;
      if (Boolean.FALSE.equals(st.alert)) {
        return; // already published as normal
      }
      // Clears a raised alert; the first normal reading after a start also publishes the state once, so a
      // flag a previous run left raised does not stay up.
      st.alert = false;
      publish(asset, false, "temperature normal", reading.timestamp()); // the outputs describe this reading
    }
  }

  private void checkHold() {
    long now = clock.nanoTime();
    for (Map.Entry<String, AssetState> entry : state.entrySet()) {
      String asset = entry.getKey();
      Optional<AssetInfo> info = app.configuration().asset(asset);
      AssetState st = entry.getValue();
      synchronized (st) {
        if (info.isEmpty() || Boolean.TRUE.equals(st.alert) || st.startedAt < 0) {
          continue; // gone from the manifest, already raised, or no excursion
        }
        double hold = number(info, "temperature_hold_seconds", 900.0); // read per check: an edit applies at once
        if (now - st.startedAt < (long) (hold * 1e9)) {
          continue;
        }
        st.alert = true; // one raise per excursion
        double limit = number(info, "max_temperature", 80.0);
        LOG.warn("temperature above limit for the hold: asset={} limit={} hold={}", asset, limit, hold);
        Instant ts = st.startedTs.plus(Duration.ofNanos((long) (hold * 1e9))); // where the hold elapsed, whatever CHECK_EVERY is
        publish(asset, true, String.format(Locale.ROOT, "temperature above %.1f for %.0f s", limit, hold), ts);
      }
    }
  }

  private void publish(String asset, boolean alert, String text, Instant ts) {
    app.publish(BooleanData.of(Message.Envelope.at(ts), Krn.assetDatastream(asset, "temperature_alert"), alert));
    app.publish(StringData.of(Message.Envelope.at(ts), Krn.assetDatastream(asset, "alert_message"), text));
  }

  private static double number(Optional<AssetInfo> asset, String name, double fallback) {
    return asset.flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }
}
```

## Configuration and parameters
The handler and the timer read the three parameters through `app.configuration().asset(asset)` at each call; `CHECK_EVERY` is fixed when the builder builds the app.

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import ai.kelvin.sdk.schedule.VirtualClock;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Duration HOLD = Duration.ofSeconds(900); // temperature_hold_seconds in the test manifest
  private static final String ASSET = "pump-001";

  private static ManifestBuilder manifest(Map<String, Object> overrides, String... assets) {
    Map<String, Object> parameters = new HashMap<>(Map.of("max_temperature", 80.0, "temperature_hysteresis", 2.0, "temperature_hold_seconds", 900.0));
    parameters.putAll(overrides);
    ManifestBuilder builder = ManifestBuilder.fromAppYaml(APP_YAML);
    for (String asset : assets.length == 0 ? new String[] {ASSET} : assets) {
      builder.addAsset(asset, parameters, Map.of());
    }
    return builder;
  }

  private static KelvinAppTest harness(ManifestBuilder manifest) {
    VirtualClock clock = new VirtualClock();
    return new KelvinAppTest(builder -> new Main(builder, clock).app(), manifest.build(), clock);
  }

  private static NumberData publish(KelvinAppTest harness, double value, String asset) {
    NumberData reading = NumberData.of(Krn.assetDatastream(asset, "temperature"), value);
    harness.publish(reading);
    harness.runUntilIdle(); // deliver now, so the arrival time is this instant and not the next check
    return reading;
  }

  private static List<BooleanData> alerts(KelvinAppTest harness, String asset) {
    Krn stream = Krn.assetDatastream(asset, "temperature_alert");
    return harness.outputs(Filter.type(BooleanData.class)).stream().filter(o -> o.resource().equals(stream)).toList();
  }

  private static List<Boolean> states(KelvinAppTest harness, String asset) {
    return alerts(harness, asset).stream().map(BooleanData::payload).toList();
  }

  @Test
  void aShortSpikeDoesNotAlert() {
    try (KelvinAppTest harness = harness(manifest(Map.of("max_temperature", 90.0))).connect()) {
      publish(harness, 90.0, ASSET); // the limit itself is in band; the first reading publishes normal once
      publish(harness, 85.0, ASSET); // above the default limit, below this asset's
      publish(harness, 95.0, ASSET); // the excursion starts
      harness.runUntilIdle(HOLD.dividedBy(2));
      publish(harness, 70.0, ASSET); // ...and ends before the hold
      harness.runUntilIdle(HOLD.multipliedBy(2));
      assertEquals(List.of(false), states(harness, ASSET));
    }
  }

  @Test
  void aSustainedExcursionAlertsOnceWithoutNewSamples() {
    try (KelvinAppTest harness = harness(manifest(Map.of())).connect()) {
      NumberData first = publish(harness, 95.0, ASSET); // the only sample: the timer raises, not the handler
      harness.runUntilIdle(HOLD.minus(Main.CHECK_EVERY));
      assertEquals(List.of(), states(harness, ASSET));
      harness.runUntilIdle(Main.CHECK_EVERY); // the check at exactly the hold
      assertEquals(List.of(true), states(harness, ASSET));
      publish(harness, 96.0, ASSET); // still high: nothing new
      harness.runUntilIdle(HOLD.multipliedBy(2));

      assertEquals(List.of(true), states(harness, ASSET));
      assertEquals(first.timestamp().plus(HOLD), alerts(harness, ASSET).get(0).timestamp(), "where the hold elapsed");
      assertEquals(List.of("temperature above 80.0 for 900 s"), harness.payloads("alert_message"));
    }
  }

  @Test
  void hysteresisThenTheFallingEdgeClearsOnceAndANewExcursionAlertsAgain() {
    try (KelvinAppTest harness = harness(manifest(Map.of())).connect()) {
      publish(harness, 81.0, ASSET);
      publish(harness, 79.0, ASSET); // above 80 - 2: the hold keeps running
      harness.runUntilIdle(HOLD.plus(Main.CHECK_EVERY));
      publish(harness, 78.5, ASSET); // inside the band: stays raised
      NumberData back = publish(harness, 77.9, ASSET); // below the band: clears
      publish(harness, 65.0, ASSET); // still normal: nothing new
      publish(harness, 95.0, ASSET); // a second excursion waits for its own hold
      harness.runUntilIdle(HOLD.plus(Main.CHECK_EVERY));

      assertEquals(List.of(true, false, true), states(harness, ASSET));
      assertEquals(back.timestamp(), alerts(harness, ASSET).get(1).timestamp(), "the clear describes its reading");
      assertEquals("temperature normal", harness.outputs(Filter.type(StringData.class)).get(1).payload());
    }
  }

  @Test
  void assetsAreIndependent() {
    try (KelvinAppTest harness = harness(manifest(Map.of(), "pump-001", "pump-002")).connect()) {
      publish(harness, 95.0, "pump-001");
      harness.runUntilIdle(HOLD.dividedBy(2));
      publish(harness, 95.0, "pump-002"); // starts half a hold later
      harness.runUntilIdle(HOLD.dividedBy(2).plus(Main.CHECK_EVERY));
      assertEquals(List.of(true), states(harness, "pump-001"));
      assertEquals(List.of(), states(harness, "pump-002"));
      publish(harness, 70.0, "pump-001"); // clearing one leaves the other's excursion running
      harness.runUntilIdle(HOLD.dividedBy(2));

      assertEquals(List.of(true, false), states(harness, "pump-001"));
      assertEquals(List.of(true), states(harness, "pump-002"));
    }
  }

  @Test
  void aRuntimeParameterEditApplies() {
    try (KelvinAppTest harness = harness(manifest(Map.of())).connect()) {
      NumberData first = publish(harness, 95.0, ASSET);
      harness.runUntilIdle(HOLD.dividedBy(3));
      assertEquals(List.of(), states(harness, ASSET));
      // A second manifest is a runtime parameter edit: the operator shortens the hold mid-excursion.
      harness.publish(manifest(Map.of("temperature_hold_seconds", 450.0)).build());
      harness.runUntilIdle(HOLD.dividedBy(6).plus(Main.CHECK_EVERY));

      assertEquals(List.of(true), states(harness, ASSET));
      assertEquals(first.timestamp().plus(HOLD.dividedBy(2)), alerts(harness, ASSET).get(0).timestamp());
    }
  }
}
```

## Rules
- The excursion starts above the limit (`>`, the limit itself is in band) and ends at or below `limit - hysteresis`; a hysteresis of 0 means any reading at or below the limit restarts the hold. For a low limit flip `>` to `<` and the band to `limit + hysteresis`. `CHECK_EVERY` (10 s) stays well below the shortest hold.
- Two threads touch the state: the filtered handler on the dispatcher, the timer on its own thread. Each asset's `AssetState` is read and written only under `synchronized (st)`, the map is a `ConcurrentHashMap`, and `app.publish` is safe from both. The first normal reading after a start publishes `false` once, which clears a flag a previous run left raised; the state lives in `Main`'s fields, so an excursion running across a restart waits a full hold again.
- The arrival time comes from `clock.nanoTime()` (monotonic, virtual under the harness) and the stamps from the readings' own timestamps (`Message.Envelope.at(ts)`): never `System.nanoTime()` or `Instant.now()`.
- Tests: `runUntilIdle(window)` moves virtual time, the hold is never waited for; a second manifest is a runtime parameter edit.
- A work order or ticket on the alert is a `CustomAction` published where `checkHold` raises ([custom-actions.md](../custom-actions.md)); a setpoint is a `Recommendation` ([recommendations.md](../recommendations.md)). For a hold over several inputs, keep the publish guard's per-asset cache and add `startedAt` to its state ([publish-guard.md](../publish-guard.md)).
