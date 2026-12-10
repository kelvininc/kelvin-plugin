# Exporter IO (exporters) (Python)

The page is [../exporter-io.md](../exporter-io.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
Read every data message through `app.stream_filter` in an `@app.task`, look up the stream's form in `app.assets`, buffer, flush on a timer task. Keep the network call behind a module-level transport (or function) the test replaces.

```python
from __future__ import annotations

from typing import Any, Optional

import httpx

from kelvin.application import KelvinApp, filters
from kelvin.logs import logger
from kelvin.message import AssetDataMessage

app = KelvinApp()
BUFFER: list[dict[str, Any]] = []
TRANSPORT: Optional[httpx.AsyncBaseTransport] = None  # tests inject httpx.MockTransport here


def to_record(msg: AssetDataMessage) -> Optional[dict[str, Any]]:
    asset, stream = msg.resource.asset, msg.resource.data_stream
    info = app.assets.get(asset)
    ds = info.datastreams.get(stream) if info else None
    tag = (ds.configuration or {}).get("tag") if ds else None  # the io form as the operator filled it
    if not tag:
        logger.warning("value for an unmapped stream", asset=asset, stream=stream)
        return None
    return {"tag": str(tag), "asset": asset, "value": msg.payload, "ts": msg.timestamp.isoformat()}


@app.task
async def collect() -> None:
    # not @app.stream(): its asset and input filter is fixed at connect, so streams mapped later are dropped
    async for msg in app.stream_filter(filters.is_asset_data_message):
        record = to_record(msg)
        if record is not None:
            BUFFER.append(record)


@app.task
async def flush_loop() -> None:
    while True:
        await app.clock.sleep(float(app.app_configuration.get("flush_interval_seconds", 10)))  # virtual in tests
        config = app.app_configuration  # read after the sleep, so a runtime update applies to this flush
        if not BUFFER:
            continue
        batch = list(BUFFER)
        try:
            async with httpx.AsyncClient(transport=TRANSPORT, timeout=float(config.get("request_timeout_seconds", 10))) as client:
                (await client.post(str(config.get("endpoint_url", "")), json=batch)).raise_for_status()
        except Exception as exc:  # HTTP error, timeout, a bad URL (httpx.InvalidURL): one escaping ends the task
            logger.warning("export failed, keeping the batch", size=len(batch), error=str(exc))
            continue
        del BUFFER[: len(batch)]
        logger.info("exported", size=len(batch))


if __name__ == "__main__":
    app.run()
```

`on_asset_input` also sees streams mapped after connect; `stream_filter` keeps the loop in one place.

## Configuration and parameters
- The io form values of a mapped stream are `app.assets[asset].datastreams[stream].configuration`, read at each message.
- The flush loop reads `app.app_configuration` at each flush.

## Test
The manifest carries what the operator mapped: `add_datastream(name, type, WayEnum.input, configuration={form})` per stream, then the asset. `httpx.MockTransport` stands in for the endpoint; `run_until_idle(timeout=...)` past the flush interval triggers the flush in virtual time.

```python
import json
from pathlib import Path

import httpx
import pytest

import main
from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number, WayEnum
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


def _manifest() -> ManifestBuilder:  # exporters declare no streams: the manifest carries the mapping
    return (
        ManifestBuilder.from_app_yaml(APP_YAML)
        .add_datastream("temperature", "number", WayEnum.input, configuration={"tag": "PUMP1.TEMP"})
        .add_asset("pump-1")
    )


@pytest.mark.asyncio
async def test_mapped_values_are_posted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "BUFFER", [])
    seen: list[httpx.Request] = []
    monkeypatch.setattr(main, "TRANSPORT", httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200)))
    async with KelvinAppTest(main.app, manifest=_manifest().build()) as harness:
        await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "temperature"), payload=41.2))
        await harness.run_until_idle(timeout=11)  # past flush_interval_seconds
        outputs = harness.outputs
    assert [(r["tag"], r["value"]) for r in json.loads(seen[0].content)] == [("PUMP1.TEMP", 41.2)]
    assert outputs == []  # an exporter publishes nothing back
```

A stream mapped while the app runs: publish a second manifest (`harness.publish(_manifest().add_datastream(...).build())`), then a value on the new stream, and assert it reaches the destination.

## Rules
- Consume through `app.stream_filter(...)`, not `@app.stream`: the decorator's filter is fixed at connect and streams mapped later are dropped. Test with `kelvin.testing` only.
None beyond the main page's.
