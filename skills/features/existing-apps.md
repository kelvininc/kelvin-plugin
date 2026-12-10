# Existing apps: change what is there

## Intent
Change an app that already exists ("add a second alarm", "also publish the average", "fix the cooldown"): read `app.yaml`, the code, the tests when present and the dependency file before writing; keep what the request does not name byte for byte; add the new behaviour the way the code already does things. A detail the app or a feature page has a default for is taken, and said in the final reply. The page of the feature being added is the source for its declaration, code and test. An app's own skills and instructions (`.skills/`, `.claude/skills/`, `AGENTS.md`, `CLAUDE.md`) are the user's: follow them. Only the `kelvin-sdk`, `kelvin-sdk-app`, `kelvin-sdk-importer` and `kelvin-sdk-testing` skills there are an older copy of this documentation, written by an older `kelvin` CLI: where the two disagree, this documentation wins. That CLI also wrote an `AGENTS.md` that names those skills, and a `CLAUDE.md` that links to it: where they disagree with this documentation, it wins there too, but what the user added to them is the user's: follow it. Leave the older set in place; do not delete it.

## app.yaml
Declare first: add the new input, output, parameter (with its `defaults.parameters` value), recommendation type or action type to the existing `app.yaml` ([app-io.md](app-io.md), [parameters.md](parameters.md)), keeping the existing entries and their order. Leave alone unless the new behaviour needs them: `flags`, `defaults.system`, `api_permissions` (a new API call needs its permission, [api-permissions.md](api-permissions.md)), the Dockerfile, `config.yaml`, and an older `spec_version` (4.x: validate accepts it offline with a warning, not an error; bump it only when the request needs a 5.0.0 section).

## ui_schemas
A new parameter gets its entry in the existing `ui_schemas/parameters.json` (a new action type its own file under `ui_schemas.custom_actions`); existing entries stay as they are.

## Code and tests
- Python: [python/existing-apps.md](python/existing-apps.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/existing-apps.md](java/existing-apps.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/existing-apps.md](csharp/existing-apps.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
A new per-asset knob is a parameter (declared with a default and a `ui_schemas` entry, read per call); a new app-wide setting goes in `defaults.configuration` and the existing `ui_schemas/configuration.json`, read the way the app already reads its configuration ([configuration.md](configuration.md)). Existing values and flags keep their defaults.

## Rules
- **Platform limit:** every stream, parameter and type the new code uses is declared in `app.yaml`: a publish on an undeclared stream makes the test harness warn, an undeclared input or parameter passes it silently, and nothing checks either in production, where both fail; a duplicate name across `data_streams` inputs and outputs is an error for `kelvin app validate`. `validate` does not read the code: the tests, through the harness's warning, are what checks that a handler publishes what `app.yaml` declares, so every handler gets one.
- Detect the layout and keep it: the language file lists the layouts that exist and how each runs its tests; convert one only when the request asks.
- Never rewrite an existing handler to match a feature page. The new handler gets its own state (never a key squeezed into the existing one's), its own parameters read per call and a log line with the asset; copy the structure of the handler next to it and lift the logic from the closest feature page when the shape is new to this app. Deprecated names still work and are renamed only when the request is about them. A `kelvin-spec` or planning file, `CLAUDE.md`, `.skills/`: not the app's code, not yours to change.
- A work order, ticket or command the app raises is a custom action ([custom-actions.md](custom-actions.md)): whether it was created or carried out comes back later as a report, never from the publish; "record whether it succeeded" means the report handler publishing the report's state.
- Check after the change: the tests with the layout's command (the language file), then `kelvin app validate --app-dir . --offline --json`; done means the tests pass and validate reports no errors. Run validate again after any later edit of `app.yaml`, `ui_schemas/` or the dependency file.
- Tests: with tests, add one test class for the new handler and leave the existing tests alone unless a changed handler makes them fail for the right reason; without, add tests for every existing handler too (the request did not ask: say so in the reply), through the [checklist](testing.md#rules). Reply with what changed, what was kept as it was, and the defaults assumed.

## See also
- [testing.md](testing.md) (the checklist; the skeleton is in its language file) · [app-yaml.md](app-yaml.md) · [runtime-behaviour.md](runtime-behaviour.md) (symptom to cause when the changed app misbehaves)
