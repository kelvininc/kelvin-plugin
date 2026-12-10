# Runtime behaviour: what the SDK does that the code must account for

**app.yaml:** none

Read this page when reviewing or debugging an app, or before writing a handler shape no page shows. The rules every page relies on are in [SKILL.md](SKILL.md#rules-every-page-relies-on); the SDK's lifecycle, message and routing details and the symptom-to-cause table are per language:

- Python: [python/runtime-behaviour.md](python/runtime-behaviour.md) (Lifecycle details, Messages and serialization, Routing, Symptom to cause)
- Java: [java/runtime-behaviour.md](java/runtime-behaviour.md) (Lifecycle details, Messages and serialization, Routing, Symptom to cause)
- C#: [csharp/runtime-behaviour.md](csharp/runtime-behaviour.md) (Lifecycle details, Messages and serialization, Routing, Symptom to cause)

## Credentials
- Never declare `KELVIN_CLIENT__URL`, `KELVIN_CLIENT__CLIENT_ID` or `KELVIN_CLIENT__CLIENT_SECRET` in `defaults.system.environment_vars`: the platform injects them and the API client reads them on first use. Never write credentials into the code or `app.yaml`; use `defaults.system` secret volumes ([app-yaml.md](app-yaml.md)).

## See also
- [app-io.md](app-io.md) handlers and callbacks · [timers-schedules-tasks.md](timers-schedules-tasks.md) · [publish-guard.md](publish-guard.md) · [health-ha.md](health-ha.md)
- [testing.md](testing.md) the harness these rules were checked in
