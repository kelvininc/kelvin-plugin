package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Threshold alert: each temperature reading is compared with the asset's max_temperature; the
 * temperature_alert flag and an alert_message go out when the state changes, not on every sample.
 */
public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  private final Map<String, Boolean> lastState = new HashMap<>(); // per asset; the dispatcher thread only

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
    double value = reading.payload();
    double limit = parameter(asset, "max_temperature", 80.0); // read on every reading: an edit applies at once
    double hysteresis = parameter(asset, "temperature_hysteresis", 2.0); // 0 turns it off

    Boolean last = lastState.get(asset); // null before the asset's first reading
    // Raise above the limit; clear at or below limit - hysteresis, so a value hovering at the limit
    // does not flip the flag on every sample.
    boolean inAlert = value > (Boolean.TRUE.equals(last) ? limit - hysteresis : limit);
    if (last != null && last == inAlert) {
      return; // unchanged, nothing to publish
    }
    lastState.put(asset, inAlert);

    LOG.info("temperature checked: asset={} value={} limit={} alert={}", asset, value, limit, inAlert);
    String text =
        inAlert
            ? String.format(Locale.ROOT, "temperature %.1f above limit %.1f", value, limit)
            : "temperature back to normal";
    // The outputs describe the reading, not the moment it was processed: its timestamp, one envelope each.
    Krn alert = Krn.assetDatastream(asset, "temperature_alert");
    app.publish(BooleanData.of(Message.Envelope.at(reading.timestamp()), alert, inAlert));
    Krn message = Krn.assetDatastream(asset, "alert_message");
    app.publish(StringData.of(Message.Envelope.at(reading.timestamp()), message, text));
  }

  /** A per-asset parameter of the current runtime manifest, or the fallback. */
  private double parameter(String asset, String name, double fallback) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }
}
