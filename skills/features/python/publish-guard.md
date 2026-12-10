# Publish guard (multi-input decisions) (Python)

The page is [../publish-guard.md](../publish-guard.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from dataclasses import dataclass, field

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Boolean

app = KelvinApp()
INPUTS = ("pump_running", "flow_rate")


@dataclass
class AssetState:
    values: dict[str, bool | float | str] = field(default_factory=dict)  # latest payload per input, never object
    seen_at: dict[str, float] = field(default_factory=dict)  # arrival time, app.clock.perf_counter()
    active: bool = False  # condition held at the last evaluation (edge)
    published_at: float | None = None  # last publish, same clock (cooldown)


_state: dict[str, AssetState] = {}


@app.stream(inputs=list(INPUTS))
async def cache_input(msg: AssetDataMessage) -> None:
    st = _state.setdefault(msg.resource.asset, AssetState())
    st.values[msg.resource.data_stream] = msg.payload
    st.seen_at[msg.resource.data_stream] = app.clock.perf_counter()


@app.timer(interval=60)
async def evaluate() -> None:
    now = app.clock.perf_counter()
    for asset, st in list(_state.items()):
        info = app.assets.get(asset)
        if info is None or any(name not in st.values for name in INPUTS):  # 1. complete
            continue
        max_age = float(info.parameters.get("max_input_age_seconds", 21600))
        if any(now - st.seen_at[name] > max_age for name in INPUTS):  # 2. fresh
            logger.info("skipped: stale input", asset=asset)
            continue
        min_flow = float(info.parameters.get("min_flow_rate", 5.0))
        condition = bool(st.values["pump_running"]) and float(st.values["flow_rate"]) < min_flow
        rising, st.active = condition and not st.active, condition
        if not condition:  # 3. edge: nothing to publish while false
            continue
        cooldown = float(info.parameters.get("action_cooldown_seconds", 3600))
        if not rising and st.published_at is not None and now - st.published_at < cooldown:  # 4. cooldown
            continue
        st.published_at = now  # record BEFORE awaiting: handlers run concurrently
        logger.info("dry run", asset=asset, flow_rate=st.values["flow_rate"], min_flow=min_flow, rising=rising)
        await app.publish(Boolean(resource=KRNAssetDataStream(asset, "dry_run_alert"), payload=True))


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
The three parameters are read with `.parameters.get(name, default)` at every evaluation (the timer above), so an edit applies at the next tick ([parameters.md](../parameters.md)).

## Test
```python
from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Boolean, Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
TICK = 60  # @app.timer(interval=60)


def _manifest(**parameters: float) -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-01", parameters=parameters)


async def _burst(harness: KelvinAppTest) -> None:  # every input for one asset back to back, as the platform delivers them
    await harness.publish(Boolean(resource=KRNAssetDataStream("pump-01", "pump_running"), payload=True))
    await harness.publish(Number(resource=KRNAssetDataStream("pump-01", "flow_rate"), payload=1.0))
    await harness.run_until_idle()  # inputs land before the tick, so their arrival time is not the tick's


def _alerts(harness: KelvinAppTest) -> list[object]:
    return [o.payload for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "dry_run_alert"]


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_state", {})


@pytest.mark.asyncio
async def test_burst_publishes_exactly_one_output() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        await _burst(harness)
        await harness.run_until_idle(timeout=TICK + 1)
    assert _alerts(harness) == [True]


@pytest.mark.asyncio
async def test_persisting_condition_republishes_once_per_cooldown() -> None:
    async with KelvinAppTest(app, manifest=_manifest(action_cooldown_seconds=2 * TICK).build()) as harness:
        await _burst(harness)
        for _ in range(4):  # ticks at 60, 120, 180, 240 s: publish at 60 (edge) and 180 (cooldown)
            await harness.run_until_idle(timeout=TICK + 1)
    assert _alerts(harness) == [True, True]
```

## Rules
- **Asset lifecycle.** Drop the asset in `@app.on_asset_change`: `if new is None and old is not None: _state.pop(old.name, None)`.
- **State is per process.** Seed history at start with `await app.fetch_pre_fill(...)` ([windows.md](../windows.md)) or `app.api.timeseries` ([api-permissions.md](../api-permissions.md)).
- **State shared by handlers.** Handlers, timers, tasks and callbacks interleave at every `await` (one event loop: code with no `await` in it runs without interruption). A read-modify-write of shared state is safe only with no `await` between the read and the write: decide and record first, then await (the Code sets `published_at` before `app.publish`). A per-tick accumulator is read and reset in one step (`n = _counts.pop(asset, 0)` before the first `await` of the timer). Only when the new value depends on something awaited (an API answer) take a module-level `asyncio.Lock()` with `async with _lock:` around the read, the await and the write, in every handler that writes the same keys; keep the locked section short, the waiting handler queues its messages. A plain `def` handler runs in a worker thread, which `asyncio.Lock` does not cover: shared state needs `async def` handlers.
