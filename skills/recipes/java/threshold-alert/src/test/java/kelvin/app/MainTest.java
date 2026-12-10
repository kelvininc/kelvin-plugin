package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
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

  /** app.yaml's declaration plus pump-001; fromAppYaml reads no parameter defaults, so each asset gets its values. */
  private static ManifestBuilder manifest(double limit) {
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", parameters(limit), Map.of());
  }

  private static Map<String, Object> parameters(double limit) {
    return Map.of("max_temperature", limit, "temperature_hysteresis", 2.0);
  }

  private static KelvinAppTest harness(RuntimeManifest manifest) {
    return new KelvinAppTest(builder -> new Main(builder).app(), manifest);
  }

  private static Krn alert(String asset) {
    return Krn.assetDatastream(asset, "temperature_alert");
  }

  /** Publishes readings of one asset, then lets every handler finish before the test asserts. */
  private static void publish(KelvinAppTest harness, String asset, double... values) {
    for (double value : values) {
      harness.publish(NumberData.of(Krn.assetDatastream(asset, "temperature"), value));
    }
    harness.runUntilIdle();
  }

  @Test
  void aboveTheLimitPublishesTheAlertAndItsMessageAtTheReadingsTime() {
    Instant read = Instant.parse("2026-01-05T08:00:00Z");
    try (KelvinAppTest harness = harness(manifest(80.0).build()).connect()) {
      harness.publish(NumberData.of(Message.Envelope.at(read), Krn.assetDatastream("pump-001", "temperature"), 95.0));
      harness.runUntilIdle();

      assertEquals(List.of(true), harness.payloads("temperature_alert"));
      assertEquals(List.of("temperature 95.0 above limit 80.0"), harness.payloads("alert_message"));
      assertEquals(read, harness.outputs(Filter.type(BooleanData.class)).get(0).timestamp());
      assertEquals(read, harness.outputs(Filter.type(StringData.class)).get(0).timestamp());
    }
  }

  @Test
  void belowTheLimitPublishesTheClearedFlag() {
    try (KelvinAppTest harness = harness(manifest(80.0).build()).connect()) {
      publish(harness, "pump-001", 20.0);

      assertEquals(List.of(false), harness.payloads("temperature_alert"));
      assertEquals(List.of("temperature back to normal"), harness.payloads("alert_message"));
    }
  }

  @Test
  void onlyAChangeOfStateIsPublished() {
    try (KelvinAppTest harness = harness(manifest(80.0).build()).connect()) {
      publish(harness, "pump-001", 90.0, 91.0, 92.0, 10.0);

      assertEquals(List.of(true, false), harness.payloads("temperature_alert"));
    }
  }

  @Test
  void hysteresisHoldsTheAlertNearTheLimit() {
    try (KelvinAppTest harness = harness(manifest(80.0).build()).connect()) {
      publish(harness, "pump-001", 81.0, 79.0, 81.0, 78.5, 77.9); // clears at or below 80 - 2

      assertEquals(List.of(true, false), harness.payloads("temperature_alert"));
    }
  }

  @Test
  void theAlertClearsExactlyAtTheLimitMinusTheHysteresis() {
    try (KelvinAppTest harness = harness(manifest(80.0).build()).connect()) {
      publish(harness, "pump-001", 81.0, 78.01, 78.0); // 78.01 still holds it; 78.0 (= 80 - 2) clears it

      assertEquals(List.of(true, false), harness.payloads("temperature_alert"));
    }
  }

  @Test
  void exactlyAtTheLimitIsNotAnAlert() {
    try (KelvinAppTest harness = harness(manifest(80.0).build()).connect()) {
      publish(harness, "pump-001", 80.0); // the limit itself: > not >=

      assertEquals(List.of(false), harness.payloads("temperature_alert"));
    }
  }

  @Test
  void theLimitIsTheAssetsParameter() {
    try (KelvinAppTest harness = harness(manifest(100.0).build()).connect()) {
      publish(harness, "pump-001", 95.0);

      assertEquals(List.of(false), harness.payloads("temperature_alert"));
    }
  }

  @Test
  void anOperatorEditAppliesToTheNextReading() {
    try (KelvinAppTest harness = harness(manifest(100.0).build()).connect()) {
      publish(harness, "pump-001", 95.0);
      harness.publish(manifest(90.0).build()); // a new runtime manifest: the operator lowered the limit
      publish(harness, "pump-001", 95.0);

      assertEquals(List.of(false, true), harness.payloads("temperature_alert"));
    }
  }

  @Test
  void twoAssetsKeepSeparateStateAndLimits() {
    String other = "pump-001-b"; // named after the first asset, so renaming pump-001 renames both
    RuntimeManifest manifest = manifest(80.0).addAsset(other, parameters(100.0), Map.of()).build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      publish(harness, "pump-001", 95.0); // above its 80
      publish(harness, other, 95.0); // below its own 100, whatever pump-001's state
      publish(harness, "pump-001", 96.0); // still in alert: nothing new (one shared state would publish again)
      publish(harness, other, 101.0); // the other asset crosses its own limit

      List<BooleanData> alerts = harness.outputs(Filter.type(BooleanData.class));
      assertEquals(List.of(alert("pump-001"), alert(other), alert(other)), alerts.stream().map(BooleanData::resource).toList());
      assertEquals(List.of(true, false, true), alerts.stream().map(BooleanData::payload).toList());
    }
  }
}
