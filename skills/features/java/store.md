# Key-value store (Java)

The page is [../store.md](../store.md) (declaration, what the operator sets, platform rules); this is its Java side.

## Code
`ai.kelvin.sdk.store.KelvinStore` is the client; `Main` takes it next to the builder, so a test passes one on the harness's in-memory `FakeStore`. A filtered handler publishes the increase since the reading kept in the store, then stores the new reading.
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.Message;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.store.KelvinStore;
import ai.kelvin.sdk.store.StoreUnavailableException;
import java.time.Duration;
import java.util.Optional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public final class Main {
  private static final Logger LOG = LoggerFactory.getLogger(Main.class);

  // One key space for the whole cluster: start keys with what the data belongs to (KELVIN_APP_NAME: the app, across
  // its workloads; KELVIN_WORKLOAD_NAME: one workload; plus the asset for an asset's). Here: per asset, any workload.
  static final String PREFIX =
      Optional.ofNullable(System.getenv("KELVIN_APP_NAME")).filter(n -> !n.isBlank()).orElse("meter-increments") + ".";

  private final KelvinApp app;
  private final KelvinStore store;

  Main(KelvinApp.Builder builder, KelvinStore store) {
    this.store = store;
    app = builder.onData(Filter.inputs("meter_total").as(NumberData.class), this::publishIncrement).build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) {
    // No I/O here; off the platform the store is disabled and every call throws. Closed after the app (reverse order).
    // A short timeout: the dispatcher waits for each call, and every message queued behind it.
    try (KelvinStore store = new KelvinStore(Duration.ofSeconds(2));
        KelvinApp app = new Main(KelvinApp.builder(), store).app()) {
      app.run();
    }
  }

  /**
   * The increase since the previous reading. That reading lives in the store, so after a restart or a redeploy the
   * first reading gives the increase over the downtime instead of starting over.
   */
  private void publishIncrement(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    String key = PREFIX + asset + ".last_total"; // an asset name with two dots in a row makes it invalid: IllegalArgumentException
    double total = reading.payload();
    Optional<Double> previous;
    try {
      // empty: never stored, a stored null, or not a number (the baseline below replaces it)
      previous = store.get(key).filter(Number.class::isInstance).map(Number.class::cast).map(Number::doubleValue);
    } catch (StoreUnavailableException e) { // the API is down after the client's retries, or there is no store
      LOG.warn("store unavailable; reading skipped, the next one covers it: asset={} error={}", asset, e.getMessage());
      return;
    }
    if (previous.isPresent() && total >= previous.get()) {
      double increment = total - previous.get();
      Krn output = Krn.assetDatastream(asset, "meter_increment");
      if (!app.publish(NumberData.of(Message.Envelope.at(reading.timestamp()), output, increment))) {
        LOG.warn("increment not published; the next reading covers it: asset={} increment={}", asset, increment);
        return; // disconnected: the stored reading stays, so nothing is lost
      }
      LOG.info("increment published: asset={} total={} increment={}", asset, total, increment);
    } else { // first reading, or one below the stored reading: a meter reset (a late, out-of-order reading looks the same)
      LOG.info("baseline stored: asset={} total={}", asset, total);
    }
    try {
      store.put(key, total); // after the publish: the stored reading never runs ahead of the outputs
    } catch (StoreUnavailableException e) { // if it did not land, each reading counts this increase again until a put does
      LOG.warn("store unavailable; reading may not be stored: asset={} error={}", asset, e.getMessage());
    }
  }
}
```

## Configuration and parameters
Nothing: `new KelvinStore()` takes no arguments (the platform gives the deployment the address), and `new KelvinStore(Duration timeout)` (per request, default 10 s) is its only knob.

## Test
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.store.KelvinStore;
import ai.kelvin.sdk.testing.FakeStore;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.Test;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final String KEY = Main.PREFIX + "meter-01.last_total";

  private final FakeStore fake = new FakeStore(); // the Store API in memory; the real client runs on it

  private final List<Throwable> failures = new CopyOnWriteArrayList<>(); // what a callback threw: logged, then dropped

  private KelvinAppTest harness(KelvinStore store) {
    var manifest = ManifestBuilder.fromAppYaml(APP_YAML).addAsset("meter-01").addAsset("meter-02").build();
    return new KelvinAppTest(
        builder -> new Main(builder.onError((callback, e) -> failures.add(e)), store).app(), manifest);
  }

  private static void read(KelvinAppTest harness, String asset, double total) {
    harness.publish(NumberData.of(Krn.assetDatastream(asset, "meter_total"), total));
    harness.runUntilIdle();
  }

  private static List<String> increments(KelvinAppTest harness) {
    return harness.outputs(Filter.inputs("meter_increment").as(NumberData.class)).stream()
        .map(o -> ((Krn.AssetDatastream) o.resource()).asset() + "=" + o.payload())
        .toList();
  }

  @Test
  void theFirstReadingIsStoredAsTheBaseline() {
    try (KelvinStore store = fake.store(); KelvinAppTest harness = harness(store).connect()) {
      read(harness, "meter-01", 100.0);
      assertEquals(List.of(), increments(harness));
    }
    assertEquals(100.0, fake.entries().get(KEY).value());
    assertEquals(List.of("GET /v1/keys/" + KEY, "PUT /v1/keys/" + KEY), fake.requests());
  }

  @Test
  void aRestartResumesFromTheStoredReading() {
    try (KelvinStore store = fake.store(); KelvinAppTest harness = harness(store).connect()) {
      read(harness, "meter-01", 100.0);
    }
    // A restart or a redeploy: a new app and a new client, nothing left in memory; one fake is the platform's store.
    try (KelvinStore store = fake.store(); KelvinAppTest restarted = harness(store).connect()) {
      read(restarted, "meter-01", 112.5);
      assertEquals(List.of("meter-01=12.5"), increments(restarted));
    }
    assertEquals(112.5, fake.entries().get(KEY).value());
  }

  @Test
  void aMeterResetStartsANewBaseline() {
    try (KelvinStore store = fake.store(); KelvinAppTest harness = harness(store).connect()) {
      for (double total : new double[] {100.0, 5.0, 7.0}) {
        read(harness, "meter-01", total);
      }
      assertEquals(List.of("meter-01=2.0"), increments(harness));
    }
  }

  @Test
  void aStoredValueThatIsNotANumberGivesWayToABaseline() {
    fake.put(KEY, "unknown"); // written by another workload, or by an older version of the app
    try (KelvinStore store = fake.store(); KelvinAppTest harness = harness(store).connect()) {
      read(harness, "meter-01", 100.0);
      read(harness, "meter-01", 110.0);
      assertEquals(List.of("meter-01=10.0"), increments(harness));
    }
    assertEquals(List.of(), failures);
  }

  @Test
  void eachAssetKeepsItsOwnReading() {
    try (KelvinStore store = fake.store(); KelvinAppTest harness = harness(store).connect()) {
      read(harness, "meter-01", 100.0);
      read(harness, "meter-02", 50.0);
      read(harness, "meter-01", 110.0);
      read(harness, "meter-02", 55.0);
      assertEquals(List.of("meter-01=10.0", "meter-02=5.0"), increments(harness));
    }
    assertEquals(List.of(KEY, Main.PREFIX + "meter-02.last_total"), List.copyOf(fake.entries().keySet()));
  }

  @Test
  void aReadingWhileTheStoreIsDownIsSkipped() {
    try (KelvinStore store = fake.store(); KelvinAppTest harness = harness(store).connect()) {
      read(harness, "meter-01", 100.0);
      for (int attempt = 0; attempt < 3; attempt++) { // the client retries a 503: three attempts in all
        fake.failNext(503, "err_store_unavailable");
      }
      read(harness, "meter-01", 112.5); // nothing published, nothing stored
      read(harness, "meter-01", 120.0); // counts from the stored 100.0
      assertEquals(List.of("meter-01=20.0"), increments(harness));
    }
    assertEquals(List.of(), failures); // the handler caught it: nothing thrown
  }

  @Test
  void withoutTheStoreTheAppStillRuns() {
    try (KelvinStore store = new KelvinStore(); KelvinAppTest harness = harness(store).connect()) {
      assertFalse(store.isEnabled()); // as off the platform: disabled, every call throws StoreUnavailableException
      read(harness, "meter-01", 100.0);
      read(harness, "meter-01", 112.5);
      assertEquals(List.of(), increments(harness));
    }
    assertEquals(List.of(), failures);
  }
}
```

## Rules
- **Not tied to `KelvinApp`.** `new KelvinStore()` needs no app object: any program on the SDK uses it the same way. It is `AutoCloseable`: close it after the app (try-with-resources in that order); a call after `close()` throws `IllegalStateException`.
- **Disabled off the platform.** Without the address the platform injects, construction logs `Shared store disabled: ...` once, `isEnabled()` is `false` and every call throws `StoreUnavailableException` after checking its arguments. A missing address never throws at construction: catch the exception per call.
- **Blocking calls.** Each call blocks its thread until the API answers: up to three attempts of the timeout. A handler that calls the store holds the dispatcher and every message queued behind it, hence the short timeout in `main`; a loop that calls it often belongs in a task (`builder.task`, [../timers-schedules-tasks.md](../timers-schedules-tasks.md)). Safe from any thread. An interrupted call throws `StoreUnavailableException` with the flag set again.
- **The calls.** `put(key, value)`, `create(key, value)` (`KeyExistsException`) and `update(key, value, revision)` (`RevisionMismatchException`; `KeyNotFoundException` when missing or expired) return the new revision; each takes a `Duration ttl` last (whole seconds, `Duration.ZERO` for none). `get(key)` returns `Optional<Object>` (a `Map`, `List`, `String`, `Long`, `Double`, `BigDecimal` beyond them, `Boolean` tree) and `get(key, Double.class)` or `get(key, <record>.class)` (snake case on the wire) returns the value as that type, each empty for a missing or expired key and for a stored `null`; the typed `get` throws a plain `KelvinException` (not a `StoreException`) on a value of another kind. A whole number stored without a fraction (`14`: an integer, or a whole `double` from a writer that drops the `.0`) comes back from `get(key)` as `Long`: to read any number as a `double` and anything else as absent, filter for a `Number` as `Main` does. `getEntry(key)` tells them apart (`StoreEntry` with `value()`, `revision()` for `update`, `updated()`). `delete(key)` on a missing key is no error; `keys(prefix)` lists sorted names.
- **Store after the effect.** Put the new state after the publish it records went out: `app.publish` returns `false` while disconnected and a put that times out may have landed, so putting first loses an increase; putting after only counts one again, on every reading until a put lands.
- **Errors**, all `StoreException` (a `KelvinException`) subclasses carrying the API's `status()`, `errorName()`, `title()`, `description()`, `solution()`: `KeyExistsException` and `RevisionMismatchException` (both `StoreConflictException`), `KeyNotFoundException`, `InvalidRequestException`, `ValueTooLargeException`, `TooManyKeysException`, `StoreFullException`, `StoreUnavailableException` (no address, a watch that ended, or a connection refused or not opened in time, or a 503, after three attempts in all; a timeout once connected throws at once). Catch the class the flow expects; never catch `StoreException` and go on as if the write landed. A bad key, prefix, ttl or revision, NaN, an infinity or a value with no JSON form throws `IllegalArgumentException` before any request.
- **Watch.** `store.watch(prefix, includeCurrent)` (`watchAll(includeCurrent)` for every key) opens at once and returns a `StoreWatch`, read with `for (StoreEvent event : watch)` in a task: `event.op()` is `PUT`, `DELETE` or `EXPIRED`, with one `READY` (empty `key()`) after the current values when `includeCurrent` is `true`; `event.value(Double.class)` reads the value. The loop never ends by itself: it throws `StoreUnavailableException` when the stream ends or is silent for 60 s, so catch it inside the task's loop, sleep on `app.clock()`, watch again with `includeCurrent` `true` and skip an event whose `revision()` is not newer than the last one applied to its key (per key: the replay does not come in revision order). A key deleted or expired meanwhile sends nothing: note every key the replay sends, skipped or not, and at `READY` drop from a copy of the keys the ones not among them. Close the watch (try-with-resources) to give its slot back; an interrupt or the store's `close()` ends the loop quietly, so the app's close stops the task. `poll(Duration)` waits with a timeout instead.
- **Tests.** `FakeStore` (`kelvin-sdk-testing`) is the API in memory: `fake.store()` is an enabled client on it, with no retry delay, and several are several workloads, or one workload before and after a restart. `fake.put`, `fake.delete` and `fake.expire(key)` act as another workload (an open watch sees them), `fake.entries()` and `fake.requests()` show what the app did, `failNext(status, errorName)`, `failNextUnreachable()` and `timeOutNext(applied)` script the next requests, `endWatches()` drops every open watch. A task waiting on a fake watch counts as idle, so `runUntilIdle()` returns once it waits for the next change.
