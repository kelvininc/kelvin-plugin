package kelvin.app;

import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.ControlChangeAck;
import ai.kelvin.sdk.message.ControlChangeStatus;
import ai.kelvin.sdk.message.DataMessage;
import ai.kelvin.sdk.message.NumberData;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Control change handler: a setpoint for valve_setpoint arrives in onControlChange, is checked against the
 * asset's min_setpoint and max_setpoint, written to the equipment and acknowledged applied, rejected or
 * failed; an applied value is mirrored on valve_position.
 */
public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  /** Writes a setpoint to the equipment (a PLC, Modbus, a vendor API); throws when the write fails. */
  interface SetpointWriter {
    void write(String asset, double value) throws Exception;
  }

  private final KelvinApp app;
  private final SetpointWriter writer;

  Main(KelvinApp.Builder builder, SetpointWriter writer) {
    this.writer = writer;
    app = builder.onControlChange(this::onSetpoint).build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    SetpointWriter writer = (asset, value) -> LOG.info("setpoint written: asset={} value={}", asset, value);
    try (KelvinApp app = new Main(KelvinApp.builder(), writer).app()) {
      app.run();
    }
  }

  private void onSetpoint(DataMessage setpoint) {
    if (!(setpoint.resource() instanceof Krn.AssetDatastream target)) {
      return; // a control change always arrives on an asset datastream
    }
    if (!(setpoint instanceof NumberData number)) {
      ack(setpoint, target, ControlChangeStatus.State.REJECTED, "not a number");
      return;
    }
    String asset = target.asset();
    double value = number.payload();
    double low = parameter(asset, "min_setpoint", 0.0); // read on every setpoint: an edit applies at once
    double high = parameter(asset, "max_setpoint", 100.0);
    if (!(low <= value && value <= high)) { // the limits themselves are inside
      LOG.warn("setpoint rejected: asset={} value={} low={} high={} change={}", asset, value, low, high, setpoint.traceId());
      ack(setpoint, target, ControlChangeStatus.State.REJECTED, value + " outside [" + low + ", " + high + "]");
      return;
    }
    try {
      writer.write(asset, value);
    } catch (Exception e) {
      LOG.error("setpoint write failed: asset={} value={}", asset, value, e);
      ack(setpoint, target, ControlChangeStatus.State.FAILED, "write failed: " + e.getMessage());
      return;
    }
    ack(setpoint, target, ControlChangeStatus.State.APPLIED, "applied");
    app.publish(NumberData.of(Krn.assetDatastream(asset, "valve_position"), value));
  }

  /** The acknowledgement on the setpoint's datastream: the state, the reason the operator reads, the change's id. */
  private void ack(DataMessage setpoint, Krn.AssetDatastream target, ControlChangeStatus.State state, String reason) {
    ControlChangeAck.Builder ack = ControlChangeAck.builder().resource(target).state(state).message(reason);
    changeId(setpoint).ifPresent(ack::controlChangeId);
    app.publish(ack.build());
  }

  /**
   * The control change's id: the platform sends it as the trace id, a UUID. Any other trace id still
   * gets its acknowledgement, without the id, as ControlChangeAck.of does: a written valve is never
   * left unanswered.
   */
  private static Optional<UUID> changeId(DataMessage setpoint) {
    String traceId = setpoint.traceId();
    if (traceId == null) {
      return Optional.empty();
    }
    try {
      return Optional.of(UUID.fromString(traceId));
    } catch (IllegalArgumentException e) {
      LOG.warn("trace id {} is not a UUID: the acknowledgement carries no change id", traceId);
      return Optional.empty();
    }
  }

  /** A per-asset parameter of the current runtime manifest, or the fallback. */
  private double parameter(String asset, String name, double fallback) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }
}
