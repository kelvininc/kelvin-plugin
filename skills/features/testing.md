# Testing with the harness

## Intent
Write or fix the tests of a Kelvin app with the SDK's test harness: it replaces the platform connection with in-memory queues and the wall clock with a virtual one, so handlers, timers, windows and schedules run instantly and deterministically. An app laid down from a recipe already has its tests: adapt those (rename, change the values, add one test per new behaviour) and go through the checklist below; the language file has the harness for a handler shape the recipe does not test, and for an app with no tests yet ([existing-apps.md](existing-apps.md)). Every handler and every output type gets at least one test; when the user did not ask for tests, write them anyway and say so in the final reply.

## app.yaml
None: the tests build the runtime manifest from the app's own `app.yaml`, so it never drifts; never hand-copy the IO lists.

## ui_schemas
None.

## Code and tests
- Python: [python/testing.md](python/testing.md) (Code, Test, Rules)
- Java: [java/testing.md](java/testing.md) (Code, Test, Rules)
- C#: [csharp/testing.md](csharp/testing.md) (Code, Test, Rules)

## Configuration and parameters
The test manifest is what the harness gives the app: its assets with their parameters and properties, the app configuration and the declared IO. A message for an asset the manifest does not name is dropped before any handler in Python and delivered with a warning in Java and C# (the language file's harness): either way a test adds every asset it publishes to. A message the app publishes on a datastream the manifest does not let it write makes the harness warn, once per asset and datastream, naming the asset, the datastream and what the asset declares: data on a stream that is not an output, a control change on one that is not a control-change output, an acknowledgement on one that is not a control-change input, anything on an asset the manifest does not name. The test still passes, and nothing checks it in production: the SDK sends the message and the platform drops an undeclared output. An input name the app filters on that `app.yaml` does not declare passes the harness silently and never receives data on the platform. So build the manifest from `app.yaml` and add only what the test needs.

## Rules
The checklist every app's tests go through:
- Every handler (stream, timer, schedule, task, callback) has a test, and every output type an assertion: the harness warns about each undeclared name the app publishes on, on the paths a test drives only, and the run ends with no such warning.
- Both sides of every limit, and the exact limit (`>` against `>=`).
- Two assets at once when the app keeps per-asset state: one in the condition, one not, and neither leaks into the other.
- Every guard (complete, fresh, edge, cooldown) tested one input at a time, not only all of them together.
- Every builder field the app sets (expiration, auto-accept, evidences, retries) asserted on the message that went out.
- Every function that calls the platform API or an external system has a test of the request it builds (patch the client, assert the payload), not only a test with the function replaced.

## See also
- [existing-apps.md](existing-apps.md) (tests for an app that has none) · [runtime-behaviour.md](runtime-behaviour.md) (the SDK behaviour behind a surprising result) · [importer-io.md](importer-io.md) (importer streams in the manifest)
