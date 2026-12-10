# Sustained condition: above a limit for N minutes (Python)

The page is [../sustained-condition.md](../sustained-condition.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
`@app.stream` starts a per-asset excursion at the first reading above the limit (arrival time on `app.clock`) and ends it at the first reading at or below `limit - hysteresis`; `@app.timer` raises the alert once an excursion has lasted the per-asset hold. The timer raises, not the stream: a sensor that reports by exception sends nothing while the value is steady, so a check that runs only on readings could wait hours. One place raises, so an excursion alerts exactly once, stamped at its first reading's timestamp plus the hold (`CHECK_EVERY` delays the publish, never the alert on the chart); the clear is stamped at the reading that ends it.

```python
"""Persistent condition alert SmartApp: the stream records the excursion, the timer raises after the hold."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Boolean, String

app = KelvinApp()
CHECK_EVERY = 10  # seconds between hold checks; fixed at startup, keep it well below the shortest hold


@dataclass
class AssetState:
    started_at: float | None = None  # app.clock.perf_counter() when the excursion's first reading arrived
    started_ts: datetime | None = None  # that reading's own timestamp: the alert is stamped started_ts + hold
    alert: bool | None = None  # last published state; None until this process publishes one


_state: dict[str, AssetState] = {}


async def _publish(asset: str, alert: bool, text: str, ts: datetime) -> None:
    await app.publish(Boolean(resource=KRNAssetDataStream(asset, "temperature_alert"), payload=alert, timestamp=ts))
    await app.publish(String(resource=KRNAssetDataStream(asset, "alert_message"), payload=text, timestamp=ts))


@app.stream(inputs=["temperature"])
async def track_temperature(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    value = float(msg.payload)
    params = app.assets[asset].parameters
    limit = float(params.get("max_temperature", 80.0))
    hysteresis = float(params.get("temperature_hysteresis", 2.0))  # 0 turns it off
    st = _state.setdefault(asset, AssetState())

    # Starts above the limit, lasts until a reading drops to limit - hysteresis or below: noise around the
    # limit neither restarts the hold nor clears a raised alert.
    if value > (limit - hysteresis if st.started_at is not None else limit):
        if st.started_at is None:
            st.started_at, st.started_ts = app.clock.perf_counter(), msg.timestamp
            logger.info("excursion started", asset=asset, value=value, limit=limit)
        return  # check_hold raises once the excursion has lasted the hold
    if st.started_at is not None:
        logger.info("excursion ended", asset=asset, value=value, limit=limit, alerted=bool(st.alert))
    st.started_at = st.started_ts = None
    if st.alert is False:
        return  # already published as normal
    # Clears a raised alert; the first normal reading after a start also publishes the state once,
    # so a flag a previous run left raised does not stay up.
    st.alert = False  # record BEFORE awaiting: check_hold interleaves at every await
    await _publish(asset, False, "temperature normal", msg.timestamp)  # the outputs describe this reading


@app.timer(interval=CHECK_EVERY)
async def check_hold() -> None:
    now = app.clock.perf_counter()
    for asset, st in list(_state.items()):
        info = app.assets.get(asset)
        if info is None or st.alert or st.started_at is None or st.started_ts is None:
            continue  # gone from the manifest, already raised, or no excursion
        hold = float(info.parameters.get("temperature_hold_seconds", 900))  # read per check: edits apply at once
        if now - st.started_at < hold:
            continue
        st.alert = True  # record BEFORE awaiting: one raise per excursion
        limit = float(info.parameters.get("max_temperature", 80.0))
        logger.warning("temperature above limit for the hold", asset=asset, limit=limit, hold=hold)
        # Stamped where the hold elapsed on the readings' clock, whatever CHECK_EVERY is.
        ts = st.started_ts + timedelta(seconds=hold)
        await _publish(asset, True, f"temperature above {limit:.1f} for {hold:.0f} s", ts)


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
The stream handler and the timer read the three parameters with `.parameters.get(name, default)` at each call; `CHECK_EVERY` is fixed at import.

## Test
```python
"""Tests for the sustained-condition SmartApp: virtual time only, the hold is never waited for."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import main
import pytest
from main import CHECK_EVERY, app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Message, Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
HOLD = 900.0  # temperature_hold_seconds in the test manifest
ASSET = "pump-001"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_state", {})  # fresh module state per test; the handlers look the name up each call


def _manifest(*assets: str, **overrides: float) -> ManifestBuilder:
    params = {"max_temperature": 80.0, "temperature_hysteresis": 2.0, "temperature_hold_seconds": HOLD, **overrides}
    builder = ManifestBuilder.from_app_yaml(APP_YAML)
    for asset in assets or (ASSET,):
        builder = builder.add_asset(asset, parameters=params)
    return builder


def _outputs(harness: KelvinAppTest, stream: str, asset: str = ASSET) -> list[Message]:
    return [o for o in harness.outputs if o.resource == KRNAssetDataStream(asset, stream)]  # KRNs compare by value


def _alerts(harness: KelvinAppTest, asset: str = ASSET) -> list[object]:
    return [o.payload for o in _outputs(harness, "temperature_alert", asset)]


async def _publish(harness: KelvinAppTest, value: float, asset: str = ASSET) -> Number:
    msg = Number(resource=KRNAssetDataStream(asset, "temperature"), payload=value)
    await harness.publish(msg)
    await harness.run_until_idle()  # deliver now, so the arrival time is this instant and not the next check
    return msg


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"track_temperature", "check_hold"}


class TestPersistentCondition:
    @pytest.mark.asyncio
    async def test_short_spike_does_not_alert(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(max_temperature=90.0).build()) as harness:
            await _publish(harness, 90.0)  # the limit itself is in band (`>` not `>=`); the first reading publishes normal once
            await _publish(harness, 85.0)  # above the default limit, below this asset's: still normal
            await _publish(harness, 95.0)  # the excursion starts
            await harness.run_until_idle(timeout=HOLD / 2)
            await _publish(harness, 70.0)  # ...and ends before the hold
            await harness.run_until_idle(timeout=2 * HOLD)

        assert _alerts(harness) == [False]

    @pytest.mark.asyncio
    async def test_sustained_excursion_alerts_once_without_new_samples(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            first = await _publish(harness, 95.0)  # the only sample: the timer raises, not the stream
            await harness.run_until_idle(timeout=HOLD - CHECK_EVERY)
            assert _alerts(harness) == []
            await harness.run_until_idle(timeout=CHECK_EVERY)  # the check at exactly HOLD seconds
            assert _alerts(harness) == [True]
            await _publish(harness, 96.0)  # still high: nothing new
            await harness.run_until_idle(timeout=2 * HOLD)

        assert _alerts(harness) == [True]
        (raised,) = _outputs(harness, "temperature_alert")
        assert raised.timestamp == first.timestamp + timedelta(seconds=HOLD)  # where the hold elapsed
        assert [o.payload for o in _outputs(harness, "alert_message")] == ["temperature above 80.0 for 900 s"]

    @pytest.mark.asyncio
    async def test_hysteresis_then_falling_edge_clears_once_and_a_new_excursion_alerts_again(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, 81.0)
            await _publish(harness, 79.0)  # above 80 - 2: the hold keeps running
            await harness.run_until_idle(timeout=HOLD + CHECK_EVERY)
            await _publish(harness, 78.5)  # inside the band: stays raised
            back = await _publish(harness, 77.9)  # below the band: clears
            await _publish(harness, 65.0)  # still normal: nothing new
            await _publish(harness, 95.0)  # a second excursion waits for its own hold
            await harness.run_until_idle(timeout=HOLD + CHECK_EVERY)

        assert _alerts(harness) == [True, False, True]
        assert _outputs(harness, "temperature_alert")[1].timestamp == back.timestamp  # the clear describes the reading that ended it
        assert [o.payload for o in _outputs(harness, "alert_message")][1] == "temperature normal"

    @pytest.mark.asyncio
    async def test_assets_are_independent(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest("pump-001", "pump-002").build()) as harness:
            await _publish(harness, 95.0, "pump-001")
            await harness.run_until_idle(timeout=HOLD / 2)
            await _publish(harness, 95.0, "pump-002")  # starts half a hold later
            await harness.run_until_idle(timeout=HOLD / 2 + CHECK_EVERY)
            assert (_alerts(harness, "pump-001"), _alerts(harness, "pump-002")) == ([True], [])
            await _publish(harness, 70.0, "pump-001")  # clearing one leaves the other's excursion running
            await harness.run_until_idle(timeout=HOLD / 2)

        assert (_alerts(harness, "pump-001"), _alerts(harness, "pump-002")) == ([True, False], [True])

    @pytest.mark.asyncio
    async def test_runtime_parameter_change_applies(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            first = await _publish(harness, 95.0)
            await harness.run_until_idle(timeout=HOLD / 3)
            assert _alerts(harness) == []
            # A second manifest is a runtime parameter update: the operator shortens the hold mid-excursion.
            await harness.publish(_manifest(temperature_hold_seconds=HOLD / 2).build())
            await harness.run_until_idle(timeout=HOLD / 6 + CHECK_EVERY)

        assert _alerts(harness) == [True]
        (raised,) = _outputs(harness, "temperature_alert")
        assert raised.timestamp == first.timestamp + timedelta(seconds=HOLD / 2)
```

## Rules
- The excursion starts above the limit (`>`, the limit itself is in band) and ends at or below `limit - hysteresis`; a hysteresis of 0 means any reading at or below the limit restarts the hold. For a low limit flip `>` to `<` and the band to `limit + hysteresis`. `CHECK_EVERY` (10 s) stays well below the shortest hold.
- The first normal reading after a start publishes `False` once, which clears a flag a previous run left raised. State is per process: an excursion running across a restart waits a full hold again. Record state before awaiting (`st.alert = ...` before `_publish`): the stream handler and the timer interleave at every `await`.
- Tests: `run_until_idle(timeout=...)` moves virtual time; the hold is never waited for. A second manifest is a runtime parameter update.
- A work order or ticket on the alert is a `CustomAction` published where `check_hold` publishes `True` ([custom-actions.md](../custom-actions.md)); a setpoint is a `Recommendation` ([recommendations.md](../recommendations.md)). For a hold over several inputs, keep the publish guard's per-asset input cache and add `started_at` to its state ([publish-guard.md](../publish-guard.md)).
