# Data quality (Java)

The page is [../data-quality.md](../data-quality.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
A filtered handler publishes a stream-level score per sample; a second one consumes the platform's stale flags through `Filter.assetDatastreamDataQuality()` and publishes an asset-level score. A quality message is a `NumberData` whose resource is a quality KRN.
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;

  Main(KelvinApp.Builder builder) {
    app =
        builder
            .onData(Filter.inputs("temperature").as(NumberData.class), this::scoreTemperature)
            .onData(Filter.assetDatastreamDataQuality().as(NumberData.class), this::watchStaleFlags)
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

  private void scoreTemperature(NumberData sample) {
    if (!(sample.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double limit = parameter(asset, "max_temperature", 80.0);
    double confidence = sample.payload() >= 0.0 && sample.payload() <= limit ? 1.0 : 0.0;
    app.publish(
        NumberData.of(
            Message.Envelope.at(sample.timestamp()), // the score describes the sample, not the moment it was processed
            Krn.assetDatastreamDataQuality(asset, "temperature", "temperature_confidence"),
            confidence));
  }

  private void watchStaleFlags(NumberData flag) {
    if (!(flag.resource() instanceof Krn.AssetDatastreamDataQuality metric)
        || !metric.dataQuality().equals("kelvin_stale_detection")) {
      return; // every stream-level quality message lands here: filter by metric name
    }
    String asset = metric.asset();
    boolean stale = flag.payload() > 0; // assumption: non-zero means the platform flagged the stream stale
    LOG.info("stale detection: asset={} stream={} stale={}", asset, metric.datastream(), stale);
    app.publish(
        NumberData.of(
            Message.Envelope.at(flag.timestamp()),
            Krn.assetDataQuality(asset, "asset_confidence"),
            stale ? 0.0 : 1.0));
  }

  private double parameter(String asset, String name, double fallback) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }
}
```

## Configuration and parameters
`max_temperature` is read through `app.configuration().asset(asset)` at each sample, so an edit scores the next one with the new value.

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Instant SAMPLE_TIME = Instant.parse("2026-10-01T08:00:00Z");

  private static KelvinAppTest harness(double limit) {
    // Inputs, outputs and the data_quality block come straight from app.yaml.
    ManifestBuilder manifest =
        ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", Map.of("max_temperature", limit), Map.of());
    return new KelvinAppTest(builder -> new Main(builder).app(), manifest.build());
  }

  private static void publish(KelvinAppTest harness, Message... messages) {
    harness.publishBatch(List.of(messages));
    harness.runUntilIdle(); // deliveries land before the assertions
  }

  private static NumberData temperature(double value) {
    return NumberData.of(Message.Envelope.at(SAMPLE_TIME), Krn.assetDatastream("pump-001", "temperature"), value);
  }

  /** A platform quality input: a NumberData whose resource is a quality KRN. */
  private static NumberData platformMetric(String name, double value) {
    return NumberData.of(Krn.assetDatastreamDataQuality("pump-001", "temperature", name), value);
  }

  private static List<NumberData> streamScores(KelvinAppTest harness) {
    return harness.outputs(Filter.assetDatastreamDataQuality().as(NumberData.class));
  }

  private static List<NumberData> assetScores(KelvinAppTest harness) {
    return harness.outputs(Filter.assetDataQuality().as(NumberData.class));
  }

  @Test
  void scoresEachSampleAgainstTheLimit() {
    try (KelvinAppTest harness = harness(80.0).connect()) {
      publish(harness, temperature(50.0), temperature(80.0), temperature(95.0), temperature(-1.0));

      List<NumberData> scores = streamScores(harness);
      assertEquals(List.of(1.0, 1.0, 0.0, 0.0), scores.stream().map(NumberData::payload).toList()); // the limit itself still scores 1
      assertEquals("krn:dqad:temperature_confidence:pump-001/temperature", scores.get(0).resource().value());
      assertEquals(SAMPLE_TIME, scores.get(0).timestamp()); // stamped with the sample it scores
    }
  }

  @Test
  void usesPerAssetLimit() {
    try (KelvinAppTest harness = harness(100.0).connect()) {
      publish(harness, temperature(95.0));

      assertEquals(List.of(1.0), streamScores(harness).stream().map(NumberData::payload).toList());
    }
  }

  @Test
  void staleFlagLowersAssetConfidenceAndClears() {
    try (KelvinAppTest harness = harness(80.0).connect()) {
      publish(harness, platformMetric("kelvin_stale_detection", 1.0));
      publish(harness, platformMetric("kelvin_stale_detection", 0.0));

      List<NumberData> confidence = assetScores(harness);
      assertEquals(List.of(0.0, 1.0), confidence.stream().map(NumberData::payload).toList());
      assertEquals(Krn.assetDataQuality("pump-001", "asset_confidence"), confidence.get(0).resource());
    }
  }

  @Test
  void otherQualityMetricsAreIgnored() {
    try (KelvinAppTest harness = harness(80.0).connect()) {
      publish(
          harness,
          platformMetric("kelvin_outlier_detection", 1.0),
          NumberData.of(Krn.assetDataQuality("pump-001", "kelvin_score"), 0.2));

      assertEquals(List.of(), harness.outputs());
    }
  }

  @Test
  void aFlagThatIsNotANumberIsSkipped() {
    Krn stale = Krn.assetDatastreamDataQuality("pump-001", "temperature", "kelvin_stale_detection");
    try (KelvinAppTest harness = harness(80.0).connect()) {
      publish(harness, StringData.of(stale, "n/a"), platformMetric("kelvin_stale_detection", 1.0));

      assertEquals(List.of(0.0), assetScores(harness).stream().map(NumberData::payload).toList());
    }
  }
}
```

## Rules
- Publish with `NumberData.of(Krn.assetDataQuality(asset, name), value)` or `Krn.assetDatastreamDataQuality(asset, stream, name)` (`NumberData.of(Message.Envelope.at(time), krn, value)` to stamp it); wire form `krn:dqasset:<name>:<asset>` and `krn:dqad:<name>:<asset>/<stream>`. The factories check the names; `Krn.parse(s)` gives the records `Krn.AssetDataQuality` (`asset()`, `dataQuality()`) and `Krn.AssetDatastreamDataQuality` (`asset()`, `datastream()`, `dataQuality()`).
- Consume with `onData(Filter.dataQuality()...)`, or one kind with `Filter.assetDataQuality()` / `Filter.assetDatastreamDataQuality()`, narrowed with `.as(NumberData.class)`; `dataQuality()` on the resource is the metric name. `Filter.inputs(...)` and `onData(fn)` never see quality messages. A handler that throws is logged and the next message still arrives.
- The harness warns (WARN on the `ai.kelvin.sdk.testing` logger) when the app publishes a metric its runtime manifest does not declare as an output of that asset, or of that datastream for `type: asset-datastream`: the platform drops it. `ManifestBuilder.fromAppYaml` writes the `data_quality` block, so a test manifest built from `app.yaml` declares the app's metrics.
- In tests, read the scores with `harness.outputs(Filter.assetDataQuality().as(NumberData.class))` or `Filter.assetDatastreamDataQuality()`.
