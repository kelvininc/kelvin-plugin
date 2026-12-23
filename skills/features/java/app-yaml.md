# app.yaml: SmartApp manifest skeleton (Java)

The page is [../app-yaml.md](../app-yaml.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
In-memory state is lost on every restart and redeploy ([../app-yaml.md](../app-yaml.md#rules)): the code below keeps it in a file under the `persistent` volume's `target`, with the JDK only (`java.util.Properties`, an atomic rename). Metrics are served on the `metrics.port` in the Prometheus text format by the JDK's `com.sun.net.httpserver` (the image's runtime has the `jdk.httpserver` module), so no library is added.
```java
package kelvin.app;

import ai.kelvin.sdk.Filter;
import ai.kelvin.sdk.KelvinApp;
import ai.kelvin.sdk.ParameterValue;
import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.BooleanData;
import ai.kelvin.sdk.message.NumberData;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.OutputStream;
import java.io.Reader;
import java.io.UncheckedIOException;
import java.io.Writer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;
import java.util.Properties;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.LongSupplier;

public final class Main {
  static final Path STATE_FILE = Path.of("/data/state/last_state.properties"); // under the persistent volume's target
  static final int METRICS_PORT = 9090; // = defaults.system.metrics.port

  private final KelvinApp app;
  private final Path stateFile;
  private final Map<String, Boolean> lastState = new HashMap<>(); // lost on restart unless saved to the file
  final AtomicLong alertsPublished = new AtomicLong(); // served as alerts_published_total

  Main(KelvinApp.Builder builder, Path stateFile) {
    this.stateFile = stateFile;
    app =
        builder
            .onConnect(this::load)
            .onData(Filter.inputs("temperature").as(NumberData.class), this::checkTemperature)
            .build();
  }

  KelvinApp app() {
    return app;
  }

  public static void main(String[] args) throws IOException {
    Main main = new Main(KelvinApp.builder(), STATE_FILE);
    HttpServer metrics = serveMetrics(METRICS_PORT, main.alertsPublished::get); // not started under tests
    try (KelvinApp app = main.app()) {
      app.run();
    } finally {
      metrics.stop(0); // its threads would keep the JVM alive
    }
  }

  /** GET /metrics in the Prometheus text format. */
  static HttpServer serveMetrics(int port, LongSupplier alerts) throws IOException {
    HttpServer server = HttpServer.create(new InetSocketAddress(port), 0);
    server.createContext(
        "/metrics",
        exchange -> {
          String text = "# TYPE alerts_published_total counter\nalerts_published_total " + alerts.getAsLong() + "\n";
          byte[] body = text.getBytes(StandardCharsets.UTF_8);
          exchange.getResponseHeaders().set("Content-Type", "text/plain; version=0.0.4");
          exchange.sendResponseHeaders(200, body.length);
          try (OutputStream out = exchange.getResponseBody()) {
            out.write(body);
          }
        });
    server.start();
    return server;
  }

  private void load() { // the first manifest is in; the file holds what the last run decided (none on a first start)
    lastState.clear();
    if (Files.exists(stateFile)) {
      Properties saved = new Properties();
      try (Reader in = Files.newBufferedReader(stateFile)) {
        saved.load(in);
      } catch (IOException e) {
        throw new UncheckedIOException(e); // logged as the callback's failure; the app starts empty
      }
      saved.stringPropertyNames().forEach(asset -> lastState.put(asset, Boolean.parseBoolean(saved.getProperty(asset))));
    }
  }

  private void checkTemperature(NumberData reading) {
    if (!(reading.resource() instanceof Krn.AssetDatastream input)) {
      return;
    }
    String asset = input.asset();
    double limit = app.configuration().asset(asset).flatMap(a -> a.parameter("max_temperature")).map(ParameterValue::asDouble).orElse(80.0);
    boolean inAlert = reading.payload() > limit;
    if (Objects.equals(lastState.get(asset), inAlert)) {
      return;
    }
    lastState.put(asset, inAlert);
    save();
    alertsPublished.incrementAndGet();
    app.publish(BooleanData.of(Krn.assetDatastream(asset, "temperature_alert"), inAlert));
  }

  private void save() {
    Properties saved = new Properties();
    lastState.forEach((asset, alert) -> saved.setProperty(asset, alert.toString()));
    try {
      Files.createDirectories(stateFile.getParent());
      Path tmp = stateFile.resolveSibling(stateFile.getFileName() + ".tmp");
      try (Writer out = Files.newBufferedWriter(tmp)) {
        saved.store(out, null);
      }
      Files.move(tmp, stateFile, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE); // never half a file
    } catch (IOException e) {
      throw new UncheckedIOException(e);
    }
  }
}
```

### Project files
`kelvin app create <name> --lang java` writes them (the plugin's lay-down copies the same ones); the Python files (`pyproject.toml`, `uv.lock`, `main.py`) do not exist in a Java app.
- `pom.xml`: standalone (no parent: the Dockerfile builds the folder alone). `groupId` `kelvin.apps`, `artifactId` the app name, `<version>` in step with `app.yaml`'s `version` (`kelvin app upload` tags the image with `app.yaml`'s; validate warns when they differ). `<kelvin-sdk.version>` pins `ai.kelvin:kelvin-sdk` (compile scope) and `ai.kelvin:kelvin-sdk-testing` (test scope, the same version; validate warns outside test scope); `slf4j-simple` is the logging binding (runtime scope), JUnit test scope. A library the code imports goes under `<dependencies>` in compile scope: `maven-dependency-plugin` copies every runtime dependency to `target/app/lib/`, the jar plugin writes `target/app/app.jar` (`finalName` `app`, main class `kelvin.app.Main`), and the image ships the two. JSON: the SDK brings Jackson 3 (`tools.jackson.*`; its annotations stay `com.fasterxml.jackson.annotation.*`); an app that parses JSON uses it without declaring it, so its version moves with the SDK's (one declared in the app would override the SDK's). A data file the app reads (a lookup table, a model) goes in `src/main/resources/` and is read with `Main.class.getResourceAsStream("/<file>")`: it ships inside `app.jar`, no Dockerfile change. Test libraries stay in test scope, out of the image. Validate errors when the pom does not depend on `ai.kelvin:kelvin-sdk`.
- `mvnw`, `mvnw.cmd`, `.mvn/wrapper/maven-wrapper.properties`: the Maven wrapper, which downloads Maven on first use (checksum verified); `./mvnw -B test` runs the tests, `./mvnw -B -q package -DskipTests` builds `target/app/`. It needs a JDK 21 or newer with `javac` (`release version 21 not supported` means `JAVA_HOME` is a JRE); validate warns when `mvnw` is missing.
- `Dockerfile`: two stages, both from the template. `eclipse-temurin:25-jdk` builds with the wrapper and `jlink`s a runtime of `java.base`, `java.xml`, `java.logging`, `java.net.http`, `jdk.httpserver`, `jdk.unsupported`; `gcr.io/distroless/base-nossl-debian13:nonroot` runs it, about 68 MB. The `ENTRYPOINT` is the exec form (`java -XX:MaxRAMPercentage=75 -cp /app/*:/app/lib/* kelvin.app.Main`), so the JVM is PID 1 and gets `SIGTERM`. A library that needs another JDK module fails at runtime with `NoClassDefFoundError`: add the module to the `jlink` list, or switch to the commented `distroless/java25` stage.
- `.dockerignore` keeps `target/` out of the build context; `src/main/resources/simplelogger.properties` sets the log line (ISO time, level, thread, logger) on stderr.
- Layout: `src/main/java/kelvin/app/Main.java` in the fixed package `kelvin.app` (the pom and the Dockerfile name `kelvin.app.Main`), further classes beside it; `src/test/java/kelvin/app/MainTest.java` (validate warns without a `*Test.java` under `src/test/java`); `app.yaml` and `ui_schemas/` at the root as for any app. No `module-info.java`: the app runs on the class path.

## Test
A temporary directory stands in for the volume; a second harness on a new `Main` with the same file is the restart.
```java
package kelvin.app;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import ai.kelvin.sdk.krn.Krn;
import ai.kelvin.sdk.message.NumberData;
import ai.kelvin.sdk.message.RuntimeManifest;
import ai.kelvin.sdk.testing.KelvinAppTest;
import ai.kelvin.sdk.testing.ManifestBuilder;
import com.sun.net.httpserver.HttpServer;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class MainTest {
  private static final Path APP_YAML = Path.of("app.yaml");
  private static final Krn TEMPERATURE = Krn.assetDatastream("pump-001", "temperature");
  private static final RuntimeManifest MANIFEST =
      ManifestBuilder.fromAppYaml(APP_YAML).addAsset("pump-001", Map.of("max_temperature", 80.0), Map.of()).build();

  @Test
  void theStateSurvivesARestart(@TempDir Path volume) throws Exception {
    Path file = volume.resolve("last_state.properties");
    Main[] main = new Main[1];
    try (KelvinAppTest harness = new KelvinAppTest(builder -> (main[0] = new Main(builder, file)).app(), MANIFEST).connect()) {
      harness.publish(NumberData.of(TEMPERATURE, 95.0));
      harness.runUntilIdle();
      assertEquals(List.of(true), harness.payloads("temperature_alert"));
    }
    assertTrue(Files.readString(file).contains("pump-001=true"));
    assertEquals(1, main[0].alertsPublished.get());

    try (KelvinAppTest harness = new KelvinAppTest(builder -> new Main(builder, file).app(), MANIFEST).connect()) {
      harness.publish(NumberData.of(TEMPERATURE, 96.0));
      harness.runUntilIdle();
      assertEquals(List.of(), harness.outputs(), "still in alert: nothing published again after the restart");
    }
  }

  @Test
  void theMetricsAreServedInThePrometheusFormat() throws Exception {
    HttpServer server = Main.serveMetrics(0, () -> 3); // port 0: any free port
    try (HttpClient client = HttpClient.newHttpClient()) {
      URI uri = URI.create("http://localhost:" + server.getAddress().getPort() + "/metrics");
      String body = client.send(HttpRequest.newBuilder(uri).build(), HttpResponse.BodyHandlers.ofString()).body();
      assertTrue(body.contains("alerts_published_total 3\n"), body);
    } finally {
      server.stop(0);
    }
  }
}
```

## Rules
None beyond the main page's.
