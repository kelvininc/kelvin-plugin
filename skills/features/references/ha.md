# Leader Election Reference (`kelvin.ha`)

## When to Use

**Opt-in only.** Load this file only when the request asks for HA, replicas or leader election; never offer it and never wire `kelvin.ha` into an app that did not ask for it. The declaration, code and test are on the feature page [health-ha.md](../health-ha.md); this file is the API detail.

Use it to run N replicas of the same app at the edge with exactly one acting at a time: a background check-in loop elects against the cluster-local Leader API, and the app gates its work on `leader.is_leader`. Followers run the full app, tick idle, and take over at their first check-in after the leader's lease runs out.

Works for SmartApps (`type: app`) and importers (`type: importer`). Part of the base `kelvin-python-sdk` — no extra required.

## Table of Contents
- [When to Use](#when-to-use)
- [Model](#model)
- [Async Pattern (Decorator SmartApp)](#async-pattern-decorator-smartapp)
- [Sync Pattern](#sync-pattern)
- [API Summary](#api-summary)
- [app.yaml: Nothing to Declare](#appyaml-nothing-to-declare)
- [Pitfalls](#pitfalls)
- [Testing](#testing)

## Model

- **Calling elect IS the heartbeat** — the check-in loop is the keep-alive; there is nothing separate to manage.
- **Fail-closed**: leadership holds only while the last response confirmed it AND the granted lease has not expired. If the Leader API becomes unreachable, `is_leader` drops to `False` within one lease duration and stays there.
- **Leadership is advisory**: `kelvin.ha` faithfully reflects what the Leader API reports, but does not fence stale writes (e.g. from a replica that paused past its lease and has not yet observed its own demotion). Apps performing correctness-critical writes must add fencing downstream — `is_leader` is not a lock.
- **Zero config**: `LeaderElection()` / `AsyncLeaderElection()` take no constructor arguments — identity and target come from platform-injected `KELVIN_*` environment variables the app never declares or reads. If they are missing (e.g. running outside a Kelvin workload), construction does **not** raise: a warning is logged, `start()` is a no-op, and `is_leader` stays `False` — the same code runs everywhere. Do not wrap construction in try/except; off-platform the replica just behaves as a permanent non-leader.
- Events are edge-triggered: lease renewals never re-fire `on_promoted`.

## Async Pattern (Decorator SmartApp)

Construct at module scope, gate each unit of work on `is_leader`, stop cleanly:

```python
import asyncio

from kelvin.application import KelvinApp
from kelvin.ha import AsyncLeaderElection
from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number

app = KelvinApp()
leader = AsyncLeaderElection()  # identity and target from platform-injected env vars


@leader.on_promoted
async def on_promoted() -> None:
    ...  # resume publishing / take over the active role


@leader.on_demoted
async def on_demoted() -> None:
    ...  # drain queues / stand by


@app.timer(interval=5)
async def publish_sequence() -> None:
    # Gate each unit of work (rather than blocking startup on wait_until_leader):
    # every replica runs fully, so a follower takes over the moment it wins the lease.
    if not leader.is_leader:
        return
    for asset in app.assets:
        await app.publish(Number(resource=KRNAssetDataStream(asset, "sequence"), payload=...))


async def main() -> None:
    await leader.start()
    try:
        await app.run_forever()
    finally:
        # A cleanly stopped replica stops acting at once (on_demoted runs);
        # the Leader API has no release, so the lease runs out on its own.
        await leader.stop()


if __name__ == "__main__":
    asyncio.run(main())
```

## Sync Pattern

`LeaderElection` runs the check-in loop in a daemon thread. Callbacks are registered by assignment and must be sync callables:

```python
import time

from kelvin.ha import LeaderElection

leader = LeaderElection()
leader.on_promoted = resume_publishing  # sync callables only
leader.on_demoted = drain_queues
leader.start()

while True:
    if leader.is_leader:
        publish()
    time.sleep(1)
```

## API Summary

| Member | Behavior |
|---|---|
| `LeaderElection(resource=None)` / `AsyncLeaderElection(resource=None)` | No args in production. Pass a `kelvin.krn` instance as `resource` ([krn.md](krn.md)) to contend something other than the default, `KRNApp(<KELVIN_APP_NAME>)` (`krn:app:<KELVIN_APP_NAME>`); the Leader API rejects non-KRN resources. |
| `start()` | Start the background check-in loop (thread / asyncio task). No-op if already running or if election is disabled (env missing). Async variant is awaited. |
| `stop()` | Stop the loop and demote locally right away, firing `on_demoted` if this replica led. Safe to call from inside a callback. |
| `is_leader` | `True` only while the last response confirmed leadership AND the lease has not expired (fail-closed). |
| `wait_until_leader(timeout=None) -> bool` | Block (sync) / await (async) until this replica is leader; `False` on timeout, `None` waits indefinitely. |
| `current_leader` | Last observed leader identity — visible to followers too. Not cleared on demotion or stop. |
| `on_promoted` / `on_demoted` | Callback slots, registered by decorator (`@leader.on_demoted`) or assignment (`leader.on_demoted = fn`). Callback exceptions are logged and the loop keeps running. `AsyncLeaderElection` accepts sync or async callables; `LeaderElection` accepts sync only — an `async def` there is logged as an error and dropped, not run. |

## app.yaml: Nothing to Declare

`kelvin.ha` needs **no `app.yaml` changes**: the `KELVIN_*` variables are platform-injected, and the replica count is deployment-side configuration, not an `app.yaml` field. Declare the app's outputs as usual — every replica declares the same ones; only the leader publishes.

## Pitfalls

- Gate each unit of work on `is_leader`; do not block startup on `wait_until_leader()`. A replica blocked in startup is not a warm standby — takeover should be instant.
- `is_leader` is not a mutex and not a fence. Never rely on it alone for correctness-critical writes; add downstream fencing (idempotent writes, versioning).
- Always call `stop()` on shutdown (the `finally` in the pattern above), so `on_demoted` runs. The Leader API has no release: stopped or killed, the replica's lease runs out on its own and another replica takes over at its first check-in after that.
- Do not cache `is_leader` across awaits/iterations — check it per unit of work; it can drop at any lease boundary.
- An app that logs `Leader election disabled: settings could not be loaded` is running without the platform-injected `KELVIN_*` env vars — expected locally and in tests without the conftest below, wrong on the platform.

## Testing

The election loop runs on **real time** — the test harness's `VirtualClock` drives only timers/windows/schedules — so tests fake the Leader API with a short lease to make promotion and fail-closed demotion resolve in milliseconds. This is the pattern the SDK's own example tests use:

`tests/conftest.py` — these are the variables the platform injects in production; tests must set all five **before** the test module imports `main` (module-scope construction reads them at import time):

```python
import os

os.environ.setdefault("KELVIN_CLUSTER_NAME", "test-cluster")
os.environ.setdefault("KELVIN_WORKLOAD_NAME", "wl-01")
os.environ.setdefault("KELVIN_APP_NAME", "my-app")
os.environ.setdefault("KELVIN_LEADER_API_ADDRESS", "127.0.0.1")
os.environ.setdefault("KELVIN_LEADER_API_PORT", "9000")
```

Fake the API with a flag-controlled `httpx.MockTransport`, injected into the app's real instance before `start()`:

```python
import json

import httpx
import pytest
from main import leader


class FakeLeaderAPI:
    def __init__(self) -> None:
        self.granting = True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not self.granting:
            raise httpx.ConnectError("leader API unreachable")  # the fail-closed path
        body = json.loads(request.content)
        return httpx.Response(200, json={
            "lease_duration": "90ms",  # short lease: demotion edges resolve in ms
            "resources": [{"resource": body["resources"][0], "leader": True,
                           "current_leader": body["id"]}],
        })


@pytest.fixture
def fake_api(monkeypatch: pytest.MonkeyPatch) -> FakeLeaderAPI:
    fake = FakeLeaderAPI()
    monkeypatch.setattr(leader, "_transport", httpx.MockTransport(fake))
    return fake
```

- Promotion: `await leader.start()`, then `assert await leader.wait_until_leader(timeout=2.0)`.
- Follower: `fake.granting = False` from the start — `wait_until_leader(timeout=0.3)` returns `False`, app publishes nothing.
- Fail-closed demotion: flip `fake.granting = False` while leading, poll `leader.is_leader` until it drops (within one lease), assert publishing stopped.
- Always `await leader.stop()` in a `finally` inside the test, before the harness exits.
