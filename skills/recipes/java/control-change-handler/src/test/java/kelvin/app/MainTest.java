package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.ControlChangeAck;
import ai.kelvin.sdk.message.ControlChangeStatus.State;
import ai.kelvin.sdk.message.DataMessage;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.message.StringData;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.net.ConnectException;
import java.nio.file.Path;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private final List<String> written = new CopyOnWriteArrayList<>(); // what the writer was asked to apply

  /** fromAppYaml declares valve_setpoint as a control change input: the SDK routes it to onControlChange. */
  private static ManifestBuilder manifest() {
    return ManifestBuilder.fromAppYaml(APP_YAML).addAsset("valve-01", limits(0.0, 100.0), Map.of());
  }

  private static Map<String, Object> limits(double low, double high) {
    return Map.of("min_setpoint", low, "max_setpoint", high);
  }

  private KelvinAppTest harness(RuntimeManifest manifest, Main.SetpointWriter writer) {
    return new KelvinAppTest(builder -> new Main(builder, writer).app(), manifest);
  }

  private KelvinAppTest harness(RuntimeManifest manifest) {
    return harness(manifest, (asset, value) -> written.add(asset + "=" + value));
  }

  /** A setpoint as the platform delivers it: a plain value on the datastream, the change's id as the trace id. */
  private static DataMessage setpoint(UUID changeId, String asset, double value) {
    Message.Envelope envelope = new Message.Envelope(UUID.randomUUID(), changeId.toString(), null, Instant.now());
    return NumberData.of(envelope, Krn.assetDatastream(asset, "valve_setpoint"), value);
  }

  private static List<ControlChangeAck> acks(KelvinAppTest harness) {
    return harness.outputs(Filter.type(ControlChangeAck.class));
  }

  private static List<State> states(KelvinAppTest harness) {
    return acks(harness).stream().map(ControlChangeAck::state).toList();
  }

  @Test
  void inRangeIsWrittenAppliedAndMirrored() {
    UUID changeId = UUID.randomUUID();
    try (KelvinAppTest harness = harness(manifest().build()).connect()) {
      harness.publish(setpoint(changeId, "valve-01", 55.0));
      harness.runUntilIdle();

      ControlChangeAck ack = acks(harness).get(0);
      assertEquals(State.APPLIED, ack.state());
      assertEquals("applied", ack.message());
      assertEquals(changeId, ack.controlChangeId()); // the platform matches the ack to its change
      assertEquals(Krn.assetDatastream("valve-01", "valve_setpoint"), ack.resource());
      assertEquals(List.of("valve-01=55.0"), written);
      assertEquals(List.of(55.0), harness.payloads("valve_position"));
    }
  }


  /** A trace id that is not a UUID: still written, acknowledged without a change id, and mirrored. */
  @Test
  void aTraceIdThatIsNotAUuidStillGetsItsAcknowledgement() {
    Message.Envelope envelope = new Message.Envelope(UUID.randomUUID(), "not-a-uuid", null, Instant.now());
    try (KelvinAppTest harness = harness(manifest().build()).connect()) {
      harness.publish(NumberData.of(envelope, Krn.assetDatastream("valve-01", "valve_setpoint"), 55.0));
      harness.runUntilIdle();

      ControlChangeAck ack = acks(harness).get(0);
      assertEquals(State.APPLIED, ack.state());
      assertNull(ack.controlChangeId());
      assertEquals(List.of("valve-01=55.0"), written);
      assertEquals(List.of(55.0), harness.payloads("valve_position"));
    }
  }
  @Test
  void outOfRangeIsRejectedAndNotWritten() {
    try (KelvinAppTest harness = harness(manifest().build()).connect()) {
      harness.publish(setpoint(UUID.randomUUID(), "valve-01", 150.0));
      harness.publish(setpoint(UUID.randomUUID(), "valve-01", -1.0));
      harness.runUntilIdle();

      assertEquals(List.of(State.REJECTED, State.REJECTED), states(harness));
      assertEquals("150.0 outside [0.0, 100.0]", acks(harness).get(0).message());
      assertEquals(List.of(), written);
      assertEquals(List.of(), harness.payloads("valve_position"));
    }
  }

  @Test
  void theLimitsThemselvesAreInside() {
    try (KelvinAppTest harness = harness(manifest().build()).connect()) {
      harness.publish(setpoint(UUID.randomUUID(), "valve-01", 0.0));
      harness.publish(setpoint(UUID.randomUUID(), "valve-01", 100.0));
      harness.runUntilIdle();

      assertEquals(List.of(State.APPLIED, State.APPLIED), states(harness));
      assertEquals(List.of(0.0, 100.0), harness.payloads("valve_position"));
    }
  }

  @Test
  void aFailedWriteIsAcknowledgedAsFailed() {
    Main.SetpointWriter broken = (asset, value) -> {
      throw new ConnectException("PLC unreachable");
    };
    try (KelvinAppTest harness = harness(manifest().build(), broken).connect()) {
      harness.publish(setpoint(UUID.randomUUID(), "valve-01", 55.0));
      harness.runUntilIdle();

      assertEquals(List.of(State.FAILED), states(harness));
      assertEquals("write failed: PLC unreachable", acks(harness).get(0).message());
      assertEquals(List.of(), harness.payloads("valve_position"));
    }
  }

  @Test
  void eachAssetHasItsOwnLimits() {
    RuntimeManifest manifest = manifest().addAsset("valve-02", limits(10.0, 50.0), Map.of()).build();
    try (KelvinAppTest harness = harness(manifest).connect()) {
      harness.publish(setpoint(UUID.randomUUID(), "valve-01", 70.0));
      harness.publish(setpoint(UUID.randomUUID(), "valve-02", 70.0)); // above its 50
      harness.publish(setpoint(UUID.randomUUID(), "valve-02", 5.0)); // below its 10
      harness.publish(setpoint(UUID.randomUUID(), "valve-02", 30.0));
      harness.runUntilIdle();

      assertEquals(List.of(State.APPLIED, State.REJECTED, State.REJECTED, State.APPLIED), states(harness));
      assertEquals(List.of("valve-01=70.0", "valve-02=30.0"), written);
      assertEquals(List.of(70.0, 30.0), harness.payloads("valve_position"));
    }
  }

  @Test
  void aValueThatIsNotANumberIsRejected() {
    try (KelvinAppTest harness = harness(manifest().build()).connect()) {
      harness.publish(StringData.of(Krn.assetDatastream("valve-01", "valve_setpoint"), "open"));
      harness.runUntilIdle();

      assertEquals(List.of(State.REJECTED), states(harness));
      assertEquals("not a number", acks(harness).get(0).message());
    }
  }
}
