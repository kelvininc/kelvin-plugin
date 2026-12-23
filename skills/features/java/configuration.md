# Configuration: app-level settings (Java)

The page is [../configuration.md](../configuration.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
Read the configuration into one immutable value in `onConnect`, and again in `onConfiguration`, which runs when a later manifest changes it; log old and new when they differ, never restart, never block.
```java
package kelvin.app;

import ai.kelvin.sdk.AppConfiguration;
import ai.kelvin.sdk.Configuration;
import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import java.util.Locale;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  /** The values the handlers read, replaced as a whole when the configuration changes. */
  record Settings(String alertPrefix, double maxTemperature) {
    static Settings of(Configuration configuration) {
      return new Settings(
          configuration.getString("alert_prefix").orElse("ALERT"),
          configuration.getDouble("max_temperature").orElse(80.0));
    }
  }

  private final KelvinApp app;
  private volatile Settings settings = new Settings("ALERT", 80.0); // volatile: a task or timer may read it

  Main(KelvinApp.Builder builder) {
    app =
        builder
            .onConnect(this::connected) // once connected, then whenever a later manifest changes it
            .onConfiguration(this::configure)
            .onData(Filter.inputs("temperature").as(NumberData.class), this::checkTemperature)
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

  private void connected() {
    configure(app.configuration());
  }

  private void configure(AppConfiguration configuration) {
    Settings old = settings;
    settings = Settings.of(configuration.configuration()); // the whole new configuration, not a diff
    if (!settings.equals(old)) {
      LOG.info("configuration: old={} new={}", old, settings);
    }
  }

  private void checkTemperature(NumberData reading) {
    Settings current = settings;
    if (reading.payload() > current.maxTemperature() && reading.resource() instanceof Krn.AssetDatastream input) {
      String text = String.format(Locale.ROOT, "%s: temperature %.1f", current.alertPrefix(), reading.payload());
      app.publish(StringData.of(Krn.assetDatastream(input.asset(), "alert_message"), text));
    }
  }
}
```

## Configuration and parameters
The Code reads each key with a typed getter of `Configuration` and a fallback (`getString("alert_prefix").orElse("ALERT")`) when connected (`onConnect`) and takes an update in `onConfiguration`; `app.configuration().configuration()` is the newest anywhere else. `config.yaml` (a local run) and the flag are on [../configuration.md](../configuration.md).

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

  // fromAppYaml seeds the configuration from defaults.configuration; configuration(...) replaces it whole.
  private static RuntimeManifest manifest(Map<String, ?> configuration) {
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001").configuration(configuration).build();
  }

  private static KelvinAppTest harness(RuntimeManifest manifest) {
    return new KelvinAppTest(builder -> new Main(builder).app(), manifest);
  }

  @Test
  void usesTheConfiguration() {
    try (KelvinAppTest harness = harness(manifest(Map.of("alert_prefix", "HOT", "max_temperature", 50.0))).connect()) {
      harness.publish(NumberData.of(TEMPERATURE, 60.0));
      harness.runUntilIdle();

      assertEquals(List.of("HOT: temperature 60.0"), harness.payloads("alert_message"));
    }
  }

  @Test
  void aRuntimeEditAppliesWithoutRestart() {
    try (KelvinAppTest harness = harness(manifest(Map.of("alert_prefix", "ALERT", "max_temperature", 80.0))).connect()) {
      harness.publish(manifest(Map.of("alert_prefix", "ALERT", "max_temperature", 50.0)));
      harness.runUntilIdle();
      harness.publish(NumberData.of(TEMPERATURE, 60.0));
      harness.runUntilIdle();

      assertEquals(List.of("ALERT: temperature 60.0"), harness.payloads("alert_message"));
    }
  }

  @Test
  void aKeyTheConfigurationLacksTakesTheFallback() {
    try (KelvinAppTest harness = harness(manifest(Map.of("alert_prefix", "WARN"))).connect()) {
      harness.publish(NumberData.of(TEMPERATURE, 80.0)); // the fallback limit, 80.0, is not exceeded
      harness.publish(NumberData.of(TEMPERATURE, 85.0));
      harness.runUntilIdle();

      assertEquals(List.of("WARN: temperature 85.0"), harness.payloads("alert_message"));
    }
  }
}
```

## Rules
- The first runtime manifest runs `onConnect`, never `onConfiguration`: read the configuration there (`app.configuration()`). A later manifest runs `onConfiguration` only when it differs from the last one in any part (the configuration, an asset, a parameter or property edit, a datastream), so it can run with the configuration unchanged: compare with your own copy to log the old value. A manifest resent unchanged (a redeploy, a reconnect) runs neither. `KelvinAppTest` and `ManifestBuilder` never read `config.yaml`: a test sets the configuration with `.configuration(Map.of(...))`, which replaces `defaults.configuration` whole.
- `Configuration` reads a key by path, nested keys joined by dots (`getString("mqtt.host")`): `getString`, `getDouble` (an integer or a number), `getLong` (no fraction: `2.0` reads, `2.5` throws), `getBoolean`, `get(path, Type.class)`; each is empty when the key is missing and throws `KelvinException` when the value has another type (`get(path, Type.class)` too, when the sub-tree does not fit the type). `raw()` is the whole configuration as it came: maps with string keys, lists, `String`, `Boolean`, `Long`, `Double` (`BigDecimal` beyond their range), `null`. Keep the fallback equal to `defaults.configuration`.
- A value written in a callback and read by a task, timer or schedule (another thread) is `volatile`, or an immutable record in a `volatile` field as above.
