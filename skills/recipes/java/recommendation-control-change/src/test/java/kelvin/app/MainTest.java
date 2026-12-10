package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Evidence;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Recommendation;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.schedule.VirtualClock;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Instant START = Instant.parse("2026-01-05T08:00:00Z");
  private static final Duration COOLDOWN = Duration.ofSeconds(900);
  private static final double SETPOINT = 1600.0; // the current setpoint the tests read back; 5% less is 1520

  /** The asset's parameters: app.yaml's defaults (fromAppYaml reads none) with the overrides. */
  private static Map<String, Object> parameters(Map<String, Object> overrides) {
    Map<String, Object> values = new HashMap<>();
    values.put("max_speed", 1800.0);
    values.put("speed_reduction_percent", 5.0);
    values.put("speed_hysteresis", 50.0);
    values.put("action_cooldown_seconds", (double) COOLDOWN.toSeconds());
    values.put("closed_loop", false);
    values.putAll(overrides);
    return values;
  }

  private static ManifestBuilder manifest(Map<String, Object> overrides) {
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("motor-01", parameters(overrides), Map.of());
  }

  private static KelvinAppTest harness(RuntimeManifest manifest) {
    VirtualClock clock = new VirtualClock(START); // the app's clock: the cooldown and the expiration run on it
    return new KelvinAppTest(builder -> new Main(builder, clock).app(), manifest, clock);
  }

  private static List<Recommendation> recommendations(KelvinAppTest harness) {
    return harness.outputs(Filter.type(Recommendation.class));
  }

  /** The setpoints the recommendations propose, in order. */
  private static List<Object> proposed(KelvinAppTest harness) {
    return recommendations(harness).stream().map(r -> r.actions().controlChanges().get(0).payload()).toList();
  }

  /** Publishes one reading and lets every handler finish before the test asserts. */
  private static void publish(KelvinAppTest harness, String asset, String stream, double value) {
    harness.publish(NumberData.of(Krn.assetDatastream(asset, stream), value));
    harness.runUntilIdle();
  }

  private static void speed(KelvinAppTest harness, double... values) {
    for (double value : values) {
      publish(harness, "motor-01", "motor_speed", value);
    }
  }

  /** The platform reports the current setpoint: a recommendation can now be relative to it. */
  private static void arm(KelvinAppTest harness, double setpoint) {
    publish(harness, "motor-01", "speed_setpoint", setpoint);
  }

  @Test
  void recommendsRelativeToTheCurrentSetpoint() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1900.0);

      assertEquals(1, recommendations(harness).size());
      Recommendation recommendation = recommendations(harness).get(0);
      assertEquals(Krn.asset("motor-01"), recommendation.resource());
      assertEquals("speed_reduction", recommendation.recommendationType());
      assertNull(recommendation.state()); // only autoAccepted sets one
      assertEquals(
          "Motor speed 1900 rpm exceeds 1800 rpm; reduce the setpoint from 1600 to 1520 rpm (5.0% less).",
          recommendation.description());
      assertEquals(START.plus(Main.EXPIRATION), recommendation.expirationDate()); // on the app's clock
      Recommendation.RecommendationControlChange change = recommendation.actions().controlChanges().get(0);
      assertEquals(Krn.assetDatastream("motor-01", "speed_setpoint"), change.resource());
      assertEquals(1520.0, change.payload()); // 5% below the setpoint read back, not below the measured speed
      assertEquals(600.0, change.expirationDelta()); // 10 minutes, counted from the acceptance
      assertEquals(3, change.retries());
      assertEquals(60, change.timeout()); // the retry interval, in seconds
      Evidence.Markdown why = (Evidence.Markdown) recommendation.evidences().get(0);
      assertEquals("Why", why.title());
      assertTrue(why.markdown().contains("setpoint **1600 rpm**"), why.markdown());
    }
  }

  @Test
  void noSetpointSeenRecommendsNothingUntilOneArrives() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      speed(harness, 1900.0); // above the limit, but relative to what?
      assertEquals(List.of(), recommendations(harness));
      arm(harness, 1000.0);
      speed(harness, 1900.0); // the next sample above the limit recommends

      assertEquals(List.of(950.0), proposed(harness));
    }
  }

  @Test
  void usesTheLatestSetpoint() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      arm(harness, 1600.0);
      speed(harness, 1900.0, 1700.0); // out, then back in band
      harness.advanceTime(COOLDOWN.plusSeconds(1));
      arm(harness, 1000.0); // the operator moved the setpoint meanwhile
      speed(harness, 1900.0);

      assertEquals(List.of(1520.0, 950.0), proposed(harness));
    }
  }

  @Test
  void theReductionIsTheAssetsParameter() {
    try (KelvinAppTest harness = harness(manifest(Map.of("speed_reduction_percent", 10.0)).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1900.0);

      assertEquals(List.of(1440.0), proposed(harness));
    }
  }

  @Test
  void closedLoopAutoAccepts() {
    try (KelvinAppTest harness = harness(manifest(Map.of("closed_loop", true)).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1900.0);

      assertEquals(Recommendation.State.AUTO_ACCEPTED, recommendations(harness).get(0).state());
    }
  }

  @Test
  void onePerExcursion() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1900.0, 1950.0, 1700.0); // out, still out, back below 1800 - 50
      harness.advanceTime(COOLDOWN.plusSeconds(1));
      speed(harness, 1900.0); // a new excursion after the cooldown

      assertEquals(2, recommendations(harness).size());
    }
  }

  @Test
  void chatterInsideTheHysteresisBandRaisesOnce() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1810.0, 1790.0, 1810.0, 1760.0, 1810.0); // never below 1750

      assertEquals(1, recommendations(harness).size());
    }
  }

  @Test
  void aNewExcursionWithinTheCooldownWaits() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1900.0, 1700.0);
      harness.advanceTime(COOLDOWN.dividedBy(2));
      speed(harness, 1900.0); // back out, but only half the cooldown has passed
      assertEquals(1, recommendations(harness).size());
      harness.advanceTime(COOLDOWN);
      speed(harness, 1900.0); // still out, the cooldown is over: raise

      assertEquals(2, recommendations(harness).size());
    }
  }

  @Test
  void recommendsAgainAfterTheExpirationWhileStillHigh() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1900.0);
      harness.advanceTime(Main.EXPIRATION.dividedBy(2));
      speed(harness, 1900.0); // still open: nothing new
      assertEquals(1, recommendations(harness).size());
      harness.advanceTime(Main.EXPIRATION);
      speed(harness, 1900.0); // expired, still too fast: raise again

      assertEquals(2, recommendations(harness).size());
    }
  }

  @Test
  void inBandAndAtTheLimitRecommendNothing() {
    try (KelvinAppTest harness = harness(manifest(Map.of()).build()).connect()) {
      arm(harness, SETPOINT);
      speed(harness, 1000.0, 1800.0); // the limit itself: > not >=

      assertEquals(List.of(), recommendations(harness));
    }
  }

  @Test
  void twoAssetsRecommendIndependently() {
    RuntimeManifest manifest = manifest(Map.of()).addAsset("motor-02", parameters(Map.of()), Map.of()).build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      publish(harness, "motor-01", "speed_setpoint", 1600.0);
      publish(harness, "motor-02", "speed_setpoint", 1000.0);
      publish(harness, "motor-01", "motor_speed", 1900.0); // motor-01 out of band
      publish(harness, "motor-02", "motor_speed", 1000.0); // motor-02 fine

      assertEquals(List.of(Krn.asset("motor-01")), recommendations(harness).stream().map(r -> r.resource()).toList());
      assertEquals(List.of(1520.0), proposed(harness)); // motor-01's own setpoint
    }
  }
}
