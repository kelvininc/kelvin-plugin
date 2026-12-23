# Evidences (Java)

The page is [../evidences.md](../evidences.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Evidence;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Recommendation;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  static final int HISTORY = 20; // samples per asset kept for the chart: bounded, the message is one JSON document
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  private final Map<String, ArrayDeque<Double>> recent = new HashMap<>(); // asset -> last samples: the chart's data
  private final Set<String> open = new HashSet<>(); // assets with an open recommendation: one per excursion

  Main(KelvinApp.Builder builder) {
    app = builder.onData(Filter.inputs("motor_speed").as(NumberData.class), this::checkSpeed).build();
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
    double maxSpeed =
        app.configuration().asset(asset).flatMap(a -> a.parameter("max_speed")).map(ParameterValue::asDouble).orElse(1800.0);
    ArrayDeque<Double> samples = recent.computeIfAbsent(asset, a -> new ArrayDeque<>());
    samples.addLast(speed);
    if (samples.size() > HISTORY) {
      samples.removeFirst();
    }
    if (speed <= maxSpeed) {
      open.remove(asset);
      return;
    }
    if (!open.add(asset)) {
      return;
    }
    List<Evidence> evidences =
        List.of(
            new Evidence.Markdown("Why", String.format(Locale.ROOT, "Observed **%.0f rpm**, limit **%.0f rpm**.", speed, maxSpeed)),
            new Evidence.LineChart( // a Highcharts config from values the app holds; the axes are free maps
                null, // the time the chart relates to, optional
                "Motor speed vs limit",
                Map.of("title", Map.of("text", "sample")),
                Map.of("title", Map.of("text", "rpm")),
                List.of(
                    Evidence.Series.line("motor_speed", List.copyOf(samples)),
                    Evidence.Series.line("max_speed", Collections.nCopies(samples.size(), maxSpeed))),
                Map.of()), // any other Highcharts option
            new Evidence.DataExplorer( // the platform charts the stored history over the window; the app fetches nothing
                "Last hour",
                reading.timestamp().minus(Duration.ofHours(1)),
                reading.timestamp(),
                List.of(
                    new Evidence.Selector(Krn.assetDatastream(asset, "motor_speed"), null, null),
                    new Evidence.Selector(Krn.assetDatastream(asset, "motor_speed"), Evidence.Aggregation.MEAN, "5m"))));
    LOG.warn("speed above limit: asset={} speed={}", asset, speed);
    app.publish(
        Recommendation.builder()
            .resource(Krn.asset(asset))
            .type("speed_reduction")
            .description(String.format(Locale.ROOT, "Motor speed %.0f rpm exceeds %.0f rpm.", speed, maxSpeed))
            .expiresIn(Duration.ofHours(1))
            .evidences(evidences) // any mix of the records below, in display order
            .build());
  }
}
```
Every record (`ai.kelvin.sdk.message.Evidence`, sealed), what the operator sees with the recommendation, and the minimal call; a `title` may be `null` except on `DataExplorer`:

| Record | Wire `type` | The operator sees | Minimal call |
| --- | --- | --- | --- |
| `Markdown` | `markdown` | the text rendered as Markdown | `new Evidence.Markdown(null, "Observed **1900 rpm**, limit **1800 rpm**.")` |
| `Image` | `image` | the image, with the description as caption | `new Evidence.Image(null, "IR camera", "https://files.example.com/motor-01.png", taken)` |
| `IFrame` | `iframe` | the page embedded in a frame | `new Evidence.IFrame("Vendor dashboard", "https://dash.example.com/motor-01")` |
| `LineChart` | `line-chart` | a Highcharts line chart | `new Evidence.LineChart(null, null, Map.of(), Map.of(), List.of(Evidence.Series.line("motor_speed", values)), Map.of())` |
| `BarChart` | `bar-chart` | a Highcharts bar chart | `new Evidence.BarChart(null, null, Map.of(), Map.of(), List.of(Evidence.Series.bar("oil_rate", values)), Map.of())` |
| `Dynacard` | `dynacard` | a line chart with the axes preset to position (inch) and load (lbs) | `new Evidence.Dynacard(null, "Card", List.of(Evidence.Series.of("card", List.of(List.of(0.0, 12.0), List.of(1.5, 18.0)))), Map.of())` (`[position, load]` pairs) |
| `Chart` | `chart` | any other Highcharts config, every option in the map | `new Evidence.Chart(null, "Custom", highchartsOptions)` |
| `DataExplorer` | `data-explorer` | the platform's data explorer on the window with the selected streams | `new Evidence.DataExplorer("Last hour", start, end, List.of(new Evidence.Selector(Krn.assetDatastream("motor-01", "torque"), Evidence.Aggregation.MAX, "1m")))` |

## Configuration and parameters
`max_speed` is read through `app.configuration().asset(asset)` at every message; `HISTORY` (the chart depth) and the one-hour `DataExplorer` window are constants.

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Evidence;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Recommendation;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");

  @Test
  void theRecommendationCarriesTheEvidences() {
    RuntimeManifest manifest =
        ManifestBuilder.fromAppYaml(APP_YAML).addAsset("motor-01", Map.of("max_speed", 1800.0), Map.of()).build();
    try (KelvinAppTest harness = new KelvinAppTest(builder -> new Main(builder).app(), manifest).connect()) {
      for (double speed : new double[] {1700.0, 1750.0, 1900.0}) {
        harness.publish(NumberData.of(Krn.assetDatastream("motor-01", "motor_speed"), speed));
      }
      harness.runUntilIdle();

      List<Recommendation> recommendations = harness.outputs(Filter.type(Recommendation.class));
      assertEquals(1, recommendations.size());
      List<Evidence> evidences = recommendations.get(0).evidences(); // in the order given
      assertEquals(List.of("markdown", "line-chart", "data-explorer"), evidences.stream().map(Evidence::type).toList());
      Evidence.Markdown why = (Evidence.Markdown) evidences.get(0);
      assertTrue(why.markdown().contains("1900 rpm"));
      Evidence.LineChart chart = (Evidence.LineChart) evidences.get(1);
      assertEquals(List.of("motor_speed", "max_speed"), chart.series().stream().map(Evidence.Series::name).toList());
      assertEquals(List.of(1700.0, 1750.0, 1900.0), chart.series().get(0).data());
      assertEquals(Map.of("title", Map.of("text", "sample")), chart.xAxis()); // xAxis on the wire
      Evidence.DataExplorer explorer = (Evidence.DataExplorer) evidences.get(2);
      assertEquals(Krn.assetDatastream("motor-01", "motor_speed"), explorer.selectors().get(1).resource());
      assertEquals("5m", explorer.selectors().get(1).timeBucket());
      assertEquals(Duration.ofHours(1), Duration.between(explorer.startTime(), explorer.endTime()));
    }
  }

  @Test
  void theRecordsCheckWhatThePlatformWouldReject() {
    assertThrows(IllegalArgumentException.class, () -> new Evidence.IFrame("Page", "ftp://files.example.com/x"));
    Krn speed = Krn.assetDatastream("motor-01", "motor_speed");
    assertThrows(IllegalArgumentException.class, () -> new Evidence.Selector(speed, null, "5 minutes"));
    assertThrows(IllegalArgumentException.class, () -> new Evidence.Selector(Krn.asset("motor-01"), null, null));
  }
}
```

## Rules
- **Platform limit.** `Image` and `IFrame` take an http(s) URL with a host, `Selector` a time bucket like `5m` (count plus `ns`, `us`, `µs`, `ms`, `s`, `m` or `h`) and an asset datastream or a data quality KRN: anything else throws `IllegalArgumentException` at construction, inside the handler. `Evidence.Aggregation` holds the platform's aggregations (`MEAN`, `MAX`, `COUNT`, `STDDEV`, ...; `null` is none); the wire name is the constant in lower case (`"mean"` is `MEAN`, `value()` gives it). `DataExplorer` requires its title, start, end and selectors (`NullPointerException`). The SDK sets no size limit: bound the chart data per asset, as `HISTORY` does.
- On the message an evidence is `{"type": ..., "payload": {...}}`; the record's `type()` is the wire type and the harness gives the typed record back (`evidences.get(1)` is an `Evidence.LineChart`); a type the SDK does not know decodes into `Evidence.Other`.
- Charts are Highcharts configs: `LineChart` and `BarChart` take `xAxis` and `yAxis` maps (camelCase keys, as Highcharts spells them) and any other option in `extra`; `Series.line(name, data)`, `Series.bar(...)` and `Series.of(...)` (no type: the chart's default) take a list of numbers or `[x, y]` pairs; the full constructor is `new Evidence.Series(name, type, data, extra)` (`type` `null` for the chart's default). The `extra` map of a chart or a series is flattened into its payload after the known keys (`Map.of("color", "red")` arrives as `"color": "red"`); a `null` field is left out, an empty axis map goes as `{}`. `Dynacard` has no axis fields: the platform presets them, and axes put in its `extra` are sent as they are. Every chart takes an optional timestamp, first.
- A data-explorer window comes from the reading (`reading.timestamp()`) or the app's clock, as `Instant`s (UTC on the wire, six fractional digits: `2026-12-09T10:00:00.000000Z`), never `Instant.now()` in code a test drives on a virtual clock.
