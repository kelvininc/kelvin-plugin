package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.ControlChange;
import ai.kelvin.sdk.message.Evidence;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.Recommendation;
import ai.kelvin.sdk.schedule.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Recommendation with an embedded control change: when motor_speed leaves its band, a speed_reduction
 * recommendation proposes a speed_setpoint lower than the current one (read back from the same stream), with
 * Markdown evidence; one per excursion, none within the per-asset cooldown, auto-accepted when closed_loop.
 */
public final class Main {
  /** How long the operator has to act; also the re-raise period while the speed stays out of band. */
  static final Duration EXPIRATION = Duration.ofHours(1);

  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  /** What the app keeps per asset. */
  private static final class AssetState {
    Double setpoint; // the current speed_setpoint, read back; null until seen
    boolean open; // a recommendation went out during the current excursion
    Instant raisedAt; // when, on the app's clock; null before the first one
  }

  private final KelvinApp app;
  private final Clock clock;
  private final Map<String, AssetState> state = new HashMap<>(); // both handlers run on the dispatcher thread

  Main(KelvinApp.Builder builder, Clock clock) {
    this.clock = clock;
    app =
        builder
            .onData(Filter.inputs("speed_setpoint").as(NumberData.class), this::trackSetpoint)
            .onData(Filter.inputs("motor_speed").as(NumberData.class), this::checkSpeed)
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

  /** The setpoint this app commands, read back so that a change can be relative to it. */
  private void trackSetpoint(NumberData reading) {
    if (reading.resource() instanceof Krn.AssetDatastream input) {
      state.computeIfAbsent(input.asset(), a -> new AssetState()).setpoint = reading.payload();
    }
  }

  private void checkSpeed(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double speed = reading.payload();
    // Per-asset parameters, read on every message so that an operator edit applies at once.
    double maxSpeed = number(asset, "max_speed", 1800.0);
    double reductionPercent = number(asset, "speed_reduction_percent", 5.0);
    double hysteresis = number(asset, "speed_hysteresis", 50.0); // back in band at or below max_speed - hysteresis
    double cooldownSeconds = number(asset, "action_cooldown_seconds", 900.0); // between two recommendations
    AssetState st = state.computeIfAbsent(asset, a -> new AssetState());

    if (speed <= maxSpeed - hysteresis) {
      st.open = false; // back in band: the next excursion may recommend, after the cooldown
      return;
    }
    if (speed <= maxSpeed) {
      return; // inside the hysteresis band: no change either way
    }
    if (st.setpoint == null) {
      LOG.warn("speed above limit but no setpoint seen yet: asset={} speed={}", asset, speed);
      return; // nothing to recommend relative to; the next setpoint reading arms the asset
    }
    Instant now = clock.now();
    if (st.raisedAt != null) {
      double since = Duration.between(st.raisedAt, now).toMillis() / 1000.0;
      if (since < cooldownSeconds || (st.open && since < EXPIRATION.toSeconds())) {
        return; // too soon after the last one, or the one sent is still open
      }
    }

    double setpoint = st.setpoint;
    double target = setpoint * (1 - reductionPercent / 100);
    st.open = true;
    st.raisedAt = now;
    LOG.warn("speed above limit: asset={} speed={} max_speed={} target={}", asset, speed, maxSpeed, target);
    app.publish(
        Recommendation.builder()
            .resource(Krn.asset(asset))
            .type("speed_reduction") // declared under recommendations.outputs
            .description(
                String.format(
                    Locale.ROOT,
                    "Motor speed %.0f rpm exceeds %.0f rpm; reduce the setpoint from %.0f to %.0f rpm (%s%% less).",
                    speed,
                    maxSpeed,
                    setpoint,
                    target,
                    reductionPercent))
            .controlChange(
                ControlChange.builder() // a builder: the recommendation nests it
                    .resource(Krn.assetDatastream(asset, "speed_setpoint")) // under control_changes.outputs
                    .value(target)
                    .expiresIn(Duration.ofMinutes(10)) // counted from the acceptance
                    .retries(3)
                    .retryInterval(Duration.ofSeconds(60)))
            .evidence(
                new Evidence.Markdown(
                    "Why",
                    String.format(
                        Locale.ROOT,
                        "Observed **%.0f rpm**, limit **%.0f rpm**; setpoint **%.0f rpm**.",
                        speed,
                        maxSpeed,
                        setpoint)))
            .expiresAt(clock.now().plus(EXPIRATION)) // counted on the app's clock, virtual in the tests
            .autoAccepted(flag(asset, "closed_loop")) // the app's own switch; false when the request is silent
            .build());
  }

  private double number(String asset, String name, double fallback) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }

  private boolean flag(String asset, String name) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asBoolean).orElse(false);
  }
}
