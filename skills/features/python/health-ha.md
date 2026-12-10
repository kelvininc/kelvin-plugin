# Health probes and HA leader election (Python)

The page is [../health-ha.md](../health-ha.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from kelvin import health
from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.message import AssetDataMessage, Boolean

app = KelvinApp()
app.task(health.heartbeat_loop)  # watchdog petter; exits at once when no watchdog is armed (tests, local runs)

@app.on_connect
async def on_connect() -> None:
    health.ready()

@app.on_disconnect
async def on_disconnect() -> None:
    health.not_ready("disconnected from the Kelvin stream")  # at shutdown only: a lost connection is retried silently

@app.stream(inputs=["temperature"])
async def check_temperature(msg: AssetDataMessage) -> None:
    with health.critical("check_temperature"):  # an escaping exception fails liveness (sticky) -> restart
        limit = float(app.assets[msg.resource.asset].parameters.get("max_temperature", 80.0))
        await app.publish(Boolean(resource=KRNAssetDataStream(msg.resource.asset, "temperature_alert"), payload=float(msg.payload) > limit))

if __name__ == "__main__":
    health.start(watchdog=30.0)  # binds the injected KELVIN_HEALTH_PORT, no-op off platform; call exactly once
    app.run()
```

`kelvin.ha`: `leader = AsyncLeaderElection()` at module scope with no arguments (identity from the platform-injected `KELVIN_*` variables; off the platform `is_leader` stays `False` and `start()` is a no-op), `await leader.start()` before `app.run_forever()`, `await leader.stop()` in `finally`, and every handler begins with `if not leader.is_leader: return`. The full pattern, sync variant and callbacks (`on_promoted`, `on_demoted`): [references/ha.md](../references/ha.md#async-pattern-decorator-smartapp).

## Configuration and parameters
Nothing at runtime: the watchdog window is the `health.start(watchdog=...)` argument; `kelvin.ha` takes its identity from the platform-injected `KELVIN_*` variables.

## Test
```python
from pathlib import Path

import pytest
from main import app

from kelvin import health
from kelvin.krn import KRNAssetDataStream
from kelvin.message import Boolean, Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

@pytest.mark.asyncio
async def test_ready_while_connected_and_live_after_work() -> None:
    manifest = ManifestBuilder.from_app_yaml(Path(__file__).resolve().parents[1] / "app.yaml").add_asset("pump-001", parameters={"max_temperature": 80.0}).build()
    async with KelvinAppTest(app, manifest=manifest) as harness:  # start() is never called: no port is bound
        assert health.default.check_ready() == (True, "ok")
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
        await harness.run_until_idle()
        assert health.default.check_live() == (True, "ok")
    assert health.default.check_ready() == (False, "disconnected from the Kelvin stream")
    assert [o.payload for o in harness.outputs if isinstance(o, Boolean)] == [True]
```

A test that triggers `unhealthy()` swaps `health.default` for a fresh `AppHealth(port=0)` per test (it is sticky), and probing over HTTP calls its `start()`: [references/health.md#testing](../references/health.md#testing). `kelvin.ha` tests set the five `KELVIN_*` variables in `tests/conftest.py` before `main` is imported and fake the Leader API with `httpx.MockTransport` on `leader._transport`; the election loop runs on real time, not the virtual clock: [references/ha.md#testing](../references/ha.md#testing).

## Rules
- Without the injected port `health.start()` is a no-op (`health server disabled` in the log).
- With `kelvin.health`, use `http_get` with `path: /health/live` for liveness and `path: /health/ready` for readiness: `tcp_socket` on `KELVIN_HEALTH_PORT` keeps passing after `unhealthy()` or a watchdog lapse (the server thread still accepts connections), and an omitted `path` probes `/`, which answers 404 (a permanent failure). `tcp_socket` and `exec` fit a process that serves no `/health/live` and does not import `kelvin.health`; an `exec` command runs in the app image, and `python:3.14-slim` has no `curl` or `wget`, so write it in Python: `["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18780/health/live', timeout=1)"]` exits 0 on 200 and 1 on 503 or 404.
- Separate paths: `/health/ready` answers 503 after `not_ready()`, before the first `ready()` (body `starting`), after `unhealthy()` and on a watchdog lapse; `/health/live` only after `unhealthy()` and a watchdog lapse. A liveness probe on `/health/ready` restarts the container on every `not_ready()` and every slow start; a readiness probe on `/health/live` never sees `not_ready()`. Without a `readiness_probe`, `not_ready()` only changes what `/health/ready` answers and logs a warning; with one, the workload stays not-ready until the first `health.ready()` (call it in `on_connect`).
- A lost platform connection never reaches readiness on its own: the SDK reconnects silently, `on_disconnect` runs only at shutdown, and `app.is_connected` stays `True` while it retries. When readiness should follow the data, call `not_ready()` from a timer when no input arrived for a few input periods, and `ready()` again on the next message.
- `health.start()` exactly once (a second call raises); `unhealthy()` is sticky, `not_ready()` is for anything recoverable; `@app.stream` and `@app.timer` swallow handler exceptions, so `health.critical(...)` is what turns a permanently failing handler into a restart; the watchdog window stays above the worst-case connect time ([references/health.md#pitfalls](../references/health.md#pitfalls)).
- `kelvin.ha`: `is_leader` is advisory, not a lock: never cache it across awaits, never block startup on `wait_until_leader()`, add fencing downstream for correctness-critical writes; always `stop()` on shutdown ([references/ha.md#pitfalls](../references/ha.md#pitfalls)).
