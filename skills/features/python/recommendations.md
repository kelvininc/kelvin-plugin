# Recommendations (Python)

The page is [../recommendations.md](../recommendations.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from kelvin.application import KelvinApp
from kelvin.krn import KRNAsset, KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, ControlChange, ControlChangeStatus, Recommendation, StateEnum
from kelvin.message.evidences import Markdown

app = KelvinApp()
_open: dict[str, UUID] = {}  # asset -> id of its open recommendation: one output per excursion
_status: dict[str, StateEnum] = {}  # setpoint datastream KRN -> last state the platform reported for it


@app.stream(inputs=["motor_speed"])
async def check_speed(msg: AssetDataMessage) -> None:
    asset, speed = msg.resource.asset, float(msg.payload)
    params = app.assets[asset].parameters  # per asset, current at every message
    max_speed = float(params.get("max_speed", 1800.0))
    target = float(params.get("target_speed", 1500.0))
    if speed <= max_speed:
        _open.pop(asset, None)  # back in band: the next excursion may recommend again
        return
    if asset in _open:
        return  # this excursion has its recommendation; nothing withdraws it, it lapses or is answered

    rec = Recommendation(
        resource=KRNAsset(asset),  # the asset, never a datastream
        type="speed_reduction",  # as declared under recommendations.outputs
        description=f"Motor speed {speed:.0f} rpm exceeds {max_speed:.0f} rpm; reduce the setpoint to {target:.0f} rpm.",
        expiration_date=timedelta(hours=1),  # from now: unanswered, the recommendation lapses
        confidence=3,  # optional, 1 (low) to 4 (high)
        control_changes=[
            ControlChange(
                resource=KRNAssetDataStream(asset, "speed_setpoint"),  # under control_changes.outputs
                payload=target,
                expiration_delta=timedelta(minutes=10),  # counted from acceptance, not from now
                retries=3,
                retry_interval=60,  # seconds between retries
            )
        ],
        evidences=[Markdown(title="Why", markdown=f"Observed **{speed:.0f} rpm**, limit **{max_speed:.0f} rpm**.")],
        metadata={"observed_speed": speed},  # free dict, stored with the recommendation
        auto_accepted=bool(params.get("closed_loop", False)),  # the app's own switch; False when the request is silent
    )
    msg_out = rec.to_message()  # every to_message() call mints a new id: read it here and publish this object
    _open[asset] = msg_out.id
    logger.warning("speed above limit, recommendation sent", asset=asset, speed=speed, recommendation_id=str(msg_out.id))
    await app.publish(msg_out)


@app.on_control_status  # progress of a control change the platform runs for this app
async def on_control_status(status: ControlChangeStatus) -> None:
    _status[str(status.resource)] = status.payload.state  # ready, sent, processed, applied, failed, rejected
    logger.info("control change status", resource=str(status.resource), state=status.payload.state.value)


if __name__ == "__main__":
    app.run()
```

The `Recommendation` builder (`kelvin.message`) and where each field lands on the wire:

| Field | Type | Wire (`msg.payload...`) | Notes |
| --- | --- | --- | --- |
| `resource` | `KRNAsset` | `resource` (and the envelope `msg.resource`) | required; the datastream KRN goes on the embedded control change |
| `type` | `str` | `type` | required; declared under `recommendations.outputs` |
| `expiration_date` | `datetime` or `timedelta` | `expiration_date`, absolute UTC | a `timedelta` counts from the wall clock at `to_message()`; `None` is allowed when every embedded control change has its own expiration |
| `description` | `str` | `description` | what the operator reads: observed value, limit, proposed value |
| `confidence` | `int` 1 to 4 | `confidence` | `ValidationError` at construction outside the range |
| `control_changes` | `list[ControlChange]` | `actions.control_changes[]` | `expiration_delta` as float seconds, `retries` as `retry`, `retry_interval` as `timeout`; `control_change_id`, `trace_id`, `from_value` (as `from`), `queueing` pass through when set |
| `actions` | `list[CustomAction]` | `actions.custom_actions[]` | `expiration_date` required and always absolute: a `timedelta` resolves from now at build time, not from acceptance; `custom_action_id`, `trace_id` pass through when set |
| `evidences` | `list[Evidence]` | `evidences[]` as `{type, payload}` | [evidences.md](../evidences.md) |
| `metadata` | `dict` | `metadata` | free JSON; the API can replace it later (`update_recommendation_metadata`) |
| `auto_accepted` | `bool` | `state: "auto_accepted"`, else no `state` | set by the app, from its own parameter; the platform is expected to own closed loop later |
| `custom_identifier` | `str` | `custom_identifier` | the app's own key (an external ticket id, an episode key) |
| `trace_id` | `str` | `trace_id` and the envelope `msg.trace_id` | correlation across the actions and their reports |

A work order inside the recommendation (declared as the note under app.yaml says):
```python
from datetime import timedelta

from kelvin.krn import KRNAsset
from kelvin.message import CustomAction, Recommendation

Recommendation(
    resource=KRNAsset("motor-01"),
    type="inspection",
    expiration_date=timedelta(days=1),
    actions=[
        CustomAction(
            resource=KRNAsset("motor-01"),
            type="work_order",  # under custom_actions.outputs
            title="Inspect motor-01",
            expiration_date=timedelta(days=7),  # required; absolute on the wire
            payload={"priority": "high", "equipment_id": "motor-01"},  # satisfies ui_schemas/work_order.json
            trace_id="motor-01/2026-10-08",  # comes back on the report: the correlation key (custom-actions.md)
        )
    ],
)
```

## Configuration and parameters
- `max_speed`, `target_speed`, `closed_loop` are read with `app.assets[asset].parameters.get(name, default)` at every message. An operator edit replaces `app.assets` and fires `on_asset_change`; the next sample uses the new value.
- `closed_loop` sets `auto_accepted` on the builder; expiry, retries and confidence are constants in the code above ([parameters.md](../parameters.md) to make one tunable).

## Test
```python
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAsset, KRNAssetDataStream
from kelvin.message import ControlChange, ControlChangeStatus, CustomAction, Number, Recommendation, RecommendationMsg, StateEnum
from kelvin.message.base_messages import ControlChangeStatusPayload
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
PARAMS = {"max_speed": 1800.0, "target_speed": 1500.0}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_open", {})  # fresh module state per test
    monkeypatch.setattr(main, "_status", {})


def _manifest(closed_loop: bool = False) -> ManifestBuilder:
    # from_app_yaml reads the IO, not defaults.parameters: give each asset its values
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("motor-01", parameters={**PARAMS, "closed_loop": closed_loop})


async def _run(harness: KelvinAppTest, *speeds: float) -> list[RecommendationMsg]:
    for speed in speeds:
        await harness.publish(Number(resource=KRNAssetDataStream("motor-01", "motor_speed"), payload=speed))
    await harness.run_until_idle()
    return [o for o in harness.outputs if isinstance(o, RecommendationMsg)]


@pytest.mark.asyncio
async def test_recommends_once_per_excursion() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        recs = await _run(harness, 1900.0, 1950.0, 1800.0, 1900.0)  # at the limit is in band
    assert len(recs) == 2
    payload = recs[0].payload
    assert recs[0].resource == KRNAsset("motor-01") and payload.type == "speed_reduction"
    assert payload.state is None  # auto_accepted=False is "no state", not False
    assert payload.confidence == 3 and payload.metadata == {"observed_speed": 1900.0}
    assert main._open["motor-01"] == recs[1].id  # the id read before publishing is the one on the wire
    cc = payload.actions.control_changes[0]  # wire shape: nested under actions
    assert str(cc.resource) == "krn:ad:motor-01/speed_setpoint" and cc.payload == 1500.0
    assert cc.expiration_delta == 600.0 and cc.expiration_date is None  # float seconds, not a timedelta
    assert cc.retries == 3 and cc.timeout == 60  # the builder's retry_interval lands under timeout
    assert [e.type for e in payload.evidences] == ["markdown"]


@pytest.mark.asyncio
async def test_closed_loop_auto_accepts() -> None:
    async with KelvinAppTest(app, manifest=_manifest(closed_loop=True).build()) as harness:
        recs = await _run(harness, 1900.0)
    assert recs[0].payload.state == "auto_accepted"


@pytest.mark.asyncio
async def test_control_status_is_recorded() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        resource = KRNAssetDataStream("motor-01", "speed_setpoint")
        await harness.publish(ControlChangeStatus(resource=resource, payload=ControlChangeStatusPayload(state="applied")))
        await harness.run_until_idle()
    assert main._status["krn:ad:motor-01/speed_setpoint"] == StateEnum.applied


def test_wire_shape_of_the_other_fields() -> None:
    """No harness needed: the builder re-nests its fields, so assert the wire shape, not the kwargs."""
    setpoint = KRNAssetDataStream("motor-01", "speed_setpoint")
    rec = Recommendation(
        resource=KRNAsset("motor-01"),
        type="speed_reduction",
        expiration_date=timedelta(hours=1),
        custom_identifier="motor-01/2026-10-08",
        trace_id="trace-1",
        control_changes=[ControlChange(resource=setpoint, payload=1500.0)],  # no expiration of its own
        actions=[CustomAction(resource=KRNAsset("motor-01"), type="work_order", title="Inspect", expiration_date=timedelta(days=1))],
    )
    msg = rec.to_message()
    assert msg.trace_id == "trace-1" and msg.payload.trace_id == "trace-1"
    assert msg.payload.custom_identifier == "motor-01/2026-10-08" and isinstance(msg.payload.expiration_date, datetime)
    cc = msg.payload.actions.control_changes[0]
    assert cc.expiration_date == msg.payload.expiration_date and cc.expiration_delta is None  # inherited
    ca = msg.payload.actions.custom_actions[0]
    assert ca.type == "work_order" and ca.payload == {} and isinstance(ca.expiration_date, datetime)
    with pytest.raises(ValueError):  # a control change with no expiration and nothing to inherit
        Recommendation(resource=KRNAsset("motor-01"), type="speed_reduction", control_changes=[ControlChange(resource=setpoint, payload=1.0)]).to_message()
    with pytest.raises(ValueError):  # confidence outside 1..4 (pydantic ValidationError)
        Recommendation(resource=KRNAsset("motor-01"), type="speed_reduction", confidence=5)
```
The message as encoded (`msg.encode()`), abridged:
```text
{"type": "recommendation", "resource": "krn:asset:motor-01", "id": "<uuid>", "trace_id": "trace-1", "timestamp": "...Z",
 "payload": {"resource": "krn:asset:motor-01", "type": "speed_reduction", "description": "...", "confidence": 3,
   "expiration_date": "2026-10-08T20:59:49.853137Z", "state": "auto_accepted",        <- "state" absent when not auto-accepted
   "actions": {"control_changes": [{"resource": "krn:ad:motor-01/speed_setpoint", "payload": 1500.0,
                                    "expiration_delta": 600.0, "retry": 3, "timeout": 60}],
               "custom_actions": [{"type": "work_order", "resource": "krn:asset:motor-01", "title": "Inspect motor-01",
                                   "expiration_date": "2026-10-15T19:59:49.853137Z", "payload": {"priority": "high"},
                                   "trace_id": "motor-01/2026-10-08"}]},
   "evidences": [{"type": "markdown", "payload": {"title": "Why", "markdown": "..."}}],
   "metadata": {"observed_speed": 1900.0}, "custom_identifier": "motor-01/2026-10-08", "trace_id": "trace-1"}}
```

## Rules
- **Expiration.** `expiration_delta` or `expiration_date` on the embedded `ControlChange`; with neither and nothing to inherit, `to_message()` raises `ValueError`.
- **What comes back.** `@app.on_control_status` receives the `ControlChangeStatus` messages, `@app.on_custom_action_report` one `CustomActionReport` per action; the recommendation's state is `app.api.recommendation.get_recommendation`.
- **Relative setpoints.** Keep the last setpoint per asset in an `@app.stream` handler on the setpoint stream.
- **Ids.** The builder carries no id: every `to_message()` mints one, and `app.publish(rec)` builds a message the app never sees. When the id matters (correlation, logs), call `to_message()` once and publish that object. Embedded control changes and custom actions keep a `control_change_id` / `custom_action_id` and a `trace_id` only when the app sets them; the recommendation's own `trace_id` is on the envelope and in the payload.
