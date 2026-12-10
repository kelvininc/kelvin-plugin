# Timers, schedules and tasks (Java)

The page is [../timers-schedules-tasks.md](../timers-schedules-tasks.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
Timers, schedules and tasks register on the builder with a name and a body. A body that reads the time or sleeps uses the clock the app runs on, never the wall clock: here `Main` takes it next to the builder (`Clock.system()` from `main`, the harness's `VirtualClock` in tests); `app.clock()` hands the same clock to code that has the app.
```java
package kelvin.app;

import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.StringData;
import ai.kelvin.sdk.schedule.Clock;
import ai.kelvin.sdk.schedule.Schedule;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.HashMap;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  private final Clock clock;
  private final Map<String, Integer> beats = new HashMap<>(); // the timer's thread only

  Main(KelvinApp.Builder builder, Clock clock) {
    this.clock = clock;
    app =
        builder
            .timer("heartbeat", Duration.ofSeconds(60), this::heartbeat) // first fire one period after connect
            .schedule("daily-report", Schedule.daily().at("08:00"), this::dailyReport) // UTC unless .zone(...)
            .task("uptime", this::uptime)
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

  private void heartbeat() {
    for (String asset : app.configuration().assets().keySet()) { // bodies take no arguments: iterate the assets
      int beat = beats.merge(asset, 1, Integer::sum);
      app.publish(NumberData.of(Krn.assetDatastream(asset, "heartbeat"), beat));
    }
  }

  private void dailyReport() {
    LocalDate day = LocalDate.ofInstant(clock.now(), ZoneOffset.UTC); // the app's clock, never Instant.now()
    for (String asset : app.configuration().assets().keySet()) {
      app.publish(StringData.of(Krn.assetDatastream(asset, "daily_report"), "report " + day));
    }
  }

  private void uptime() throws InterruptedException {
    Instant started = clock.now();
    while (true) {
      clock.sleep(Duration.ofSeconds(60)); // virtual under the harness; let the InterruptedException out at close
      try {
        double seconds = Duration.between(started, clock.now()).toMillis() / 1000.0;
        for (String asset : app.configuration().assets().keySet()) {
          app.publish(NumberData.of(Krn.assetDatastream(asset, "uptime_seconds"), seconds));
        }
      } catch (RuntimeException e) { // per iteration: one failure skips a cycle instead of ending the task
        LOG.error("uptime cycle failed", e);
      }
    }
  }
}
```

## Configuration and parameters
A timer's period and a schedule are fixed when the builder builds the app. A cadence the operator tunes is a task loop that re-reads `app.configuration().configuration().getLong("poll_interval_seconds").orElse(60L)` each cycle and sleeps with `clock.sleep(Duration.ofSeconds(seconds))` ([configuration.md](../configuration.md)); a per-asset cadence reads the asset's parameter the same way ([parameters.md](../parameters.md)).

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;

import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.schedule.VirtualClock;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Instant START = Instant.parse("2026-01-05T07:59:00Z"); // a minute before the report

  private static KelvinAppTest harness() {
    RuntimeManifest manifest = ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-01").build();
    VirtualClock clock = new VirtualClock(START);
    return new KelvinAppTest(builder -> new Main(builder, clock).app(), manifest, clock);
  }

  @Test
  void theTimerFiresOncePerPeriod() {
    try (KelvinAppTest harness = harness().connect()) {
      harness.runUntilIdle(Duration.ofSeconds(61)); // a window above the 60 s period: one fire
      assertEquals(List.of(1.0), harness.payloads("heartbeat"));
      harness.runUntilIdle(Duration.ofSeconds(61)); // one more period
      assertEquals(List.of(1.0, 2.0), harness.payloads("heartbeat"));
    }
  }

  @Test
  void theScheduleFiresAtItsTime() {
    try (KelvinAppTest harness = harness().connect()) {
      harness.runUntilIdle(Duration.ofSeconds(30));
      assertEquals(List.of(), harness.payloads("daily_report"), "07:59:30, not yet");
      harness.runUntilIdle(Duration.ofMinutes(2));
      assertEquals(List.of("report 2026-01-05"), harness.payloads("daily_report"));
    }
  }

  @Test
  void theTaskLoopAdvancesOnTheVirtualClock() {
    try (KelvinAppTest harness = harness().connect()) {
      harness.runUntilIdle(Duration.ofSeconds(61));
      assertEquals(List.of(60.0), harness.payloads("uptime_seconds"));
      assertEquals(START.plusSeconds(60), harness.clock().now(), "the clock stops at the last fire");
    }
  }
}
```

## Rules
- `timer(name, period, body)`: the period is above zero (`IllegalArgumentException` from the builder, so constructing `Main` fails, in every test too); the first fire is one period after the start, never at it. Fire n is due at the start plus n periods and the timer never drifts: the wait after a body is what is left until the next due time; a due time the body ran past (a body longer than the period) is skipped with a WARN, and the body never runs twice at once.
- `schedule(name, Schedule, body)`: `Schedule.daily()` (or `weekdays()`, `weekends()`, `weekly(DayOfWeek.MONDAY, ...)`) `.at("08:00", "17:30")` (or `.at(LocalTime.of(8, 0))`), or `Schedule.cron("0 8 * * MON-FRI")`, read in UTC unless `.zone(ZoneId.of("Europe/London"))`; `.interval(n)` fires every n-th match, `.startTime(instant)` anchors the count (a past one is fast-forwarded without firing). Every method returns a new `Schedule`: use the result. A bad time or cron expression throws `IllegalArgumentException`, days without `at` `IllegalStateException`, an unknown zone `DateTimeException` from `ZoneId.of`: all while `Main` is constructed. Matches missed while a body runs are skipped with a warning, never fired late; the first fire is the next match after the start.
- `task(name, body)` runs its body once: a body that returns or throws ends the task for good (logged), so a loop catches per iteration. A timer or schedule body that throws is logged and the next fire runs. Names are unique and not blank across the three (`IllegalArgumentException`).
- Every body runs on its own platform daemon thread, `kelvin-task:<name>`, started right after `onConnect` on the first manifest and never restarted, concurrently with the callbacks: state it shares with a callback needs a concurrent collection, a `volatile` field or a lock. `close()` interrupts them all and waits 3 s for them together: let the `InterruptedException` out of `clock.sleep` (the body type, `Task`, declares `throws Exception`), or restore the flag and return; never swallow it.
- Time comes from the clock the app runs on: `clock.now()` and `clock.sleep(...)`. `Instant.now()` reads the wall clock, not the virtual one, and `Thread.sleep` waits real time: under the harness a body asleep that way keeps the app busy and `runUntilIdle` fails the test after 5 s (`the app is still busy`).
- Tests: a `VirtualClock` pinned with `new VirtualClock(Instant.parse(...))`, passed to the harness and to `Main`; `runUntilIdle(window)` advances to each pending sleep within the window and stops at the last fire. Nothing is registered after `build()`: no body can be added to a running app.
