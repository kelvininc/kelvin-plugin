# Health probes and HA leader election

## Intent
App monitoring with health probes (restart on hang, readiness out of rotation) and high availability with leader election (N replicas of one workload, one leader acts, failover). Both opt-in: add neither unless the request asks for a restart on hang, readiness, replicas or failover.

## app.yaml
The health server needs the `http_get` liveness probe below: the platform injects its port into the container as `KELVIN_HEALTH_PORT`, which the app's health server binds, so the app never declares that variable. Leader election declares nothing (the replica count is deployment-side, the `KELVIN_*` identity variables are platform-injected).

```yaml
defaults:
  system:
    health_check:
      liveness_probe:
        type: http_get
        http_get: {path: /health/live, port: 18780}  # any free port; injected as KELVIN_HEALTH_PORT
        initial_delay_seconds: 5  # above the worst-case startup/connect time; period 10 s and failure_threshold 3 are schema defaults
      readiness_probe:            # optional: only when the request asks for readiness (out of rotation without a restart)
        type: http_get
        http_get: {path: /health/ready, port: 18780}  # the liveness port (one server answers both paths), never the liveness path
        success_threshold: 1      # readiness only: consecutive passes before ready again
```

`liveness_probe` and `readiness_probe` take the same three mechanisms: one `type`, configured in the sub-block of the same name; the timing fields sit on the probe beside `type`, never inside the sub-block.

| `type` | Sub-block fields | Passes when |
| --- | --- | --- |
| `http_get` | `port` (required, 1-65535), `path`, `scheme` (`http`\|`https`), `http_headers` (`[{name, value}]`) | the response is a success (the SDK's health server answers 200, or 503 with the reason) |
| `tcp_socket` | `port` (required, 1-65535) | the port accepts a connection |
| `exec` | `command` (required, list of strings, run inside the container) | the command exits 0 |

| Timing field | Liveness default | Readiness default | Minimum |
| --- | --- | --- | --- |
| `initial_delay_seconds` | 0 | 0 | 0 |
| `period_seconds` | 10 | 10 | 1 |
| `timeout_seconds` | 1 | 1 | 1 |
| `failure_threshold` | 3 | 3 | 1 |
| `success_threshold` | (none) | 1 | 1 |

A restart follows about `failure_threshold × period_seconds` after the app turns unhealthy (~30 s with the defaults); a readiness failure takes as long to mark the workload not-ready, and `success_threshold × period_seconds` to mark it ready again. There is no startup probe: a slow start is covered by `initial_delay_seconds`, or by a readiness probe that fails until the app reports ready. No `defaults.system.ports` entry is needed.

## ui_schemas
None: health and HA have no operator form.

## Code and tests
- Python: [python/health-ha.md](python/health-ha.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/health-ha.md](java/health-ha.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/health-ha.md](csharp/health-ha.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
Nothing at runtime. The port and the probe timings are `defaults.system` (part of the app version, changed by a redeploy); the watchdog window is set in the code; the replica count is set at deployment, not in `app.yaml`.

## Rules
- **Platform limit:** `KELVIN_HEALTH_PORT` is injected by the platform from the `http_get.port` of the liveness probe. Without an `http_get` liveness probe no port is injected, the health server stays off and nothing polls; a declared `KELVIN_HEALTH_PORT` under `environment_vars` is rejected at upload (`400`, `KELVIN_HEALTH_PORT is a system protected environment variable`), after the image is built and pushed. `kelvin app validate` (check `system`) errors on the declared variable for every app type (`declares KELVIN_HEALTH_PORT, a protected platform variable`); it does not read the code, so an app that serves health without an `http_get` liveness probe (none, no `type`, `{}`, `tcp_socket` or `exec`) passes validate and is never polled.
- **Platform limit (`readiness_probe`, rejected by validate):** no `type`, an unknown `type`, a `type` without its sub-block (`port`/`path` on the probe instead of in `http_get`), a sub-block for another mechanism, a sub-block without its required field, `port` outside 1-65535, `scheme` other than `http | https`, an `http_headers` entry without `name` or `value`, a name outside `^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$`, an empty value or one with non-printable-ASCII characters, a string `command`, an empty `command` list or an empty string in it, timing values below the minimum.
- **Platform limit (`liveness_probe`, rejected by validate):** an unknown `type`, a sub-block without its required field, `port` outside 1-65535, the same `http_headers` and `command` rules as readiness, a string `command`, timing values below the minimum. **Not checked, follow anyway:** an app that serves health needs an `http_get` liveness probe (above); a `type` without its sub-block or with another mechanism's, `port`/`path` on the probe, a `success_threshold` on liveness; on either probe, unknown keys (`startup_probe`, extra fields beside `type`) and a readiness probe on the liveness path all pass.

## See also
- [references/health.md](references/health.md) · [references/ha.md](references/ha.md)
- [app-yaml.md](app-yaml.md) (`defaults.system`) · [runtime-behaviour.md](runtime-behaviour.md) (reconnect, shutdown)
