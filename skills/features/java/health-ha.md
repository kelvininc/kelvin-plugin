# Health probes and HA leader election (Java)

The page is [../health-ha.md](../health-ha.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
`ai.kelvin.sdk.health.Health` serves the probes, `ai.kelvin.sdk.ha.LeaderElection` runs the election; both run beside the app, which touches neither: the app's callbacks mark readiness (`onConnect`, `onDisconnect`) and start and stop the election (`onConnect`, `onDisconnect`). `Main` takes them next to the builder, so a test passes a health that serves nothing and a disabled election.
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.ha.LeaderElection;
import ai.kelvin.sdk.health.Health;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.NumberData;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  private final KelvinApp app;
  private final Health health;
  private final LeaderElection leader;

  Main(KelvinApp.Builder builder, Health health, LeaderElection leader) {
    this.health = health;
    this.leader = leader;
    leader.onPromoted(() -> LOG.info("promoted: this replica publishes"));
    leader.onDemoted(() -> LOG.info("demoted: this replica only listens"));
    app =
        builder
            .onConnect(() -> {
              health.ready(); // the probe answers 503 "starting" until here
              leader.start(); // here, not before run(): onDisconnect runs only for an app that connected
            })
            .onDisconnect(() -> { // at close only: a lost connection is retried on its own
              health.notReady("stopping");
              leader.stop(); // here, not after run(): on SIGTERM the JVM halts once the close is done
            })
            .onData(Filter.inputs("temperature").as(NumberData.class), this::checkTemperature)
            .build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    Health health = Health.shared(); // binds KELVIN_HEALTH_PORT, injected by the platform; unset: a logged no-op
    LeaderElection leader = new LeaderElection(); // identity from the KELVIN_* variables; missing: disabled
    try (health;
        leader;
        KelvinApp app = new Main(KelvinApp.builder(), health, leader).app()) {
      health.start(); // once, before run(): the probes answer before the first manifest
      app.run();
    } // on another exit: the app, the election (a second stop does nothing), the server (its thread would keep the JVM alive)
  }

  private void checkTemperature(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    // An exception escaping the body fails liveness for good (sticky): the platform restarts the app.
    health.critical(
        "check temperature",
        () -> {
          if (leader.isEnabled() && !leader.isLeader()) {
            return; // a follower stays warm and publishes nothing; off the platform the one replica acts
          }
          double limit =
              app.configuration().asset(input.asset()).flatMap(a -> a.parameter("max_temperature")).map(ParameterValue::asDouble).orElse(80.0);
          app.publish(BooleanData.of(Krn.assetDatastream(input.asset(), "temperature_alert"), reading.payload() > limit));
        });
  }
}
```

## Configuration and parameters
Nothing at runtime: a watchdog window, when the app arms one, is the `health.start(window)` argument; `new LeaderElection()` takes its identity from the platform-injected `KELVIN_*` variables (`LeaderElection.builder().settings(...)` sets them by hand for a run against a port-forwarded Leader API, `.resource(krn)` contends something other than the app).

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import ai.kelvin.sdk.ha.LeaderElection;
import ai.kelvin.sdk.health.Health;
import ai.kelvin.sdk.health.Probe;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.schedule.VirtualClock;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Krn TEMPERATURE = Krn.assetDatastream("pump-001", "temperature");

  /** The app's parts as a local run has them: a health that serves nothing, a disabled election. */
  private static final class Parts {
    final VirtualClock clock = new VirtualClock();
    final Health health = new Health(0, clock); // never started: no port is bound
    final LeaderElection leader = LeaderElection.builder().environment(Map.of()).build(); // no KELVIN_* variables

    KelvinAppTest harness(Object limit) {
      var manifest = ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", Map.of("max_temperature", limit), Map.of());
      return new KelvinAppTest(builder -> new Main(builder, health, leader).app(), manifest.build(), clock);
    }
  }

  @Test
  void readyWhileConnectedAndLiveAfterWork() {
    Parts parts = new Parts();
    assertEquals(Probe.failed("starting"), parts.health.checkReady());
    try (KelvinAppTest harness = parts.harness(80.0).connect()) {
      assertEquals(Probe.OK, parts.health.checkReady(), "the first manifest arrived");
      harness.publish(NumberData.of(TEMPERATURE, 95.0));
      harness.runUntilIdle();
      assertEquals(Probe.OK, parts.health.checkLive());
      assertEquals(List.of(true), harness.payloads("temperature_alert"), "no election: the one replica publishes");
    }
    assertEquals(Probe.failed("stopping"), parts.health.checkReady());
    assertEquals(Probe.OK, parts.health.checkLive(), "a clean stop leaves liveness alone");
  }

  @Test
  void anExceptionInTheCriticalSectionFailsLiveness() {
    Parts parts = new Parts();
    try (KelvinAppTest harness = parts.harness("eighty").connect()) { // a string: asDouble() throws
      harness.publish(NumberData.of(TEMPERATURE, 95.0));
      harness.runUntilIdle();

      assertFalse(parts.health.checkLive().ok());
      assertEquals(503, parts.health.checkLive().status());
      assertEquals(List.of(), harness.outputs());
    }
  }
}
```

## Rules
- `Health.shared()` (or `new Health()`) reads `KELVIN_HEALTH_PORT` at `start()`: unset, the start is a logged no-op and the same code runs locally. `start()` is called once (a second call throws `IllegalStateException`, the no-op start included); the server's thread keeps the JVM alive until `stop()` or `close()`, so close it with the app. The probes are answered on a thread of the server's own, so a callback that computes or blocks does not delay them. `start(window)` arms the watchdog: both probes fail unless `heartbeat()` runs once per window. The SDK never beats on the app's behalf (a thread that only beats proves nothing about the code it is meant to watch): call `health.heartbeat()` once per cycle of the loop whose progress means the app is alive, a timer's body or a task's loop, and keep the window above the worst-case connect time and that loop's slowest cycle. An app that only reacts to messages, as this one, has no such loop (an idle bus is normal) and calls `start()` with no watchdog.
- The server answers `GET /health/live` and `GET /health/ready` with `200 ok` or `503 <reason>`: use `http_get` with those paths. `tcp_socket` keeps passing after `unhealthy()` or a lapsed watchdog (the port still accepts connections), and the distroless image has no shell, `curl` or `wget` for an `exec` probe. `/health/ready` fails before the first `ready()` (`starting`), after `notReady(...)`, `unhealthy(...)` and a lapsed watchdog; `/health/live` only after `unhealthy(...)` and a lapsed watchdog.
- The app never marks the health, nor starts or stops the server: call `ready()` in `onConnect` (until then `/health/ready` answers `503 starting`) and `notReady("stopping")` in `onDisconnect`, at close. A lost connection never reaches readiness: the SDK reconnects on its own and `onDisconnect` runs at close only. When readiness should follow the data, call `notReady(...)` from a timer when no input arrived for a few input periods, and `ready()` again on the next message.
- `unhealthy(reason)` is sticky (`ready()` does not undo it); `notReady(reason)` is for anything recoverable. A callback's exception is logged and the next message runs, so `health.critical(label, body)` is what turns a permanently failing handler into a restart: an exception escaping the body flips liveness and is rethrown (an `InterruptedException` and an `Error` pass untouched).
- `new LeaderElection()` reads the five platform `KELVIN_*` variables; any missing or invalid gives one warning and a disabled election (`isEnabled()` false, `isLeader()` false, `start()` a no-op), nothing throws. The app never runs it: `leader.start()` in `onConnect` and `leader.stop()` in `onDisconnect`, which demotes at once (`onDemoted` runs); the Leader API has no release, so the lease runs out on its own and another replica takes over at its first check-in after that. Not around `run()` in `main`: on `SIGTERM` the JVM halts once the shutdown hook has closed the app, before any code after `run()`, so `onDemoted` would never run; and a `SIGTERM` before the first manifest runs no `onDisconnect`, so an election started before `run()` could be left leading. `leader.isLeader()` holds only while the last check-in confirmed the lease (fail-closed: an unreachable Leader API demotes within one lease); it is advisory, not a lock: read it at each decision, never cache it; nothing gates `publish` or skips a callback on a follower. One `onPromoted` and one `onDemoted` (a second registration throws `IllegalStateException`) run on the election's thread; `awaitLeadership(timeout)` blocks until promoted (never in a callback); `currentLeader()` is the identity the API last named leader, this replica or another (empty before the first answer).
- Tests: `new Health(0, harness clock)` and `LeaderElection.builder().environment(Map.of()).build()`, as above; `checkLive()` and `checkReady()` return the `Probe` the endpoint would serve, with no HTTP. A promoted replica needs a Leader API: `LeaderElection.builder().settings(cluster, workload, app, address, port)` against a fake HTTP server.
