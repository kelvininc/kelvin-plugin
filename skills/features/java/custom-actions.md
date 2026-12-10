# Custom actions (Java)

The page is [../custom-actions.md](../custom-actions.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
The app tracks each work order's expiration on its own clock, so `Main` takes the clock next to the builder ([timers-schedules-tasks.md](../timers-schedules-tasks.md)).
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.CustomAction;
import ai.kelvin.sdk.message.CustomActionReport;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import ai.kelvin.sdk.schedule.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.HashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  static final Duration EXPIRATION = Duration.ofDays(1); // how long the executor has to finish a work order
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  /** A work order raised and not reported yet. */
  record Pending(String asset, Instant expiresAt) {}

  private final KelvinApp app;
  private final Clock clock;
  private final Set<String> covered = new HashSet<>(); // assets whose excursion has a work order, open or done
  final Map<UUID, Pending> pending = new ConcurrentHashMap<>(); // action id -> no report yet

  Main(KelvinApp.Builder builder, Clock clock) {
    this.clock = clock;
    app =
        builder
            .onData(Filter.inputs("vibration").as(NumberData.class), this::checkVibration)
            .onCustomActionReport(this::onWorkOrderReport) // one per created action, terminal state, at most once
            .onCustomAction(this::executeAction) // the platform asks this app to run an action (custom_actions.inputs)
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

  private void checkVibration(NumberData reading) {
    dropExpired();
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double value = reading.payload();
    double limit =
        app.configuration().asset(asset).flatMap(a -> a.parameter("max_vibration")).map(ParameterValue::asDouble).orElse(5.0);
    if (value <= limit) {
      covered.remove(asset); // back in band: the next excursion gets its own work order
      return;
    }
    if (!covered.add(asset)) {
      return;
    }
    Instant expiresAt = clock.now().plus(EXPIRATION); // the app's clock; expiresIn would resolve on the wall clock
    CustomAction order =
        CustomAction.builder()
            .resource(Krn.asset(asset))
            .type("work_order") // as declared under custom_actions.outputs
            .title(String.format(Locale.ROOT, "Inspect %s: vibration %.1f mm/s", asset, value))
            .expiresAt(expiresAt)
            .arguments(Map.of("priority", "high", "equipment_id", asset)) // must satisfy ui_schemas/work_order.json
            .build(); // build() mints the id the report comes back with
    pending.put(order.id(), new Pending(asset, expiresAt)); // record before publishing
    LOG.warn("vibration above limit, work order raised: asset={} value={} limit={}", asset, value, limit);
    app.publish(order); // true means it left the app, not that a ticket exists
    publishStatus(asset, "open"); // the outcome comes from the report
  }

  private void dropExpired() { // reports come at most once: forget work orders past their expiration
    Instant now = clock.now();
    pending.entrySet().removeIf(entry -> {
      Pending order = entry.getValue();
      if (order.expiresAt().isAfter(now)) {
        return false;
      }
      covered.remove(order.asset()); // outcome unknown: the next sample above the limit raises again
      LOG.warn("work order expired without a report: asset={} action_id={}", order.asset(), entry.getKey());
      publishStatus(order.asset(), "expired");
      return true;
    });
  }

  private void onWorkOrderReport(CustomActionReport report) {
    Pending order = pending.remove(report.actionId());
    if (order == null) {
      return; // created before a restart, already expired here, or delivered twice
    }
    LOG.info("work order ended: asset={} state={} response={}", order.asset(), report.state(), report.response());
    if (report.state() == CustomActionReport.State.FAILED) {
      covered.remove(order.asset()); // nothing was done: the next sample above the limit raises again
    }
    publishStatus(order.asset(), report.state().value());
  }

  private void executeAction(CustomAction action) { // one branch per custom_actions.inputs type
    if (!action.actionType().equals("restart_pump")) { // the SDK delivers every type it receives, declared or not
      LOG.warn("unknown custom action type: {} on {}", action.actionType(), action.resource());
      app.publish(action.result(false, "unknown action type " + action.actionType()));
      return;
    }
    try {
      Map<String, Object> response = restartPump(action);
      app.publish(action.result(true, action.actionType() + " done", response));
    } catch (RuntimeException e) { // acknowledge a failure explicitly: the creator reads it in its report
      LOG.error("custom action failed: {} on {}", action.actionType(), action.resource(), e);
      app.publish(action.result(false, action.actionType() + " failed: " + e.getMessage()));
    }
  }

  private Map<String, Object> restartPump(CustomAction action) {
    // Do the work (PLC write, vendor API); throw when it fails. The return value is the creator's response.
    LOG.info("pump restarted: resource={} reason={}", action.resource(), action.arguments().get("reason"));
    return Map.of("restarted", true);
  }

  private void publishStatus(String asset, String status) {
    app.publish(StringData.of(Krn.assetDatastream(asset, "work_order_status"), status));
  }
}
```
`CustomActionReport` (what `onCustomActionReport` receives): `actionId()` (the correlation key of a standalone action), `actionType()`, `title()`, `state()` (`COMPLETED`, `FAILED`, `CANCELLED` on a report; the enum also has `PENDING`, `READY`, `IN_PROGRESS`, and `UNKNOWN` for a state this SDK does not know), `expirationDate()`, `created()` / `createdBy()` / `updated()` / `updatedBy()` (audit times and KRN strings), `description()`, `arguments()` (the action's payload: a key put there correlates too), `response()` (`null` when the executor reported none), `failureReason()` (`NONE`, `OTHER`, `REPORTED_FAILED`, `EXPIRED`, `LOST`, `EXECUTOR_GONE`), `message()`, `statusLogs()`, and `payload().traceId()` (the trace id set on the action).

## Configuration and parameters
- `max_vibration` is per asset, read through `app.configuration().asset(asset)` at every sample; an operator edit (a new runtime manifest) applies to the next sample and changes nothing about a work order already raised.
- `EXPIRATION` and the work order's `priority` are constants; make them parameters when the request wants them tunable ([parameters.md](../parameters.md)). A minimum time between two work orders for one asset is the `action_cooldown_seconds` guard of [publish-guard.md](../publish-guard.md).

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.CustomAction;
import ai.kelvin.sdk.message.CustomActionReport;
import ai.kelvin.sdk.message.CustomActionResult;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.schedule.VirtualClock;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Krn PUMP = Krn.asset("pump-01");
  private Main main;

  private KelvinAppTest harness() {
    // The SDK routes actions and reports by message type: the manifest's custom_actions are for the platform.
    RuntimeManifest manifest =
        ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-01", Map.of("max_vibration", 5.0), Map.of()).build();
    VirtualClock clock = new VirtualClock(Instant.parse("2026-01-05T08:00:00Z"));
    return new KelvinAppTest(builder -> (main = new Main(builder, clock)).app(), manifest, clock);
  }

  private static List<CustomAction> vibration(KelvinAppTest harness, double value) {
    harness.publish(NumberData.of(Krn.assetDatastream("pump-01", "vibration"), value));
    harness.runUntilIdle();
    return harness.outputs(Filter.type(CustomAction.class));
  }

  private static CustomActionReport.Builder report(KelvinAppTest harness, UUID actionId, CustomActionReport.State state) {
    Instant now = harness.clock().now(); // the ten required fields; then what the executor reported
    return CustomActionReport.builder().resource(PUMP).actionId(actionId).type("work_order").title("Inspect").state(state)
        .expirationDate(now.plus(Main.EXPIRATION)).created(now).createdBy("krn:user:tester").updated(now).updatedBy("krn:user:tester");
  }

  @Test
  void oneWorkOrderPerExcursionWithItsId() {
    try (KelvinAppTest harness = harness().connect()) {
      assertEquals(List.of(), vibration(harness, 5.0), "at the limit is in band");
      List<CustomAction> orders = vibration(harness, 7.0);
      Instant raisedAt = harness.clock().now();
      assertEquals(1, vibration(harness, 8.0).size(), "same excursion: nothing new");
      CustomAction order = orders.get(0);
      assertEquals("work_order", order.actionType());
      assertEquals(PUMP, order.resource());
      assertEquals(Map.of("priority", "high", "equipment_id", "pump-01"), order.arguments());
      assertEquals(raisedAt.plus(Main.EXPIRATION), order.expirationDate(), "the app's clock, not the wall clock");
      assertEquals(Set.of(order.id()), main.pending.keySet(), "the id on the wire is the one the app keeps");
      assertEquals(List.of("open"), harness.payloads("work_order_status"));
    }
  }

  @Test
  void aCompletedReportClosesItUntilTheNextExcursion() {
    try (KelvinAppTest harness = harness().connect()) {
      UUID orderId = vibration(harness, 7.0).get(0).id();
      CustomActionReport completed = report(harness, orderId, CustomActionReport.State.COMPLETED).response(Map.of("ticket", "WO-17")).build();
      harness.publish(completed);
      harness.publish(completed); // the SDK does not deduplicate: the handler does
      harness.publish(report(harness, UUID.randomUUID(), CustomActionReport.State.COMPLETED).build()); // not this app's
      harness.runUntilIdle();
      assertEquals(Map.of(), main.pending);
      assertEquals(1, vibration(harness, 8.0).size(), "same excursion, its work order is done");
      vibration(harness, 3.0); // back in band
      assertEquals(2, vibration(harness, 7.0).size(), "a new excursion gets a new work order");
      assertEquals(List.of("open", "completed", "open"), harness.payloads("work_order_status"));
    }
  }

  @Test
  void aFailedReportRaisesAgainOnTheNextSample() {
    try (KelvinAppTest harness = harness().connect()) {
      UUID orderId = vibration(harness, 7.0).get(0).id();
      harness.publish(report(harness, orderId, CustomActionReport.State.FAILED).message("no technician").build());
      harness.runUntilIdle();
      assertEquals(2, vibration(harness, 8.0).size(), "still above, nothing was done: raise again");
      assertEquals(List.of("open", "failed", "open"), harness.payloads("work_order_status"));
    }
  }

  @Test
  void aWorkOrderWithoutReportExpiresAndIsRaisedAgain() {
    try (KelvinAppTest harness = harness().connect()) {
      vibration(harness, 7.0);
      harness.advanceTime(Main.EXPIRATION.dividedBy(2));
      assertEquals(1, vibration(harness, 8.0).size(), "still open");
      harness.advanceTime(Main.EXPIRATION);
      List<CustomAction> orders = vibration(harness, 8.0); // expired without a report: dropped, raised again
      assertEquals(2, orders.size());
      assertEquals(Set.of(orders.get(1).id()), main.pending.keySet());
      assertEquals(List.of("open", "expired", "open"), harness.payloads("work_order_status"));
    }
  }

  @Test
  void anActionSentToTheAppIsAnswered() {
    CustomAction restart = CustomAction.builder().resource(PUMP).type("restart_pump").title("Restart").expiresIn(Duration.ofMinutes(5)).arguments(Map.of("reason", "stall")).build();
    CustomAction unknown = CustomAction.builder().resource(PUMP).type("open_valve").title("Open").expiresIn(Duration.ofMinutes(5)).build();
    try (KelvinAppTest harness = harness().connect()) {
      harness.publish(restart); // what the platform sends
      harness.publish(unknown);
      harness.runUntilIdle();

      List<CustomActionResult> results = harness.outputs(Filter.type(CustomActionResult.class));
      assertEquals(List.of(true, false), results.stream().map(CustomActionResult::success).toList());
      assertEquals(restart.id(), results.get(0).actionId(), "the result carries the action's id");
      assertEquals("restart_pump done", results.get(0).message());
      assertEquals(Map.of("restarted", true), results.get(0).response());
      assertEquals("unknown action type open_valve", results.get(1).message());
    }
  }
}
```

## Rules
- **Reports.** `onCustomActionReport` receives each `CustomActionReport`: remove the pending entry by `actionId()` and ignore an id that is not pending; `dropExpired` forgets entries at the action's own expiration. `response()` may be `null` even when `COMPLETED`.
- **Correlation.** Standalone: `build()` mints the id (or `.id(uuid)` chooses it), and `order.id()` comes back as the report's `actionId()`. Nested in a recommendation (`Recommendation.builder().customAction(CustomAction.builder()...)`) the id stays unset unless given: correlate on `.traceId(...)` or a key in `arguments`.
- **Outcome.** `app.publish(order)` returning `true` is the send, not the outcome; the outcome is the report.
- **Excursion guard.** A report closes the pending entry, it does not re-arm the trigger: guard on the excursion (`covered`, cleared back in band), or every report is followed by another work order on the next sample. `expiresIn(d)` resolves on the wall clock at `build()`: for an expiry the app tracks itself, compute `clock.now().plus(d)` once, pass it as `expiresAt` and keep it.
- **Inputs.** `onCustomAction` receives every `CustomAction` the platform sends, declared type or not (`actionType()`, `title()`, `arguments()`, `resource()`, `id()`, `traceId()`): answer an unknown type and a failure with `action.result(false, message)`. `action.result(success, message, response)` carries the action's id and trace id, and `response` reaches the creator in its report; `CustomActionResult.builder()` (`actionId`, `success`) builds one without the action in hand.
- **Builders.** `CustomAction.builder()` needs `resource`, `type`, `title` and one expiration (`IllegalStateException` at `build()`); `description(String)`, what the action does, is optional; `arguments(Map)` takes JSON values (`IllegalArgumentException` otherwise). `CustomActionReport.builder()`, for tests, needs the ten fields `report(...)` sets above.
- **Knobs.** An app that only creates work orders drops `custom_actions.inputs`, `restart_pump`, `executeAction`, `ui_schemas/restart_pump.json` and the last test; one that only executes: [Execute only](../custom-actions.md#rules). For operator approval first, nest the action in a recommendation ([recommendations.md](../recommendations.md)). For "above the limit for N minutes, then a work order", start from [sustained-condition.md](../sustained-condition.md) and raise it where `checkHold` raises the flag.
