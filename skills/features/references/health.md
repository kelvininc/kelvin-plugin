# Application Health Reference (`kelvin.health`)

## When to Use

**Opt-in only.** Load this file only when the request asks for health probes, liveness or readiness; never offer it and never wire `kelvin.health` into an app that did not ask for it. The declaration, code and test are on the feature page [health-ha.md](../health-ha.md); this file is the API detail.

Use it to report liveness and readiness from anywhere in app code. The state is served over HTTP (`GET /health/live`, `GET /health/ready`): failing liveness restarts the workload; failing readiness reports "up but not usable" without restarting it. The app declares the orchestrator's probes in `app.yaml`, and the platform injects the port from the liveness probe — see [app.yaml Wiring (Required)](#appyaml-wiring-required).

Works the same for SmartApps (`type: app`) and importers (`type: importer`). Part of the base `kelvin-python-sdk` — no extra required.

## Table of Contents
- [When to Use](#when-to-use)
- [Model](#model)
- [Standard Wiring (Decorator SmartApp)](#standard-wiring-decorator-smartapp)
- [Manual Loop and Sync Apps](#manual-loop-and-sync-apps)
- [Watchdog Contract](#watchdog-contract)
- [API Summary](#api-summary)
- [not_ready vs unhealthy](#not_ready-vs-unhealthy)
- [app.yaml Wiring (Required)](#appyaml-wiring-required)
- [Pitfalls](#pitfalls)
- [Testing](#testing)

## Model

Two independent axes:

| Axis | Probe | Failing means | Recoverable in-process? |
|---|---|---|---|
| Liveness | `GET /health/live` | Orchestrator restarts the container | NO — `unhealthy()` is sticky; only a restart clears it |
| Readiness | `GET /health/ready` | The app reports itself out of rotation; no restart | YES — `ready()` puts it back |

`app.yaml` wires both axes: `health_check.liveness_probe` drives the restart path, and `health_check.readiness_probe` takes the workload out of rotation without restarting it. Point them at `/health/live` and `/health/ready` respectively — see [app.yaml Wiring (Required)](#appyaml-wiring-required). Give them separate endpoints: sharing one collapses the distinction, so a readiness failure restarts the container instead of merely holding traffic back.

`health.start()` binds the port named by `KELVIN_HEALTH_PORT` and serves the probes from a daemon thread. The app never sets that variable: the platform injects it from the `http_get.port` of the app's `liveness_probe`, so declaring an `http_get` liveness probe in `app.yaml` is what gives the server a port — see [app.yaml Wiring (Required)](#appyaml-wiring-required). Off the platform (local runs, tests, CI) the variable is unset and `start()` is a no-op — the same code runs everywhere.

Honest defaults: from `start()` until the code says otherwise, `/health/live` answers 200 and `/health/ready` answers 503 ("starting"). Starting slowly is not being broken.

How a restart actually happens — the app never restarts itself:

1. The orchestrator polls `GET /health/live` from outside the container every `period_seconds`, on the schedule the app declared in `app.yaml`.
2. The app answers 200, or 503 with the reason as the response body (visible in the workload's probe events).
3. After `failure_threshold` consecutive failed answers, the orchestrator kills and restarts the container.

So `unhealthy()` does not restart anything by itself: it makes subsequent probes fail. The `liveness_probe` block decides how fast that becomes a restart — and whether it happens at all, since with no probe declared nobody is asking.

## Standard Wiring (Decorator SmartApp)

Tie readiness to the stream connection, guard critical work, arm the watchdog:

```python
from kelvin import health
from kelvin.application import KelvinApp

app = KelvinApp()

# Watchdog petter: mounts when the app connects, heartbeats every window/3.
# Off the platform the watchdog is never armed and the task exits immediately,
# so this line is harmless in local runs and tests.
app.task(health.heartbeat_loop)


@app.on_connect
async def on_connect() -> None:
    health.ready()  # connected and configured: report ready


@app.on_disconnect
async def on_disconnect() -> None:
    health.not_ready("disconnected from the Kelvin stream")  # not usable, no restart


@app.timer(interval=5)
async def process_batch() -> None:
    # An escaping exception marks the app unhealthy (sticky) with the exception
    # as the probe body, so the orchestrator restarts the container — even though
    # the timer wrapper itself would swallow the exception and keep firing.
    with health.critical("process_batch"):
        ...


if __name__ == "__main__":
    health.start(watchdog=30.0)  # bind the injected KELVIN_HEALTH_PORT; arm the watchdog (starts nothing)
    app.run()
```

This code is half the feature — the app must also declare at least an `http_get` liveness probe in `app.yaml`, whose port the platform injects: [app.yaml Wiring (Required)](#appyaml-wiring-required).

Report a caught exception directly — the reason becomes the probe body:

```python
try:
    reconnect()
except ConnectionError as e:
    health.unhealthy(e)  # probe body: "ConnectionError: ..." -> restart
```

## Manual Loop and Sync Apps

Managing the event loop manually (the importer shape):

```python
async def main() -> None:
    health.start(watchdog=30.0)
    hb = asyncio.create_task(health.heartbeat_loop())
    try:
        await app.connect()
        ...  # ingestion loop; call health.ready()/not_ready() as connection state changes
    finally:
        hb.cancel()
```

Sync apps — and async apps that want the watchdog to prove work progresses rather than "loop alive" — heartbeat from the main loop instead of running the petter:

```python
health.start(watchdog=30.0)
while True:
    process_batch()
    health.heartbeat()
```

## Watchdog Contract

- **Optional, off by default.** Plain `health.start()` arms nothing: the probes then answer purely from what the app reports via `ready()` / `not_ready()` / `unhealthy()`. Add the watchdog when a wedged app would otherwise keep answering 200 — a hung loop reports nothing, so only a missing heartbeat exposes it.
- `health.start(watchdog=N)` arms hung-app detection: if nothing calls `health.heartbeat()` within an `N`-second window, both `/health/live` and `/health/ready` start answering 503 with `watchdog: no heartbeat in Ns`. The failing liveness probe is what restarts the workload, so the watchdog only bites if `app.yaml` declares the probe — code alone detects the hang and nothing acts on it.
- **A lapse is not sticky, unlike `unhealthy()`.** It is computed at probe time from the last heartbeat: a loop that resumes beating before `failure_threshold` consecutive probes have failed answers 200 again and is never restarted. Only a lapse that persists past the threshold ends in a restart.
- **Arming starts nothing.** Heartbeating is always the app's job: register `app.task(health.heartbeat_loop)` (decorator apps), run `asyncio.create_task(health.heartbeat_loop())` yourself (manual loop), or call `health.heartbeat()` from the main loop (sync apps).
- `heartbeat_loop` beats 3× per window (jitter tolerance: a lapse needs ~three consecutive missed beats, i.e. a loop hung for a full window, not one briefly busy). It exits immediately when no watchdog is armed.
- **Pick a window longer than the app's worst-case startup/connect time.** In the decorator shape the petter mounts on first connect; a window shorter than a slow connect trips the watchdog while the app is still starting.

## API Summary

| Call | Effect |
|---|---|
| `health.start(watchdog=None)` | Bind the port from `KELVIN_HEALTH_PORT` (injected by the platform from the `http_get` liveness probe's port) and serve probes from a daemon thread. No-op off-platform — but still counts as started, so a second call raises `RuntimeError` everywhere. `watchdog=N` arms hung-app detection. |
| `health.ready()` | Mark ready: `/health/ready` answers 200. |
| `health.not_ready(reason="")` | Mark not ready: `/health/ready` answers 503, no restart. Recoverable. |
| `health.unhealthy(reason="")` | Fail liveness. Sticky — only a restart clears it. |
| `health.heartbeat()` | Prove progress; resets the watchdog window. |
| `health.heartbeat_loop()` | Coroutine that heartbeats forever (window/3). Returns immediately when no watchdog is armed. |
| `health.critical(label="")` | Context manager: an escaping `Exception` calls `unhealthy(exc)` and re-raises. `KeyboardInterrupt` / `SystemExit` / `asyncio.CancelledError` pass through untouched — shutdown is not a broken app. |
| `AppHealth(port=None)` | The class behind the module functions (they delegate to `health.default`). Construct directly in tests (`port=0` binds an ephemeral port) or for a custom port. Also exposes `.port`, `.stop()`, and the probe-time answers `.check_live()` / `.check_ready()` → `(bool, reason)`. |

`reason` accepts `str` or an exception (`Reason = str | BaseException`).

## not_ready vs unhealthy

| Situation | Call | Why |
|---|---|---|
| Disconnected, dependency temporarily down, warming up, loading a model | `not_ready(reason)` | Recoverable — a restart would not help; report not-ready until `ready()` |
| Wedged loop, corrupted state, an error only a restart fixes | `unhealthy(reason)` | Sticky liveness failure — the orchestrator restarts the container |
| Work whose failure means "this app is broken" | `with health.critical(label):` | Converts escaping exceptions into `unhealthy` automatically |

## app.yaml Wiring (Required)

Using `kelvin.health` means declaring the orchestrator probes under `defaults.system.health_check` — code alone does nothing:

- `liveness_probe` with `type: http_get`, polling `/health/live`. The platform injects its `http_get.port` into the container as `KELVIN_HEALTH_PORT`, the port `health.start()` binds. Without an `http_get` liveness probe no port is injected, so `start()` is a silent no-op and no probe endpoint exists; without any liveness probe, nothing acts on the state the app reports and `unhealthy()` never restarts anything.

Optionally add `readiness_probe` polling `/health/ready`, so `not_ready()` actually takes the workload out of rotation. Without it, readiness is reported but nothing acts on it.

```yaml
defaults:
  system:
    health_check:
      liveness_probe:
        type: http_get
        initial_delay_seconds: 5   # grace before the first probe
        period_seconds: 10
        timeout_seconds: 2
        failure_threshold: 3       # restart after 3 consecutive failures
        http_get:
          path: /health/live
          port: 18780              # injected as KELVIN_HEALTH_PORT
      readiness_probe:             # optional; holds traffic back without restarting
        type: http_get
        initial_delay_seconds: 5
        period_seconds: 10
        timeout_seconds: 2
        failure_threshold: 3
        success_threshold: 1       # consecutive passes before ready again
        http_get:
          path: /health/ready      # distinct from the liveness path
          port: 18780              # same port: one server answers both paths
```

- Any free container port works (18780 is only the example's choice); give the readiness probe the liveness probe's port, since `health.start()` serves both endpoints on the one injected port.
- Do not declare `KELVIN_HEALTH_PORT` in `defaults.system.environment_vars`. It is a protected platform variable: the upload is rejected (`400`, `KELVIN_HEALTH_PORT is a system protected environment variable`), and only after the image has been built and pushed.
- Restart latency after the app turns unhealthy ≈ `failure_threshold × period_seconds` — ~30 s with the values above; `initial_delay_seconds` only delays the first probe after a (re)start. A hang detected by the watchdog adds up to one window on top, since the lapse must be noticed first.
- Keep `initial_delay_seconds` above the app's worst-case startup/connect time, and the watchdog window above it too, or the orchestrator restarts an app that is merely slow to start.
- `not_ready()` has an orchestrator effect only when `app.yaml` declares a `readiness_probe`; without one it just changes what `/health/ready` answers and logs a warning. Declare the probe if you want the platform to act on readiness — `success_threshold` sets how many consecutive passes mark the workload ready again.
- No `defaults.system.ports` entry is needed (the probe reaches the container port directly) and no `api_permissions` are involved.

## Pitfalls

- Wiring the code but not `app.yaml` is the common failure: without an `http_get` `liveness_probe` the platform injects no `KELVIN_HEALTH_PORT`, so the app logs `health server disabled` and serves nothing. A correctly wired app logs `health server started port=...` at startup.
- `@app.timer` / `@app.stream` swallow handler exceptions (the timer keeps firing) — without `health.critical(...)` a permanently-failing handler never restarts the app. The guard is what turns "fails every time" into a restart.
- `unhealthy()` is not for transient errors — it is sticky. Use `not_ready()` for anything the app can recover from in-process.
- `start()` is safe at any call site but must be called exactly once; a second call raises `RuntimeError` (on and off the platform).
- Registering `app.task(health.heartbeat_loop)` without ever arming a watchdog is harmless — the task exits immediately.

## Testing

The module functions delegate to the global `health.default`, and `unhealthy()` is sticky — swap the instance per test or state leaks between tests. This is the pattern the SDK's own example tests use:

```python
from typing import Iterator

import pytest

from kelvin import health
from kelvin.health import AppHealth


@pytest.fixture(autouse=True)
def fresh_default(monkeypatch: pytest.MonkeyPatch) -> Iterator[AppHealth]:
    """Swap the module default: port 0 binds an ephemeral port when started."""
    instance = AppHealth(port=0)
    monkeypatch.setattr(health, "default", instance)
    yield instance
    instance.stop()
```

- State assertions need no server: `assert fresh_default.check_ready() == (True, "ok")` (and `check_live()`) are pure state reads — use them inside `async with KelvinAppTest(...)` to assert what `on_connect`/`on_disconnect` did.
- To test what the orchestrator would see, call `fresh_default.start()` (port 0 → ephemeral), read `fresh_default.port`, and GET `/health/live` / `/health/ready` — this is real HTTP against a real socket, not virtualised by the test harness.
