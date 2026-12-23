# Parameters: per-asset tunable values (Java)

The page is [../parameters.md](../parameters.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
```java
package kelvin.app;

import ai.kelvin.sdk.AppConfiguration;
import ai.kelvin.sdk.AssetInfo;
import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Parameters;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  private final Set<String> baselineSent = new HashSet<>(); // assets whose baseline this app already wrote
  private final Map<String, Map<String, ParameterValue>> lastParameters = new HashMap<>(); // to see an edit

  Main(KelvinApp.Builder builder) {
    app =
        builder
            .onConnect(this::connected)
            .onConfiguration(this::configured)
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

  private void checkTemperature(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double limit = parameter(asset, "max_temperature", 80.0); // per message: the newest manifest's value
    boolean inAlert = reading.payload() > limit;
    LOG.info("temperature checked: asset={} limit={} alert={}", asset, limit, inAlert);
    app.publish(BooleanData.of(Krn.assetDatastream(asset, "temperature_alert"), inAlert));

    // The app writes a parameter, once per asset.
    if (parameter(asset, "baseline_temperature", 0.0) == 0.0 && baselineSent.add(asset)) {
      app.publish(
          Parameters.builder()
              .parameter(
                  Krn.assetParameter(asset, "baseline_temperature"),
                  reading.payload(),
                  "learned from the first sample") // the comment is optional
              .build());
    }
  }

  /** A per-asset parameter of the newest runtime manifest, or the fallback (keep it equal to defaults.parameters). */
  private double parameter(String asset, String name, double fallback) {
    return app.configuration()
        .asset(asset)
        .flatMap(info -> info.parameter(name))
        .map(ParameterValue::asDouble)
        .orElse(fallback);
  }

  /** Optional, to see an edit: keep the first manifest's parameters, then diff each change with them. */
  private void connected() {
    for (AssetInfo asset : app.configuration().assets().values()) {
      lastParameters.put(asset.name(), asset.parameters());
    }
  }

  private void configured(AppConfiguration configuration) { // a later manifest that changes anything
    for (AssetInfo asset : configuration.assets().values()) {
      Map<String, ParameterValue> old = lastParameters.put(asset.name(), asset.parameters());
      if (old != null && !old.equals(asset.parameters())) {
        LOG.info("parameters changed: asset={} old={} new={}", asset.name(), old, asset.parameters());
      }
    }
    lastParameters.keySet().removeIf(name -> !configuration.assets().containsKey(name)); // removed assets
  }
}
```

## Configuration and parameters
Each edit brings a new runtime manifest, and `app.configuration()` returns its snapshot from then on. The Code reads `app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback)` on every message, so an edit applies to the next message with no restart and no callback; `onConfiguration` is for resetting state, not for caching the value.

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Parameters;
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

  // fromAppYaml does not read defaults.parameters: set the asset's values explicitly.
  private static RuntimeManifest manifest(double limit, double baseline) {
    Map<String, Object> parameters = Map.of("max_temperature", limit, "baseline_temperature", baseline);
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", parameters, Map.of()).build();
  }

  private static KelvinAppTest harness(RuntimeManifest manifest) {
    return new KelvinAppTest(builder -> new Main(builder).app(), manifest);
  }

  private static List<Boolean> alerts(KelvinAppTest harness) {
    return harness.outputs(Filter.type(BooleanData.class)).stream().map(BooleanData::payload).toList();
  }

  @Test
  void usesTheAssetParameter() {
    try (KelvinAppTest harness = harness(manifest(100.0, 0.0)).connect()) {
      harness.publish(NumberData.of(TEMPERATURE, 95.0));
      harness.runUntilIdle();

      assertEquals(List.of(false), alerts(harness));
    }
  }

  @Test
  void aRuntimeEditAppliesWithoutRestart() {
    try (KelvinAppTest harness = harness(manifest(100.0, 0.0)).connect()) {
      harness.publish(manifest(80.0, 0.0)); // a second manifest is a runtime parameter edit
      harness.runUntilIdle();
      harness.publish(NumberData.of(TEMPERATURE, 95.0));
      harness.runUntilIdle();

      assertEquals(List.of(true), alerts(harness));
    }
  }

  @Test
  void writesTheBaselineOnce() {
    try (KelvinAppTest harness = harness(manifest(100.0, 0.0)).connect()) {
      harness.publish(NumberData.of(TEMPERATURE, 70.0));
      harness.publish(NumberData.of(TEMPERATURE, 72.0));
      harness.runUntilIdle();

      List<Parameters> writes = harness.outputs(Filter.type(Parameters.class));
      assertEquals(1, writes.size());
      Parameters.ResourceParameters group = writes.get(0).resourceParameters().get(0); // one group per asset
      assertEquals(Krn.asset("pump-001"), group.resource());
      assertEquals(
          List.of(new Parameters.Parameter("baseline_temperature", 70.0, "learned from the first sample")),
          group.parameters());
    }
  }

  @Test
  void aLearnedBaselineIsNotWrittenAgain() {
    try (KelvinAppTest harness = harness(manifest(100.0, 65.0)).connect()) {
      harness.publish(NumberData.of(TEMPERATURE, 70.0));
      harness.runUntilIdle();

      assertEquals(List.of(), harness.outputs(Filter.type(Parameters.class)));
    }
  }
}
```

## Rules
- `app.configuration().asset(asset)` is the newest manifest's view of the asset; `.flatMap(a -> a.parameter(name))` names a declared parameter (an undeclared one is empty: the fallback applies). Keep the fallback equal to `defaults.parameters`, and never keep the value in a field to use later: a runtime edit would be missed.
- `ParameterValue` is sealed (`BooleanValue`, `LongValue`, `DoubleValue`, `StringValue`): `asDouble()` reads `80` or `80.0`, `asLong()` a number without a fraction, `asBoolean()`, `asString()`; another kind throws `KelvinException`, which the SDK logs as the callback's failure (that message is lost). To read a value of any kind without converting: `raw()` (a `Boolean`, `Long`, `Double` or `String`, as it came), or a `switch` over the four records (`case ParameterValue.DoubleValue d -> d.value()`).
- No asset-change callback: `onConfiguration` gets the whole snapshot of a later manifest that changes anything (not of the first, which `onConnect` reads), and does not say what changed; keep the last parameters per asset to diff them. `AssetInfo` and its maps are immutable; a new manifest brings new ones.
- The app writes parameters with `Parameters.builder().parameter(Krn.assetParameter(asset, name), value, comment)` (`comment` may be left out); one message sets several parameters on several assets, grouped per asset on the wire (`resourceParameters()`, a `ResourceParameters` per asset with its `Krn.asset(asset)`). `value` is a JSON scalar (`Boolean`, a number, `String`); anything else throws `IllegalArgumentException`. Write only declared parameters: `kelvin app validate` does not read the code. `.resource(Krn.appVersion(app, version))` targets another app version; the default is this app.
