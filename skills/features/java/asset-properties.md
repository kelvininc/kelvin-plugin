# Asset properties: platform metadata (Java)

The page is [../asset-properties.md](../asset-properties.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
```java
package kelvin.app;

import ai.kelvin.sdk.AssetInfo;
import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import java.util.Locale;
import java.util.Optional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;

  Main(KelvinApp.Builder builder) {
    app = builder.onData(Filter.inputs("temperature").as(NumberData.class), this::checkTemperature).build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    try (KelvinApp app = new Main(KelvinApp.builder()).app()) {
      app.run();
    }
  }

  private void checkTemperature(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    Optional<AssetInfo> info = app.configuration().asset(asset); // properties, parameters, datastreams, title, type
    Optional<Double> rated = info.flatMap(a -> number(a, "rated_temperature")); // empty when the platform has none
    if (rated.isEmpty()) {
      LOG.warn("property not set on the platform, skipping: asset={} property=rated_temperature", asset);
      return; // no app-side default
    }
    if (reading.payload() > rated.get()) {
      String name = info.map(AssetInfo::title).orElse(asset); // title is null when the platform sent none
      String text = String.format(Locale.ROOT, "%s: temperature %.1f above rated %.1f", name, reading.payload(), rated.get());
      app.publish(StringData.of(Krn.assetDatastream(asset, "alert_message"), text));
    }
  }

  /** A property as a number: an integer, a number, or text holding one; empty when not set or not numeric. */
  private static Optional<Double> number(AssetInfo asset, String name) {
    return asset.property(name)
        .flatMap(
            value ->
                switch (value) {
                  case ParameterValue.LongValue i -> Optional.of((double) i.value());
                  case ParameterValue.DoubleValue n -> Optional.of(n.value());
                  case ParameterValue.StringValue s -> parse(s.value()); // typed as text on the platform
                  default -> Optional.empty(); // a boolean or a list
                });
  }

  private static Optional<Double> parse(String text) {
    try {
      return Optional.of(Double.parseDouble(text.strip()));
    } catch (NumberFormatException e) {
      return Optional.empty();
    }
  }
}
```

## Configuration and parameters
The Code reads `app.configuration().asset(asset).flatMap(a -> a.property(name))` at decision time, so the next message uses an edited value; an empty `Optional` means not set, so log and skip rather than invent a value. A later manifest that changes reaches `onConfiguration` as a whole snapshot: diff `asset.properties()` with the last one kept to react to an edit ([parameters.md](../parameters.md) shows the diff).

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Krn TEMPERATURE = Krn.assetDatastream("pump-001", "temperature");

  private static RuntimeManifest manifest(Map<String, ?> properties) {
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", Map.of(), properties).build();
  }

  private static List<Object> alerts(RuntimeManifest manifest, RuntimeManifest... edits) {
    try (KelvinAppTest harness = new KelvinAppTest(builder -> new Main(builder).app(), manifest).connect()) {
      for (RuntimeManifest edit : edits) {
        harness.publish(edit); // a second manifest is a runtime property edit
        harness.runUntilIdle();
      }
      harness.publish(NumberData.of(TEMPERATURE, 95.0));
      harness.runUntilIdle();
      return harness.payloads("alert_message");
    }
  }

  @Test
  void usesTheAssetProperty() {
    assertEquals(List.of("pump-001: temperature 95.0 above rated 90.0"), alerts(manifest(Map.of("rated_temperature", 90.0))));
  }

  @Test
  void aMissingPropertySkipsTheDecision() {
    assertEquals(List.of(), alerts(manifest(Map.of())));
  }

  @Test
  void aRuntimeEditAppliesToTheNextMessage() {
    assertEquals(List.of(), alerts(manifest(Map.of("rated_temperature", 90.0)), manifest(Map.of("rated_temperature", 100.0))));
  }

  @Test
  void aPropertyTypedAsTextIsRead() {
    assertEquals(1, alerts(manifest(Map.of("rated_temperature", "90"))).size());
    assertEquals(List.of(), alerts(manifest(Map.of("rated_temperature", List.of(90.0, 95.0)))), "a list is not a rating");
  }
}
```

## Rules
- `flags.enable_runtime_update.resource_properties` is the platform's: the SDK does not act on it, and the harness applies whatever manifest a test publishes.
- Read a property with `property(name)` or `properties()`, never `parameter(name)`: a property is not there, the lookup is empty and the fallback applies silently.
- `AssetInfo` is an immutable record of the newest manifest: `name()`, `title()`, `assetTypeName()`, `assetTypeTitle()` (each `null` when the platform sent none: branch per equipment class on `assetTypeName()`), `properties()`, `parameters()`, `datastreams()` (by IO name: `DatastreamInfo` with `datastreamName()`, the platform datastream, `unit()`, `way()`, `configuration()`). A runtime edit brings new ones: an `AssetInfo` kept across messages holds the old values, so look it up again.
- `PropertyValue` is sealed: the four scalars it shares with parameters (`BooleanValue`, `LongValue`, `DoubleValue`, `StringValue`) and `ListValue` (`asList()`). `asDouble()` and the other accessors throw `KelvinException` for another kind, and a value typed as text on the platform arrives as a `StringValue` even when it looks numeric: switch over the type, as `number` does.
- Tests: `addAsset(name, parameters, properties)` sets them (a property may be a list); `title`, `assetTypeName` and `assetTypeTitle` cannot be set by `ManifestBuilder` and stay `null`, so code reading them needs a fallback.
