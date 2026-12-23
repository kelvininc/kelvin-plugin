# Control changes (Java)

The page is [../control-changes.md](../control-changes.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.ControlChange;
import ai.kelvin.sdk.message.ControlChangeAck;
import ai.kelvin.sdk.message.ControlChangeStatus;
import ai.kelvin.sdk.message.DataMessage;
import ai.kelvin.sdk.message.NumberData;
import java.time.Duration;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  private final Set<String> open = new HashSet<>(); // assets with a pressure excursion already acted on
  final Map<Krn, ControlChangeStatus.State> status = new ConcurrentHashMap<>(); // last state per commanded stream

  Main(KelvinApp.Builder builder) {
    app =
        builder
            .onControlChange(this::onSetpoint) // INPUT: a plain value on a control_changes.inputs datastream
            .onData(Filter.inputs("pressure").as(NumberData.class), this::onPressure) // OUTPUT: standalone
            .onControlStatus(this::onStatus) // progress of the changes this app sent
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

  private void onSetpoint(DataMessage setpoint) {
    if (!(setpoint instanceof NumberData number) || !(setpoint.resource() instanceof Krn.AssetDatastream target)) {
      app.publish(ControlChangeAck.of(setpoint, ControlChangeStatus.State.REJECTED)); // not a number
      return;
    }
    double value = number.payload();
    double low = parameter(target.asset(), "min_setpoint", 0.0);
    double high = parameter(target.asset(), "max_setpoint", 100.0);
    if (value < low || value > high) {
      LOG.warn("control change rejected: {} {} outside [{}, {}] (change {})", target, value, low, high, setpoint.traceId());
      app.publish(ControlChangeAck.of(setpoint, ControlChangeStatus.State.REJECTED));
      return;
    }
    // Write the setpoint to the equipment here (PLC, Modbus, API); acknowledge State.FAILED when that throws.
    LOG.info("control change applied: {} {} (change {})", target, value, setpoint.traceId());
    app.publish(ControlChangeAck.of(setpoint, ControlChangeStatus.State.APPLIED));
  }

  private void onPressure(NumberData reading) { // OUTPUT: standalone (default: embed it in a Recommendation)
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    if (reading.payload() <= parameter(asset, "max_pressure", 50.0)) {
      open.remove(asset); // back in band: the next excursion may act again
      return;
    }
    if (!open.add(asset)) {
      return; // the stream fires on every sample: one control change per excursion
    }
    ControlChange change =
        ControlChange.builder()
            .resource(Krn.assetDatastream(asset, "pump_speed_setpoint")) // declared under control_changes.outputs
            .value(parameter(asset, "safe_pump_speed", 800.0))
            .expiresIn(Duration.ofMinutes(10)) // from now: standalone, an absolute date on the wire
            .retries(3)
            .retryInterval(Duration.ofSeconds(60)) // sent as timeout, whole seconds
            .build(); // build() mints the id: publish this object
    LOG.warn("pressure above limit, setpoint sent: asset={} control_change_id={}", asset, change.id());
    app.publish(change);
  }

  private void onStatus(ControlChangeStatus report) { // ready, sent, processed, applied, failed, rejected
    if (report.resource() != null) {
      status.put(report.resource(), report.state()); // also report.message(), report.controlChangeId()
    }
  }

  private double parameter(String asset, String name, double fallback) {
    return app.configuration().asset(asset).flatMap(a -> a.parameter(name)).map(ParameterValue::asDouble).orElse(fallback);
  }
}
```
`.from(ValuePoint.of(value, timestamp))` on the builder records the stream's value when the change was created ("from 750 to 800" in the UI). Pass it only when the app reads the commanded stream back (declared under `data_streams.inputs` as well; keep its last `NumberData` per asset in a filtered handler on that name); never invent it. Test: publish the commanded stream's reading first, then the excursion, and assert `change.from().value()` on the `ControlChange` output.

## Configuration and parameters
- `min_setpoint` / `max_setpoint` bound the commands the app accepts on `valve_setpoint`; `max_pressure` and `safe_pump_speed` drive the standalone change. All are per asset, read through `app.configuration().asset(asset)` on every message, so an operator edit (a new runtime manifest) applies to the next command or sample. A control change already sent keeps its value: nothing re-issues it.
- Expiry and retries are constants in the code; make them parameters when the request wants them tunable ([parameters.md](../parameters.md)).

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.ControlChange;
import ai.kelvin.sdk.message.ControlChangeAck;
import ai.kelvin.sdk.message.ControlChangeStatus;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Map<String, Object> PARAMETERS =
      Map.of("min_setpoint", 0.0, "max_setpoint", 100.0, "max_pressure", 50.0, "safe_pump_speed", 800.0);
  private Main main;

  private KelvinAppTest harness() {
    // fromAppYaml declares control_changes.inputs as input-cc and control_changes.outputs as output-cc
    RuntimeManifest manifest = ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-01", PARAMETERS, Map.of()).build();
    return new KelvinAppTest(builder -> (main = new Main(builder)).app(), manifest);
  }

  /** A setpoint as the platform delivers it: a plain data message whose trace id is the change's id. */
  private static NumberData setpoint(UUID changeId, double value) {
    Message.Envelope envelope = new Message.Envelope(UUID.randomUUID(), changeId.toString(), null, Instant.now());
    return NumberData.of(envelope, Krn.assetDatastream("pump-01", "valve_setpoint"), value);
  }

  @Test
  void setpointsAreAcknowledgedAgainstTheLimits() {
    UUID applied = UUID.randomUUID();
    try (KelvinAppTest harness = harness().connect()) {
      harness.publish(setpoint(applied, 55.0));
      harness.publish(setpoint(UUID.randomUUID(), 100.0)); // the limit itself is inside
      harness.publish(setpoint(UUID.randomUUID(), 150.0));
      harness.runUntilIdle();

      List<ControlChangeAck> acks = harness.outputs(Filter.type(ControlChangeAck.class));
      List<ControlChangeStatus.State> states = acks.stream().map(ControlChangeAck::state).toList();
      assertEquals(
          List.of(ControlChangeStatus.State.APPLIED, ControlChangeStatus.State.APPLIED, ControlChangeStatus.State.REJECTED),
          states);
      assertEquals(applied, acks.get(0).controlChangeId(), "the setpoint's trace id");
      assertEquals(Krn.assetDatastream("pump-01", "valve_setpoint"), acks.get(0).resource());
    }
  }

  @Test
  void onePressureExcursionSendsOneControlChange() {
    try (KelvinAppTest harness = harness().connect()) {
      for (double pressure : new double[] {60.0, 65.0, 50.0, 60.0}) { // at the limit is in band
        harness.publish(NumberData.of(Krn.assetDatastream("pump-01", "pressure"), pressure));
      }
      harness.runUntilIdle();

      List<ControlChange> changes = harness.outputs(Filter.type(ControlChange.class));
      assertEquals(2, changes.size());
      ControlChange change = changes.get(0);
      assertEquals(Krn.assetDatastream("pump-01", "pump_speed_setpoint"), change.resource());
      assertEquals(800.0, change.value());
      assertEquals(3, change.retries());
      assertEquals(Duration.ofSeconds(60), change.retryInterval());
      assertNotNull(change.expirationDate()); // absolute on the wire
    }
  }

  @Test
  void theControlStatusIsRecorded() {
    Krn speed = Krn.assetDatastream("pump-01", "pump_speed_setpoint");
    try (KelvinAppTest harness = harness().connect()) {
      ControlChangeStatus.Payload applied = ControlChangeStatus.Payload.of(ControlChangeStatus.State.APPLIED, UUID.randomUUID());
      harness.publish(new ControlChangeStatus(Message.Envelope.now(), speed, applied));
      harness.runUntilIdle();

      assertEquals(ControlChangeStatus.State.APPLIED, main.status.get(speed));
    }
  }
}
```

## Rules
- **Standalone wire shape.** `ControlChange.builder()` needs `resource`, `value` and one of `expiresIn(Duration)` / `expiresAt(Instant)`: `build()` throws `IllegalStateException` without them, setting the second throws it too, a zero or negative delay throws `IllegalArgumentException`. `expiresIn` resolves to the absolute expiration date at `build()` on the wall clock (`expiresAt(clock.now().plus(d))` counts from the app's clock); `retryInterval` goes out as `timeout` in whole seconds (a fraction throws `IllegalArgumentException`) and reads back as `retryInterval()`, a `Duration`; `queueing(Queueing.ENQUEUE | NEXT | IMMEDIATE)` when the request asks.
- **Ids.** `build()` mints the message id (random unless `.id(uuid)`), the id the statuses carry as `controlChangeId()`: read it from the built `ControlChange` (`change.id()`) and publish that object.
- **Who sees what.** The setpoint reaches `onControlChange` as a plain `NumberData`, `BooleanData` or `StringData`: the SDK routes it there by the datastream's way in the runtime manifest (`input-cc`, `input-cc+output`), so tests declare it (`fromAppYaml` does; else `ManifestBuilder.addControlChangeInput(name, type)`); undeclared, it goes to `onData`. `setpoint.traceId()` is the change's id: log it. `ControlChangeAck.of(setpoint, state)` answers on the setpoint's datastream with that id as the payload's `controlChangeId()`; `ControlChangeAck.builder()` also takes `message(...)`, `before(...)` / `after(...)` value points and `metadata(...)`, and carries the id only through `controlChangeId(...)` (the trace id as a `UUID`, never the setpoint's `id()`). Acknowledge with `APPLIED`, `REJECTED` or `FAILED`; never on a datastream the app receives no control changes on. A `ControlChange` record never reaches an app this way: `Filter.controlChanges()` matches what a sender publishes.
- **Status.** `onControlStatus` receives `ControlChangeStatus`: `state()`, a `ControlChangeStatus.State` (`READY`, `SENT`, `PROCESSED`, `APPLIED`, `FAILED`, `REJECTED`), `message()`, `controlChangeId()` (a `UUID`, `null` when absent), `reported()` (`before` / `after`). It observes and needs no acknowledgement; the excursion guard is the `open` set above, from the app's own inputs.
- **`from`** is `ValuePoint.of(value, timestamp)` (a source is optional), sent as `payload.from`, standalone and inside a recommendation alike.
