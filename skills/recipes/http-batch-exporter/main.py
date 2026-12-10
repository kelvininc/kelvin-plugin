"""HTTP batch exporter.

Shape: one task consumes every asset data message (the streams the operator mapped) -> buffer, at
most max_buffer_records (oldest dropped) -> a second task POSTs the buffer every flush_interval_seconds,
in batches of at most MAX_BATCH. A failed POST keeps its batch for the next cycle. Publishes nothing
back to Kelvin.
"""

from __future__ import annotations

from typing import Any

import httpx

from kelvin.application import KelvinApp, filters
from kelvin.logs import logger
from kelvin.message import AssetDataMessage

app = KelvinApp()
BUFFER: list[dict[str, Any]] = []
TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests inject httpx.MockTransport here
MAX_BATCH = 1000  # records per POST: a backlog after an outage goes out in several requests, not one


def to_record(msg: AssetDataMessage) -> dict[str, Any] | None:
    asset, stream = msg.resource.asset, msg.resource.data_stream
    info = app.assets.get(asset)
    ds = info.datastreams.get(stream) if info else None
    if ds is None:
        logger.warning("value for an unmapped stream", asset=asset, stream=stream)
        return None
    tag = (ds.configuration or {}).get("tag")  # io_default.json as the operator filled it
    if not tag:
        logger.warning("stream has no tag", asset=asset, stream=stream)
        return None
    return {"tag": str(tag), "asset": asset, "stream": stream, "value": msg.payload, "ts": msg.timestamp.isoformat()}


@app.task
async def collect() -> None:
    # not @app.stream(): its asset/input filter is fixed at connect, so streams or assets the
    # operator maps later would be dropped; stream_filter sees every data message
    async for msg in app.stream_filter(filters.is_asset_data_message):
        record = to_record(msg)
        if record is not None:
            BUFFER.append(record)
            _trim(int(app.app_configuration.get("max_buffer_records", 100000)))


def _trim(max_records: int) -> int:
    """Drop the oldest records beyond max_records (bounded while the endpoint is down or slow)."""
    overflow = len(BUFFER) - max_records
    if overflow > 0:
        del BUFFER[:overflow]
    return max(overflow, 0)


async def flush(client: httpx.AsyncClient, url: str, max_records: int) -> int:
    exported = 0
    backlog = len(BUFFER)  # only what was buffered at the start: under sustained input the call still returns,
    while exported < backlog and BUFFER:  # so flush_loop re-reads endpoint and timeout between calls
        batch = BUFFER[: min(MAX_BATCH, backlog - exported)]
        del BUFFER[: len(batch)]  # in flight: out of the buffer, so collect's cap never drops it mid-request
        try:
            response = await client.post(url, json=batch)
            response.raise_for_status()
        except Exception as exc:  # HTTP error, timeout, a bad endpoint_url: anything escaping would end flush_loop
            BUFFER[:0] = batch  # back in front, oldest first, for the next cycle
            logger.warning("export failed, keeping the batch", size=len(batch), error=str(exc))
            if dropped := _trim(max_records):
                logger.warning("buffer full, dropped the oldest records", dropped=dropped, kept=len(BUFFER))
            return exported
        exported += len(batch)
        logger.info("exported", size=len(batch))
    return exported


@app.task
async def flush_loop() -> None:
    while True:
        await app.clock.sleep(float(app.app_configuration.get("flush_interval_seconds", 10)))  # virtual in tests
        config = app.app_configuration  # read after the sleep, so a runtime update applies to this flush
        timeout = float(config.get("request_timeout_seconds", 10))
        async with httpx.AsyncClient(transport=TRANSPORT, timeout=timeout) as client:
            _ = await flush(client, str(config.get("endpoint_url", "")), int(config.get("max_buffer_records", 100000)))


if __name__ == "__main__":
    app.run()
