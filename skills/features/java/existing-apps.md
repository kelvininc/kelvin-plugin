# Existing apps: change what is there (Java)

The page is [../existing-apps.md](../existing-apps.md) (declaration, schema, what the operator sets, platform rules); this is its Java side.

## Code
A `pom.xml` in the app folder makes it a Java app (`lay_down.py --print` run from the folder detects it and prints the Java files). The layout `kelvin app create <name> --lang java` writes:
```text
app.yaml, ui_schemas/                        the declaration, as for any app
pom.xml                                      dependencies and build; <version> in step with app.yaml's
mvnw, mvnw.cmd, .mvn/wrapper/                the Maven wrapper: ./mvnw needs no Maven install
Dockerfile, .dockerignore                    the image: a Maven build stage and a jlink runtime
src/main/java/kelvin/app/Main.java           Main(KelvinApp.Builder) registers every callback, timer and task
src/main/resources/simplelogger.properties   the log format
src/test/java/kelvin/app/MainTest.java       the tests on the SDK's harness
```
An app written by hand may use another package or a `module-info.java` (`requires ai.kelvin.sdk;`): keep what is there, and put a new class in the package of `Main`.

The new handler is one more registration in the constructor's builder chain, `.onData(Filter.inputs("suction_pressure").as(NumberData.class), this::checkSuction)`, and a private method next to the existing ones, in their style. It gets its own state (a new instance field, never a key squeezed into the existing handler's map), its parameters read through `app.configuration().asset(asset)` per call, and a log line with the asset. A typed callback slot (`onData(fn)`, `onControlChange`, `onConfiguration`, ...) takes one function: when the slot is taken, add a filtered `onData(filter, handler)` (any number) or branch inside the existing callback the way it already branches. A constructor that takes more than the builder (a `Clock`, a `Health`) keeps its signature, and the tests keep passing the same.

A `Main` that builds its own `KelvinApp.builder()` inside, or keeps the app in a static field, cannot run on the harness: move it to the `Main(KelvinApp.Builder)` convention ([testing.md](../testing.md)) when the change needs tests (it always does), keep every handler's logic as it was, and say so in the reply.

A work order, ticket or command is a `CustomAction` ([custom-actions.md](../custom-actions.md)): its outcome arrives in `onCustomActionReport`, never from `app.publish` returning.

## Configuration and parameters
A new parameter is read through `app.configuration().asset(asset)` per call; a new app-wide setting the way the app already reads its configuration: a field set in `onConnect` and `onConfiguration`, or `app.configuration().configuration()` per call ([configuration.md](../configuration.md)).

## Test
With `src/test/java`: add the new handler's tests to `MainTest` (a method per behaviour, or a `@Nested` class) and leave the existing ones alone. Without: create `MainTest.java` in the package of `Main` from the [testing.md](../testing.md) skeleton, with a test per existing handler, and check that `pom.xml` has `ai.kelvin:kelvin-sdk-testing` (the SDK's version) and `org.junit.jupiter:junit-jupiter` in test scope and the surefire plugin (the template's pom has the three). `ManifestBuilder.fromAppYaml(APP_YAML)` picks up the new declaration. The tests a second alarm needs: the [checklist](../testing.md#rules) on the new input (both sides of its limit and the exact limit, two assets), plus a reading on the new input that leaves the old alarm's outputs as they were (`payloads("discharge_alarm")` unchanged).

Run from the app folder: `./mvnw -B test` (a JDK 21 or newer with `javac`; the wrapper downloads Maven on first use), one class with `-Dtest=MainTest`; then `kelvin app validate --app-dir . --offline --json`.

## Rules
- Keep the package, the constructor's signature and the build files as they are. A new library goes in `pom.xml` under `<dependencies>` (compile scope; test libraries in test scope), never as a jar copied into the folder; one that needs another JDK module also needs it in the Dockerfile's `jlink` list ([app-yaml.md](../app-yaml.md)).
- `kelvin app validate` on a Java app checks `pom.xml`, not the sources: an error when it does not depend on `ai.kelvin:kelvin-sdk`, warnings for `kelvin-sdk-testing` outside test scope, for a `<version>` that differs from `app.yaml`'s, for no `*Test.java` under `src/test/java` and for a missing `mvnw`. A second typed callback of the same slot throws `IllegalStateException` when `Main` is constructed, so every test fails at once: the tests are what check the code.
