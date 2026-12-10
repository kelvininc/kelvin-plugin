# Insights (data tags) (Java)

The page is [../insights.md](../insights.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
A filtered handler tracks the episode per asset (open at the first sample above the limit, closed at the first sample at or below `limit - hysteresis`) and publishes one `Insight` when it ends; `onInsight` keeps the last `maintenance` window per asset, and an episode that overlaps it is not published.
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Insight;
import ai.kelvin.sdk.message.NumberData;
import java.time.Instant;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  /** An open episode: the time of its first sample above the limit, and its peak. */
  static final class Episode {
    final Instant start;
    double peak;

    Episode(Instant start, double peak) {
      this.start = start;
      this.peak = peak;
    }
  }

  /** The period of a received insight. */
  record Window(Instant start, Instant end) {
    boolean overlaps(Instant from, Instant to) { // each starts before the other ends
      return !from.isAfter(end) && !to.isBefore(start);
    }
  }

  private final KelvinApp app;
  final Map<String, Episode> episodes = new ConcurrentHashMap<>(); // asset -> its open episode
  final Map<String, Window> maintenance = new ConcurrentHashMap<>(); // asset -> its last maintenance window

  Main(KelvinApp.Builder builder) {
    app =
        builder
            .onData(Filter.inputs("temperature").as(NumberData.class), this::detectOverheat)
            .onInsight(this::onInsight)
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

  private void detectOverheat(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double value = reading.payload();
    double limit = parameter(asset, "max_temperature", 80.0);
    double hysteresis = parameter(asset, "temperature_hysteresis", 2.0); // 0 turns it off
    Episode episode = episodes.get(asset);
    if (value > limit) {
      if (episode == null) {
        episodes.put(asset, new Episode(reading.timestamp(), value)); // open the episode
      } else {
        episode.peak = Math.max(episode.peak, value);
      }
      return;
    }
    if (episode == null || value > limit - hysteresis) {
      return; // in band, or an open episode inside the hysteresis band: it stays open
    }
    episodes.remove(asset);
    Instant end = reading.timestamp(); // message time, never Instant.now(): the sample that ended the episode
    Window window = maintenance.get(asset);
    if (window != null && window.overlaps(episode.start, end)) {
      LOG.info("overheat during maintenance, no insight: asset={} start={} end={}", asset, episode.start, end);
      return;
    }
    LOG.info("overheat episode: asset={} start={} end={} peak={}", asset, episode.start, end, episode.peak);
    app.publish(
        Insight.builder()
            .tagName("overheat") // as declared under data_tags.outputs
            .resource(Krn.asset(asset))
            .startDate(episode.start)
            .endDate(end)
            .description(String.format(Locale.ROOT, "temperature above %.1f, peak %.1f", limit, episode.peak))
            .context(Krn.datastream("temperature")) // datastream names, not asset/datastream pairs
            .build());
  }

  private void onInsight(Insight insight) {
    if (!insight.tagName().equals("maintenance")) {
      return; // every insight the app receives lands here: filter by name
    }
    String asset = insight.resource().asset();
    if (insight.acceptance() == Insight.Acceptance.SNOOZED) { // snoozed for this asset: do not act on it
      LOG.info("skipping snoozed insight: asset={} tag={}", asset, insight.tagName());
      return;
    }
    maintenance.put(asset, new Window(insight.startDate(), insight.endDate())); // a received insight has an end
    LOG.info("maintenance window: asset={} start={} end={}", asset, insight.startDate(), insight.endDate());
  }

  private double parameter(String asset, String name, double fallback) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }
}
```

## Configuration and parameters
The handler reads both parameters through `app.configuration().asset(asset)` at each sample, so an edit applies to the next one and an open episode keeps its start.

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Insight;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Instant T0 = Instant.parse("2026-01-01T00:00:00Z");
  private static final Map<String, Object> PARAMETERS = Map.of("max_temperature", 80.0, "temperature_hysteresis", 2.0);
  private Main main;

  private KelvinAppTest harness(ManifestBuilder manifest) {
    return new KelvinAppTest(builder -> (main = new Main(builder)).app(), manifest.build());
  }

  private static ManifestBuilder manifest() {
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", PARAMETERS, Map.of());
  }

  private static Instant at(double minutes) {
    return T0.plus(Duration.ofSeconds((long) (minutes * 60)));
  }

  /** (value, minutes) pairs with explicit timestamps: the insight's interval is asserted on. */
  private static void publish(KelvinAppTest harness, String asset, double... valueMinutePairs) {
    for (int i = 0; i < valueMinutePairs.length; i += 2) {
      Krn temperature = Krn.assetDatastream(asset, "temperature");
      harness.publish(NumberData.of(Message.Envelope.at(at(valueMinutePairs[i + 1])), temperature, valueMinutePairs[i]));
    }
    harness.runUntilIdle();
  }

  /** An insight the platform delivers; acceptance is the platform's, so the record is built whole. */
  private static void receive(KelvinAppTest harness, String tag, double start, double end, Insight.Acceptance acceptance) {
    Krn.Asset pump = Krn.asset("pump-001");
    Insight.Payload payload = new Insight.Payload(at(start), at(end), tag, pump, null, null, null, acceptance);
    harness.publish(new Insight(Message.Envelope.now(), pump, payload));
    harness.runUntilIdle();
  }

  private static List<Instant> intervals(KelvinAppTest harness) {
    return harness.outputs(Filter.type(Insight.class)).stream().flatMap(i -> Stream.of(i.startDate(), i.endDate())).toList();
  }

  @Test
  void onePerEpisode() {
    try (KelvinAppTest harness = harness(manifest()).connect()) {
      publish(harness, "pump-001", 60.0, 0, 80.0, 1, 95.0, 2, 97.0, 3); // at the limit is in band; then open
      assertEquals(List.of(), harness.outputs());
      assertEquals(at(2), main.episodes.get("pump-001").start);
      publish(harness, "pump-001", 60.0, 5); // back in band: the episode ends

      Insight insight = harness.outputs(Filter.type(Insight.class)).get(0);
      assertEquals(Krn.asset("pump-001"), insight.resource());
      assertEquals("overheat", insight.tagName());
      assertEquals(List.of(at(2), at(5)), intervals(harness));
      assertEquals(List.of(Krn.datastream("temperature")), insight.contexts());
      assertEquals("temperature above 80.0, peak 97.0", insight.description());
    }
  }

  @Test
  void hysteresisKeepsOneEpisodeNearTheLimit() {
    try (KelvinAppTest harness = harness(manifest()).connect()) {
      publish(harness, "pump-001", 81.0, 0, 79.0, 1, 81.0, 2, 77.9, 3, 95.0, 4, 60.0, 5); // ends at or below 80 - 2
      assertEquals(List.of(at(0), at(3), at(4), at(5)), intervals(harness));
    }
  }

  @Test
  void twoAssetsKeepSeparateEpisodesAndLimits() {
    Map<String, Object> higher = Map.of("max_temperature", 100.0, "temperature_hysteresis", 2.0);
    try (KelvinAppTest harness = harness(manifest().addAsset("pump-002", higher, Map.of())).connect()) {
      publish(harness, "pump-001", 95.0, 0);
      publish(harness, "pump-002", 95.0, 0, 60.0, 5); // below this asset's limit: no episode
      publish(harness, "pump-001", 60.0, 5);
      assertEquals(List.of(Krn.asset("pump-001")), harness.outputs(Filter.type(Insight.class)).stream().map(Insight::resource).toList());
    }
  }

  @Test
  void aMaintenanceInsightSuppressesAnOverlappingEpisode() {
    try (KelvinAppTest harness = harness(manifest()).connect()) {
      receive(harness, "maintenance", 0, 60, Insight.Acceptance.ACCEPTED);
      publish(harness, "pump-001", 95.0, 10, 60.0, 70); // starts inside the window, ends after it
      publish(harness, "pump-001", 95.0, 80, 60.0, 90); // after the window: published
      assertEquals(List.of(at(80), at(90)), intervals(harness));
    }
  }

  @Test
  void aSnoozedOrOtherInsightIsIgnored() {
    try (KelvinAppTest harness = harness(manifest()).connect()) {
      receive(harness, "maintenance", 0, 60, Insight.Acceptance.SNOOZED);
      receive(harness, "overheat", 0, 60, Insight.Acceptance.ACCEPTED);
      publish(harness, "pump-001", 95.0, 10, 60.0, 20);
      assertEquals(Map.of(), main.maintenance);
      assertEquals(List.of(at(10), at(20)), intervals(harness));
    }
  }
}
```

## Rules
- `Insight.builder()` needs `tagName`, `resource(Krn.asset(asset))` and `startDate` (`IllegalStateException` at `build()`); without `endDate` the insight is a point in time (its `endDate()` is the start); a description over 256 characters is cut by the builder (the record's constructor rejects it); `context(Krn.datastream(name))` takes datastream KRNs only. The published `Insight` is what lands in the harness's outputs (`Filter.type(Insight.class)`: `tagName()`, `startDate()`, `endDate()`, `contexts()`, `description()`).
- `onInsight` receives every insight delivered to the app, whatever its name: filter on `tagName()`. `acceptance()` is set by the platform (`ACCEPTED`, `SNOOZED` while the tag is snoozed for the asset, `null` when unset) and is not on the builder; a test that injects one builds the record with its `Insight.Payload`, as `receive` does.
- Build the interval from `reading.timestamp()` or the app's clock, never `Instant.now()`; overlap is `!from.isAfter(end) && !to.isBefore(start)`. The episodes live in fields of `Main`: a restart forgets an open episode.
