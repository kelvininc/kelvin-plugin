# Importer IO (dynamic IO) (Python)

The page is [../importer-io.md](../importer-io.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
An importer owns its loop after `await app.connect()` (never `app.run()`, never `@app.stream`): poll, publish to the streams the operator mapped, sleep.

```python
"""REST polling importer. Shape: manual loop -> poll -> publish to the streams the operator mapped."""

import asyncio

import httpx

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import KMessageTypeData, Message

app = KelvinApp()
_unmapped_reported: set[tuple[str, str]] = set()  # routes are rebuilt every poll; warn once per stream


def mapped_streams() -> list[tuple[str, str, dict[str, object]]]:  # valid only after connect
    out: list[tuple[str, str, dict[str, object]]] = []
    for asset_name, info in app.assets.items():
        for stream_name, ds in info.datastreams.items():  # ds: ResourceDatastream
            cfg = ds.configuration or {}  # io_default.json as filled by the operator
            if cfg.get("path") and cfg.get("field"):
                out.append((asset_name, stream_name, cfg))
            elif (asset_name, stream_name) not in _unmapped_reported:
                _unmapped_reported.add((asset_name, stream_name))
                logger.warning("stream not mapped", asset=asset_name, stream=stream_name)
    return out


async def poll_once(client: httpx.AsyncClient, base_url: str) -> int:
    published = 0
    for asset, stream, cfg in mapped_streams():
        try:
            response = await client.get(base_url.rstrip("/") + str(cfg["path"]))
            response.raise_for_status()
            raw = response.json()[str(cfg["field"])]
        except Exception as exc:  # HTTP error, bad JSON, missing field, a bad base_url (httpx.InvalidURL)
            logger.warning("poll failed", asset=asset, stream=stream, error=str(exc))
            continue
        primitive = str(cfg.get("primitive", "number"))  # must match the mapped stream's data type
        payload: object = float(raw) if primitive == "number" else str(raw).lower() in ("true", "1") if primitive == "boolean" else str(raw)
        await app.publish(Message(type=KMessageTypeData(primitive=primitive), resource=KRNAssetDataStream(asset, stream), payload=payload))
        published += 1
    return published


async def main() -> None:
    await app.connect()  # the importer owns the loop (connect, never run); no @app.stream either
    while True:
        config = app.app_configuration  # re-read each cycle so runtime updates apply
        async with httpx.AsyncClient(timeout=float(config.get("request_timeout_seconds", 10))) as client:
            logger.info("poll cycle done", published=await poll_once(client, str(config.get("base_url", ""))))
        await asyncio.sleep(int(config.get("poll_interval_seconds", 30)))


if __name__ == "__main__":
    asyncio.run(main())
```

Control changes on an importer: `control: true` on the profile, the callback registered before `await app.connect()`; the mapped stream's `configuration` says where to write.
```python
from kelvin.message import AssetDataMessage, ControlAck, StateEnum

@app.on_control_change
async def on_control_change(msg: AssetDataMessage) -> None:
    target = app.assets[msg.resource.asset].datastreams[msg.resource.data_stream].configuration
    logger.info("write to external system", target=target, value=msg.payload)  # the external write goes here
    await app.publish(ControlAck.of(msg, StateEnum.applied))  # carries the change id (msg.trace_id)
```
Custom actions on an importer use the top-level `custom_actions:` block and `@app.on_custom_action` exactly as on a SmartApp ([custom-actions.md](../custom-actions.md)); they are independent of `importer_io[].control`.

### Connectors: MQTT and OPC-UA
Same declaration, loop and test shape as REST; only these differ. With JSON payloads add `object` to `importer_io[].data_types` and to the `primitive` enum, and publish the parsed `dict` or `list` with `KMessageTypeData(primitive="object", icd="<its schema name>")` (an object without an ICD is dropped by the platform: [../app-io.md](../app-io.md#rules)).

| | REST (above) | MQTT | OPC-UA |
|---|---|---|---|
| `pyproject.toml` dependency | `"httpx"` | `"aiomqtt>=2.3.0"` | `"asyncua>=1.1.5"` |
| `io_default.json` properties (all required) | `path`, `field`, `primitive` | `topic` (filter, `+`/`#` allowed), `primitive` | `node_id` (`ns=2;s=Machine.Temperature`), `primitive` |
| `defaults.configuration` keys (and `configuration.json`) | `base_url`, `poll_interval_seconds`, `request_timeout_seconds` | `mqtt: {host, port, client_id}`, `reconnect_interval` | `opcua: {url}` (plus security mode, certificates, user), `poll_interval` |
| Routing | endpoint path, one GET per path | `msg.topic.matches(filter)` per message (aiomqtt's wildcard matcher, never hand-rolled) | `client.get_node(node_id).read_value()` per cycle, one session kept open |
| Caught in the loop | `httpx.HTTPError`, `OSError` | `aiomqtt.MqttError`, `OSError` | `UaError` (`asyncua.ua.uaerrors`; a `RuntimeError`, not an `OSError`), `OSError`, `asyncio.TimeoutError` |

Both build a routing map from the io form (`build_map`: the same walk as `mapped_streams()` keyed by `topic` or `node_id`; one key mapped on several assets feeds each of them). MQTT builds it per connection, so a remap applies at the next reconnect; OPC-UA re-reads it every poll cycle. A payload that does not parse for its primitive (text on a number stream) is logged and skipped, the message or node is not; a bad node id (`UaError`) skips that node and keeps the session.
```python
"""MQTT importer: subscribe to the mapped topic filters, route each message, publish."""

import asyncio
import json
from typing import Any

import aiomqtt

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import KMessageTypeData, Message

app = KelvinApp()
Routes = dict[str, list[tuple[str, str, str]]]  # routing key (topic filter, node id) -> [(asset, stream, primitive)]


def build_map(key: str) -> Routes:  # same walk as mapped_streams() above, keyed by one io-form field
    routes: Routes = {}
    for asset_name, info in app.assets.items():
        for stream_name, ds in info.datastreams.items():
            cfg = ds.configuration or {}
            if not cfg.get(key):
                logger.warning("stream not mapped", asset=asset_name, stream=stream_name)
                continue
            routes.setdefault(str(cfg[key]), []).append((asset_name, stream_name, str(cfg.get("primitive", "number"))))
    return routes


def parse(raw: Any, primitive: str) -> object:
    text = raw.decode("utf-8").strip() if isinstance(raw, (bytes, bytearray)) else str(raw)
    if primitive == "object":
        return json.loads(text)  # JSON payload -> dict for an `object` stream
    if primitive == "number":
        return float(text)
    return text.lower() in ("true", "1", "yes", "on") if primitive == "boolean" else text


async def route(msg: aiomqtt.Message, topic_map: Routes) -> int:
    published = 0
    for topic_filter, targets in topic_map.items():
        if not msg.topic.matches(topic_filter):  # aiomqtt's wildcard matcher (+, #); never hand-rolled
            continue
        for asset, stream, primitive in targets:  # one filter mapped on several assets feeds each of them
            try:
                payload = parse(msg.payload, primitive)
            except (ValueError, UnicodeDecodeError) as exc:
                logger.warning("cannot parse", topic=str(msg.topic), primitive=primitive, error=str(exc))
                continue
            await app.publish(Message(type=KMessageTypeData(primitive=primitive), resource=KRNAssetDataStream(asset, stream), payload=payload))
            published += 1
    return published


async def consume(client: aiomqtt.Client) -> None:
    topic_map = build_map("topic")  # built per connection: a remap applies at the next reconnect
    for topic_filter in topic_map:
        await client.subscribe(topic_filter)
    async for msg in client.messages:
        await route(msg, topic_map)


async def main() -> None:
    await app.connect()
    while True:
        config = app.app_configuration
        mqtt_cfg, wait = config.get("mqtt", {}), int(config.get("reconnect_interval", 5))
        try:
            async with aiomqtt.Client(hostname=str(mqtt_cfg.get("host", "localhost")), port=int(mqtt_cfg.get("port", 1883)), identifier=mqtt_cfg.get("client_id")) as client:
                await consume(client)
        except (aiomqtt.MqttError, OSError) as exc:
            logger.warning("broker connection lost, reconnecting", error=str(exc), wait_seconds=wait)
        await asyncio.sleep(wait)
```
OPC-UA polls instead of subscribing; `app`, `Routes` and `build_map` as in the MQTT block:
```python
import asyncio
import json
from typing import Any

from asyncua import Client
from asyncua.ua.uaerrors import UaError

from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import KMessageTypeData, Message


def normalize(value: Any, primitive: str) -> Any:
    if primitive == "object":  # JSON-safe value for an `object` stream
        return value if isinstance(value, (dict, list)) else json.loads(json.dumps(value, default=str))
    return float(value) if primitive == "number" else bool(value) if primitive == "boolean" else str(value)


async def poll_nodes(client: Client, node_map: Routes) -> int:
    published = 0
    for node_id, targets in node_map.items():
        try:
            raw = await client.get_node(node_id).read_value()
        except UaError as exc:  # bad node id, access denied: skip this node, keep the session
            logger.warning("read failed", node_id=node_id, error=str(exc))
            continue
        for asset, stream, primitive in targets:
            try:
                payload = normalize(raw, primitive)
            except (ValueError, TypeError) as exc:  # e.g. text on a number stream: skip it, keep the importer
                logger.warning("cannot convert", node_id=node_id, primitive=primitive, error=str(exc))
                continue
            await app.publish(Message(type=KMessageTypeData(primitive=primitive), resource=KRNAssetDataStream(asset, stream), payload=payload))
            published += 1
    return published


async def main() -> None:
    await app.connect()
    while True:
        config = app.app_configuration
        wait = int(config.get("poll_interval", 5))
        try:
            async with Client(url=str(config.get("opcua", {}).get("url", ""))) as client:
                while True:  # one session; config and node map re-read every cycle
                    await poll_nodes(client, build_map("node_id"))
                    await asyncio.sleep(int(app.app_configuration.get("poll_interval", 5)))
        except (UaError, OSError, asyncio.TimeoutError) as exc:  # UaError subclasses RuntimeError, not OSError
            logger.warning("OPC-UA session lost, reconnecting", error=str(exc), wait_seconds=wait)
        await asyncio.sleep(wait)
```

## Configuration and parameters
- The io form values of a mapped stream are `app.assets[asset].datastreams[stream].configuration`, read after connect.
- The loop reads `app.app_configuration` at each cycle, never at import.

## Test
The manifest carries what the operator mapped: `add_datastream(name, type, WayEnum.output, configuration={form})` per stream, then the asset. The loop's `asyncio.sleep` is real time, so test the per-cycle function inside the harness and assert on `harness.outputs`.
```python
from pathlib import Path

import httpx
import pytest
from main import app, poll_once

from kelvin.message import WayEnum
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
MAPPING = {"path": "/devices/pump-1", "field": "temp", "primitive": "number"}  # the io form, as the operator filled it


def _manifest() -> ManifestBuilder:  # importers declare no streams: the manifest carries what the operator mapped
    return ManifestBuilder.from_app_yaml(APP_YAML).add_datastream("temperature", "number", WayEnum.output, configuration=MAPPING).add_asset("pump-1")


@pytest.mark.asyncio
async def test_publishes_mapped_field() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/devices/pump-1"
        return httpx.Response(200, json={"temp": "41.2"})

    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await poll_once(client, "http://unit.test") == 1
        await harness.run_until_idle()
    assert [(str(o.resource), o.payload) for o in harness.outputs] == [("krn:ad:pump-1/temperature", 41.2)]
```
Connectors need no broker or server: build real `aiomqtt.Message` objects and call `route` with the map built inside the harness, or pass a fake client to `poll_nodes` (an object whose `get_node(id)` returns a node whose `async read_value()` returns the value or raises `ua.UaStatusCodeError(ua.StatusCodes.BadNodeIdUnknown)`).
```python
from pathlib import Path

import aiomqtt
import pytest
from main import app, build_map, route

from kelvin.message import WayEnum
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


def _msg(topic: str, payload: bytes) -> aiomqtt.Message:
    return aiomqtt.Message(topic=topic, payload=payload, qos=0, retain=False, mid=1, properties=None)


@pytest.mark.asyncio
async def test_routes_topics_and_object_payload() -> None:
    manifest = (
        ManifestBuilder.from_app_yaml(APP_YAML)
        .add_datastream("temperature", "number", WayEnum.output, configuration={"topic": "plant/+/temp", "primitive": "number"})
        .add_datastream("status", "object", WayEnum.output, configuration={"topic": "plant/pump-1/status", "primitive": "object"})
        .add_asset("pump-1")
        .build()
    )
    async with KelvinAppTest(app, manifest=manifest) as harness:
        topic_map = build_map("topic")
        assert await route(_msg("plant/pump-1/temp", b"41.2"), topic_map) == 1
        assert await route(_msg("plant/pump-1/status", b'{"running": true, "rpm": 1450}'), topic_map) == 1
        assert await route(_msg("plant/pump-1/temp", b"n/a"), topic_map) == 0  # unparsable: logged, skipped
        await harness.run_until_idle()
    assert [(str(o.resource), o.payload) for o in harness.outputs] == [
        ("krn:ad:pump-1/temperature", 41.2),
        ("krn:ad:pump-1/status", {"running": True, "rpm": 1450}),
    ]
```

## Rules
- The importer owns its loop: `await app.connect()`, never `app.run()`, never `@app.stream` (validate does not read the code, so nothing warns).
- `app.assets[asset].datastreams[stream]` is a `ResourceDatastream`: `.configuration` (the io form), `.datastream.name` (platform data stream name), `.datastream.type`, `.way`, `.io_name`; read after connect (it raises before). Publish only to mapped targets, with `Message(type=KMessageTypeData(primitive=...), resource=KRNAssetDataStream(asset, stream), payload=...)`; the primitive must match the mapped stream's data type and be one of the profile's `data_types`. A `primitive` outside `number`/`string`/`boolean`/`object` raises `KeyError` when the message type is built: keep the io form's `enum` to those four; `object` is not in the default `data_types`, list it explicitly.
- Manual loop: `app.config_received` is an `asyncio.Event`, already set when `on_connect` fires; `await app.wait_for_processing()` waits until the stream queues are drained, `await app.wait_for_tasks(timeout=5.0)` gives finite tasks that long (the harness `run_until_idle()` calls both).
- `main()` loop: catch the client's exceptions and `OSError`, log, sleep, retry; never let the loop die. Blocking client libraries run in `await asyncio.to_thread(fn, ...)`; never block the event loop, never start a second one.
- Register every callback (`@app.on_control_change`, `@app.on_custom_action`, `@app.on_custom_action_report`, or `app.on_custom_action = fn`) before `await app.connect()`: the SDK drops a message whose callback slot is still empty.
- Dependencies: bare `kelvin-python-sdk` plus the connector library, never the `[ai]` extra (an importer publishes primitives). No broker or server credentials unless the external system requires them; never Kelvin client credentials in `defaults.system.environment_vars`.
