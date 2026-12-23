# App IO: data stream inputs and outputs (Python)

The page is [../app-io.md](../app-io.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Boolean, Message, String
from kelvin.message.msg_type import KMessageTypeData

app = KelvinApp()
MAX_TEMPERATURE = 80.0  # per asset and operator-tunable: a parameter (parameters.md)
ALERT_EVENT_ICD = "alert_event.v1"  # the schema of the alert_event object: the platform drops an object without one
_last_state: dict[str, bool] = {}  # one output per decision, not per sample


@app.stream(inputs=["temperature"])  # assets=["pump-001"] restricts the handler; default: every asset
async def check_temperature(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset  # always in app.assets
    value = float(msg.payload)  # number payloads arrive as int or float
    in_alert = value > MAX_TEMPERATURE
    if _last_state.get(asset) == in_alert:
        return
    _last_state[asset] = in_alert
    logger.info("temperature checked", asset=asset, value=value, alert=in_alert)
    await app.publish(Boolean(resource=KRNAssetDataStream(asset, "temperature_alert"), payload=in_alert))
    text = f"temperature {value:.1f} above {MAX_TEMPERATURE:.1f}" if in_alert else "temperature back to normal"
    await app.publish(String(resource=KRNAssetDataStream(asset, "alert_message"), payload=text))
    event = {"temperature": value, "limit": MAX_TEMPERATURE, "alert": in_alert}
    await app.publish(Message(type=KMessageTypeData(primitive="object", icd=ALERT_EVENT_ICD), resource=KRNAssetDataStream(asset, "alert_event"), payload=event))


if __name__ == "__main__":
    app.run()
```
`Number`, `String` and `Boolean` are the primitive message classes: `Number(resource=KRNAssetDataStream(asset, "score"), payload=0.5)`.

Variants in the same `main.py`: a task that consumes through a filter, `on_connect`, and a derived value from the last N readings (a per-asset `deque`, no pandas; time-based windows are [windows.md](../windows.md)).
```python main.py
from collections import deque

from kelvin.application import filters
from kelvin.message import Number

_seen: list[str] = []
_history: dict[str, deque[float]] = {}  # asset -> the last N readings


@app.task
async def every_temperature() -> None:  # the filter queue is created inside the task that iterates it
    async for msg in app.stream_filter(filters.input_equals("temperature")):
        _seen.append(msg.resource.asset)


@app.on_connect
async def on_connect() -> None:  # app.assets, app.inputs and app.outputs are loaded by now
    inputs = {io.name: io.type.primitive.name for io in app.inputs}  # AppIO: .name, .type; no .data_type
    logger.info("connected", assets=sorted(app.assets), inputs=inputs)


@app.stream(inputs=["flow_rate"])
async def average_flow(msg: AssetDataMessage) -> None:
    """Rolling average of the last N readings; N is read per message so an operator edit applies at once."""
    asset = msg.resource.asset
    points = max(1, int(app.app_configuration.get("window_points", 5)))
    history = _history.get(asset)
    if history is None or history.maxlen != points:
        history = deque(history or [], maxlen=points)
        _history[asset] = history
    history.append(float(msg.payload))
    avg = sum(history) / len(history)  # or min, max, slope, std of `history`
    await app.publish(Number(resource=KRNAssetDataStream(asset, "flow_rate_avg"), payload=avg, timestamp=msg.timestamp))
```

Callbacks: `@app.on_x` or `app.on_x = fn`, one function per slot (a later registration replaces the earlier), sync or async.

| Callback | Receives | Fires | Page |
| --- | --- | --- | --- |
| `on_connect` | nothing | once, after the first manifest, before streams, timers and tasks start | [configuration.md](../configuration.md) |
| `on_disconnect` | nothing | on shutdown, after tasks are cancelled | [health-ha.md](../health-ha.md) |
| `on_message` | `Message` (raw) | every message except the runtime manifest, before `on_asset_input` | this page |
| `on_asset_input` | `AssetDataMessage` | every data message of every asset, except control changes | this page |
| `on_control_change` | `AssetDataMessage` | data on a `control_changes` input (`app.msg_is_control_change(msg)`) | [control-changes.md](../control-changes.md) |
| `on_control_status` | `ControlChangeStatus` | progress of a control change this app sent | [control-changes.md](../control-changes.md) |
| `on_custom_action` | `CustomAction` | an action for this app to execute (`custom_actions.inputs`) | [custom-actions.md](../custom-actions.md) |
| `on_custom_action_report` | `CustomActionReport` | terminal state of an action this app created | [custom-actions.md](../custom-actions.md) |
| `on_insight` | `Insight` | an insight delivered to the app (`data_tags.inputs`); `on_data_tag` is its deprecated alias | [insights.md](../insights.md) |
| `on_asset_change` | `new: AssetInfo \| None, old: AssetInfo \| None` | every asset of each later runtime manifest, never the first | [asset-properties.md](../asset-properties.md) |
| `on_app_configuration` | `dict` | the configuration changed, never the first | [configuration.md](../configuration.md) |

Filters for `app.stream_filter(...)` (`from kelvin.application import filters`): `input_equals(name or [names])`, `asset_equals(...)`, `resource_equals(krn or [krns])`, `is_asset_data_message`, `is_data_message`, `is_control_status_message`, `is_custom_action`, `is_custom_action_report`, `is_insight` (`is_data_tag` deprecated), `is_data_quality_message` (one kind: `is_asset_data_quality_message`, `is_asset_data_stream_quality_message`). No combinator: `lambda m: filters.asset_equals("pump-001")(m) and filters.input_equals("temperature")(m)`.

## Configuration and parameters
- A limit the operator tunes per asset is a parameter read per message with `.parameters.get(name, default)` ([parameters.md](../parameters.md)); `MAX_TEMPERATURE` above is the constant to replace.
- `window_points` is app configuration: read per message through `app.app_configuration.get`, so an edit (with `flags.enable_runtime_update.configuration: true`) applies to the next message; a copy kept in module state needs `on_app_configuration` ([configuration.md](../configuration.md)).

## Test
```python
from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Boolean, Number, String
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_last_state", {})
    monkeypatch.setattr(main, "_seen", [])
    monkeypatch.setattr(main, "_history", {})


def _stream(harness: KelvinAppTest, name: str) -> list[object]:
    return [o.payload for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == name]


@pytest.mark.asyncio
async def test_above_limit_publishes_alert_once() -> None:
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001").build()
    async with KelvinAppTest(app, manifest=manifest) as harness:
        for value in (95.0, 96.0):
            await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=value))
        await harness.run_until_idle()

    alerts = [o for o in harness.outputs if isinstance(o, Boolean)]
    assert [o.payload for o in alerts] == [True]
    assert alerts[0].resource == KRNAssetDataStream("pump-001", "temperature_alert")
    assert [o.payload for o in harness.outputs if isinstance(o, String)] == ["temperature 95.0 above 80.0"]
    (event,) = [o for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "alert_event"]
    assert str(event.type) == "data;icd=alert_event.v1"  # the ICD: without it the platform drops the object
    assert event.payload == {"temperature": 95.0, "limit": 80.0, "alert": True}


@pytest.mark.asyncio
async def test_stream_filter_sees_every_asset() -> None:
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001").add_asset("pump-002").build()
    async with KelvinAppTest(app, manifest=manifest) as harness:
        for asset in ("pump-001", "pump-002"):
            await harness.publish(Number(resource=KRNAssetDataStream(asset, "temperature"), payload=20.0))
        await harness.run_until_idle()
        assert {io.name: io.type.primitive.name for io in app.inputs} == {"temperature": "number", "flow_rate": "number"}

    assert main._seen == ["pump-001", "pump-002"]


@pytest.mark.asyncio
async def test_rolling_average_over_the_last_n_points() -> None:
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).set_configuration({"window_points": 3}).add_asset("pump-001")
    async with KelvinAppTest(app, manifest=manifest.build()) as harness:
        for value in (10.0, 20.0, 30.0, 40.0):
            await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "flow_rate"), payload=value))
        await harness.run_until_idle()

    assert _stream(harness, "flow_rate_avg") == [10.0, 15.0, 20.0, 30.0]  # 10 | 15 | 20 | (20+30+40)/3


@pytest.mark.asyncio
async def test_rolling_average_keeps_assets_apart() -> None:
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).set_configuration({"window_points": 2}).add_asset("pump-001").add_asset("pump-002")
    async with KelvinAppTest(app, manifest=manifest.build()) as harness:
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "flow_rate"), payload=100.0))
        await harness.publish(Number(resource=KRNAssetDataStream("pump-002", "flow_rate"), payload=1.0))
        await harness.run_until_idle()

    by_asset = {o.resource.asset: o.payload for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "flow_rate_avg"}
    assert by_asset == {"pump-001": 100.0, "pump-002": 1.0}
```

## Rules
- Every `KRNAssetDataStream(asset, "<name>")` the code publishes to and every name in `@app.stream(inputs=[...])` is an `app.yaml` name ([../app-io.md](../app-io.md#rules)): the harness warns (`UndeclaredOutputWarning`, in pytest's warnings summary) when a test publishes on an undeclared one and says nothing about an undeclared input; nothing checks either at run time.
- Payloads are strict: `Number` takes a finite int or float (no NaN/inf), `String` a str, `Boolean` a bool; `Boolean(payload=1)` raises `ValidationError` before publishing. Cast first.
- An `object` stream has no primitive class: publish `Message(type=KMessageTypeData(primitive="object", icd=ALERT_EVENT_ICD), resource=KRNAssetDataStream(asset, name), payload={...})` (`from kelvin.message import Message`, `from kelvin.message.msg_type import KMessageTypeData`), always with `icd`, the payload's schema ([../app-io.md](../app-io.md#rules)): without it the SDK sends `data;icd=None`. It arrives as a `Message` whose `payload` is the dict and `type.icd` the schema. The same `Message(type=..., payload=...)` form echoes any input with its own `msg.type`.
- Each `@app.stream` handler has its own queue and takes its messages in arrival order, one at a time; different handlers, timers and tasks interleave at every `await` ([publish-guard.md](../publish-guard.md) for shared state). Register handlers at import time: `app.stream` raises `RuntimeError` once connected.
- Callbacks run inside the read loop, before the message reaches any `@app.stream` queue: a slow callback delays every handler. The message still reaches the streams when the callback raises.
- `@app.stream` resolves its asset list at connect: an asset added by a later runtime manifest gets no delivery until restart; `stream_filter(filters.input_equals(...))` does see it.
- `app.publish` returns `False` when the stream is down (no exception).
- `app.is_connected` is safe any time. `app.inputs` / `app.outputs` are `AppIO` with `.name` and `.type` (`.type.primitive.name` is `"number"`, ...); their `.unit` is always `None`, the unit is on `app.assets[asset].datastreams[name].datastream.unit`.
- A raw `app.filter(...)` queue is joined by `wait_for_processing()` (and the harness `run_until_idle()`) only if its consumer calls `queue.task_done()` after each item; prefer `stream_filter`.
