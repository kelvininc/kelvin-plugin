# Control changes (Python)

The page is [../control-changes.md](../control-changes.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from __future__ import annotations

from datetime import timedelta

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, ControlAck, ControlChange, ControlChangeStatus, StateEnum

app = KelvinApp()
_open: set[str] = set()  # assets with a pressure excursion already acted on: one output per excursion
_status: dict[str, StateEnum] = {}  # datastream KRN -> last reported state of a control change the app sent


@app.on_control_change  # INPUT: a plain value on a control_changes.inputs datastream
async def on_control_change(msg: AssetDataMessage) -> None:
    params, value = app.assets[msg.resource.asset].parameters, float(msg.payload)
    low, high = float(params.get("min_setpoint", 0.0)), float(params.get("max_setpoint", 100.0))
    if not low <= value <= high:
        reason = f"{value} outside [{low}, {high}]"
        logger.warning("control change rejected", resource=str(msg.resource), reason=reason, change=msg.trace_id)
        await app.publish(ControlAck.of(msg, StateEnum.rejected, message=reason))  # carries the change id
        return
    # Write the setpoint to the equipment here (PLC, Modbus, API); publish StateEnum.failed when it raises.
    logger.info("control change applied", resource=str(msg.resource), value=value, change=msg.trace_id)
    await app.publish(ControlAck.of(msg, StateEnum.applied, message="applied"))


@app.stream(inputs=["pressure"])  # OUTPUT: standalone control change (default: embed it in a Recommendation)
async def on_pressure(msg: AssetDataMessage) -> None:
    asset, params = msg.resource.asset, app.assets[msg.resource.asset].parameters
    if float(msg.payload) <= float(params.get("max_pressure", 50.0)):
        _open.discard(asset)  # back in band: the next excursion may act again
        return
    if asset in _open:
        return  # the stream fires on every sample: one control change per excursion
    _open.add(asset)
    cc = ControlChange(
        resource=KRNAssetDataStream(asset, "pump_speed_setpoint"),  # declared under control_changes.outputs
        payload=float(params.get("safe_pump_speed", 800.0)),
        expiration_date=timedelta(minutes=10),  # from now; standalone needs expiration_date or expiration_delta
        retries=3,
        retry_interval=60,  # seconds between retries
    )
    msg_out = cc.to_message()  # every to_message() call mints a new id: read it here and publish this object
    logger.warning("pressure above limit, setpoint sent", asset=asset, control_change_id=str(msg_out.id))
    await app.publish(msg_out)


@app.on_control_status  # progress of control changes this app sent: ready, sent, processed, applied, failed, rejected
async def on_control_status(status: ControlChangeStatus) -> None:
    _status[str(status.resource)] = status.payload.state  # also payload.message, payload.control_change_id


if __name__ == "__main__":
    app.run()
```
`from_value` records the stream's value when the change was created ("from 750 to 800" in the UI). Pass it only when the app reads the commanded stream back (declared under `data_streams.inputs` as well); never invent it:
```python
from kelvin.message import AssetDataMessage, ValuePoint

_last_speed: dict[str, ValuePoint] = {}  # asset -> latest reading of the commanded stream


@app.stream(inputs=["pump_speed_setpoint"])  # data_streams.inputs + control_changes.outputs
async def remember_speed(msg: AssetDataMessage) -> None:
    _last_speed[msg.resource.asset] = ValuePoint(value=msg.payload, timestamp=msg.timestamp)


# ... then ControlChange(..., from_value=_last_speed.get(asset))  # None until a reading arrives: omitted
```
Test: publish `Number(resource=KRNAssetDataStream("pump-01", "pump_speed_setpoint"), payload=750.0)` first, then the pressure excursion, and assert `ccs[0].payload.from_value.value == 750.0` on the `ControlChangeMsg`.

## Configuration and parameters
- `min_setpoint` / `max_setpoint` bound the commands the app accepts on `valve_setpoint`; `max_pressure` and `safe_pump_speed` drive the standalone change. All are per asset, read with `app.assets[asset].parameters.get(name, default)` on every message, so an operator edit (a new runtime manifest, `on_asset_change`) applies to the next command or sample. A control change already sent keeps its payload: nothing re-issues it.
- Expiry and retries are constants in the code; make them parameters when the request wants them tunable ([parameters.md](../parameters.md)).

## Test
```python
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import ControlChange, ControlChangeAck, ControlChangeMsg, ControlChangeQueueing, ControlChangeStatus, Number, StateEnum
from kelvin.message.base_messages import ControlChangeStatusPayload
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
PARAMS = {"min_setpoint": 0.0, "max_setpoint": 100.0, "max_pressure": 50.0, "safe_pump_speed": 800.0}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_open", set())  # fresh module state per test
    monkeypatch.setattr(main, "_status", {})


def _harness() -> KelvinAppTest:
    # from_app_yaml registers control_changes.inputs as input_cc and .outputs as output_cc
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-01", parameters=PARAMS).build()
    return KelvinAppTest(app, manifest=manifest)


@pytest.mark.asyncio
@pytest.mark.parametrize(("value", "state"), [(55.0, "applied"), (100.0, "applied"), (150.0, "rejected")])
async def test_on_control_change_acks(value: float, state: str) -> None:
    change = uuid4()  # the platform sends the control change id as the setpoint's trace_id
    async with _harness() as harness:
        # A control change ARRIVES as a primitive on the CC datastream, not as the ControlChange builder.
        resource = KRNAssetDataStream("pump-01", "valve_setpoint")
        await harness.publish(Number(resource=resource, payload=value, trace_id=str(change)))
        await harness.run_until_idle()
    acks = [o for o in harness.outputs if isinstance(o, ControlChangeAck)]  # ControlAck -> ControlChangeAck
    assert [(a.payload.state, a.payload.control_change_id) for a in acks] == [(state, change)]


@pytest.mark.asyncio
async def test_on_pressure_publishes_one_control_change_per_excursion() -> None:
    async with _harness() as harness:
        for pressure in (60.0, 65.0, 50.0, 60.0):  # at the limit is in band
            await harness.publish(Number(resource=KRNAssetDataStream("pump-01", "pressure"), payload=pressure))
        await harness.run_until_idle()
    ccs = [o for o in harness.outputs if isinstance(o, ControlChangeMsg)]
    assert len(ccs) == 2 and str(ccs[0].resource) == "krn:ad:pump-01/pump_speed_setpoint"
    assert ccs[0].payload.payload == 800.0 and ccs[0].payload.retries == 3 and ccs[0].payload.timeout == 60
    assert ccs[0].payload.expiration_date is not None  # absolute on the wire; no expiration_delta field standalone


@pytest.mark.asyncio
async def test_on_control_status_records_state() -> None:
    async with _harness() as harness:
        resource = KRNAssetDataStream("pump-01", "pump_speed_setpoint")
        await harness.publish(ControlChangeStatus(resource=resource, payload=ControlChangeStatusPayload(state="applied")))
        await harness.run_until_idle()
    assert main._status["krn:ad:pump-01/pump_speed_setpoint"] == StateEnum.applied


def test_from_message_restores_queueing_not_the_delta() -> None:
    cc = ControlChange(resource=KRNAssetDataStream("pump-01", "pump_speed_setpoint"), payload=800.0, retry_interval=60,
                       expiration_delta=timedelta(minutes=10), queueing=ControlChangeQueueing.NEXT)
    msg = cc.to_message()  # or a ControlChangeMsg taken from harness.outputs
    back = ControlChange.from_message(msg)
    assert back.queueing == ControlChangeQueueing.NEXT and msg.payload.queueing.mode == "next"
    assert back.retry_interval == 60 and back.control_change_id == msg.id
    assert back.expiration_delta is None and back.expiration_date == msg.payload.expiration_date  # delta is gone
```

## Rules
- **Standalone wire shape.** `expiration_date` (absolute, or `timedelta` from now) and `expiration_delta` both resolve to the absolute `expiration_date` at build time, so `expiration_delta=timedelta(minutes=10)` and `expiration_date=timedelta(minutes=10)` send the same message; `retry_interval` is sent as `timeout`; `queueing` takes a `ControlChangeQueueing`.
- **Who sees what.** The setpoint reaches `on_control_change` as a plain `Number` / `Boolean` / `String`; its `msg.trace_id` (a `str`) is the control change id: log it; on a sample that is not a control change it is `None`. The sender's statuses reach `on_control_status` as `ControlChangeStatus` (`payload.control_change_id` is the `msg.id` of the change it sent). Acknowledge with `ControlAck.of(msg, state, message=None, before=None, after=None, metadata=None)`: it answers on `msg.resource` (`ValueError` off an asset datastream) and sets `control_change_id` from `msg.trace_id` when that is a hyphenated UUID, else leaves it unset. Never `msg.id` (the setpoint's own id) and never a hand-built `ControlChangeAck`; `ControlAck(resource, state, ..., control_change_id=None)` is the form without the setpoint in hand.
- **Status.** `on_control_status` observes, it does not ack; the excursion guard is the `_open` set in the code above.
- **Builder limits:** a standalone `ControlChange` needs exactly one of `expiration_date` / `expiration_delta` (`ValueError`: both at construction, neither at `to_message()`); `expiration_delta` is > 0 (`ValidationError`); `retry_interval` and its deprecated alias `timeout` together raise `ValueError`.
- **Inputs** arrive as `Number` / `Boolean` / `String` messages (`msg.payload` is the setpoint). The SDK routes a message to `on_control_change` by the datastream's way in the runtime manifest (`input_cc`, `input_cc_output`), so tests declare it (`from_app_yaml` does; else `ManifestBuilder.add_control_change_input`). Ack with `applied`, `rejected` or `failed`; `before` / `after` `ValuePoint`s and `metadata` are optional. Never ack a datastream the app receives no control changes on.
- **`from_message`** rebuilds the builder from a `ControlChangeMsg` (a harness output; an app never receives one): `queueing` as the enum, `retry_interval` from `timeout`, `control_change_id` from `msg.id` (so `to_message()` on it keeps the id), `from_value` and `trace_id` as sent. `expiration_delta` is never restored (the wire holds the absolute date only): do not round-trip a builder to get the delta back.
- **`from_value`** is `ValuePoint(value, timestamp, source=None)` (`kelvin.message`; `timestamp` required), sent as `payload.from`, optional standalone and inside a recommendation. Use the last reading of the commanded stream; with none, leave it `None`.
