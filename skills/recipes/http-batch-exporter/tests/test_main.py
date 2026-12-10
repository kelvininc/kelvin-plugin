"""The exporter through kelvin.testing: the manifest carries the operator's mapping (way=input, io
form in `configuration`), the harness delivers values, httpx.MockTransport stands in for the endpoint."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import main
import pytest

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number, String, WayEnum
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
FLUSH = 11  # past flush_interval_seconds (10, from defaults.configuration)


def _manifest() -> ManifestBuilder:  # exporters declare no streams: the manifest carries what the operator mapped
    return (
        ManifestBuilder.from_app_yaml(APP_YAML)
        .add_datastream("temperature", "number", WayEnum.input, configuration={"tag": "PUMP1.TEMP"})
        .add_datastream("status", "string", WayEnum.input, configuration={"tag": "PUMP1.STATUS"})
        .add_asset("pump-1")
    )


@pytest.fixture(autouse=True)
def _clean_buffer() -> None:
    main.BUFFER.clear()  # module-level state survives between tests


@pytest.fixture
def endpoint(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    monkeypatch.setattr(main, "TRANSPORT", httpx.MockTransport(handler))
    return seen


@pytest.fixture
def endpoint_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "TRANSPORT", httpx.MockTransport(lambda request: httpx.Response(503)))


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in main.app.tasks} == {"collect", "flush_loop"}


class TestExport:
    @pytest.mark.asyncio
    async def test_mapped_values_are_posted(self, endpoint: list[httpx.Request]) -> None:
        async with KelvinAppTest(main.app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "temperature"), payload=41.2))
            await harness.publish(String(resource=KRNAssetDataStream("pump-1", "status"), payload="running"))
            await harness.run_until_idle(timeout=FLUSH)
            outputs = harness.outputs
        assert len(endpoint) == 1
        assert str(endpoint[0].url) == "http://localhost:8080/ingest"
        assert [(r["tag"], r["value"]) for r in json.loads(endpoint[0].content)] == [
            ("PUMP1.TEMP", 41.2),
            ("PUMP1.STATUS", "running"),
        ]
        assert outputs == []  # an exporter publishes nothing back
        assert main.BUFFER == []

    @pytest.mark.asyncio
    async def test_stream_mapped_at_runtime_is_exported(self, endpoint: list[httpx.Request]) -> None:
        async with KelvinAppTest(main.app, manifest=_manifest().build()) as harness:
            remap = _manifest().add_datastream("flow", "number", WayEnum.input, configuration={"tag": "PUMP1.FLOW"})
            await harness.publish(remap.build())  # the operator maps one more stream
            await harness.run_until_idle()
            await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "flow"), payload=5.0))
            await harness.run_until_idle(timeout=FLUSH)
        assert [r["tag"] for r in json.loads(endpoint[0].content)] == ["PUMP1.FLOW"]

    @pytest.mark.asyncio
    async def test_unmapped_stream_is_skipped(self, endpoint: list[httpx.Request]) -> None:
        async with KelvinAppTest(main.app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "pressure"), payload=3.0))
            await harness.run_until_idle(timeout=FLUSH)
        assert endpoint == [] and main.BUFFER == []


class TestEndpointDown:
    @pytest.mark.asyncio
    @pytest.mark.usefixtures("endpoint_down")
    async def test_http_error_keeps_the_batch(self) -> None:
        async with KelvinAppTest(main.app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "temperature"), payload=1.0))
            await harness.run_until_idle(timeout=FLUSH)
        assert [r["tag"] for r in main.BUFFER] == ["PUMP1.TEMP"]

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("endpoint_down")
    async def test_buffer_is_bounded_dropping_the_oldest(self) -> None:
        config = {"endpoint_url": "http://localhost:8080/ingest", "max_buffer_records": 2}  # replaces the defaults
        async with KelvinAppTest(main.app, manifest=_manifest().set_configuration(config).build()) as harness:
            for value in (1.0, 2.0, 3.0):
                await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "temperature"), payload=value))
            await harness.run_until_idle(timeout=FLUSH)
        assert [r["value"] for r in main.BUFFER] == [2.0, 3.0]

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("endpoint_down")
    async def test_buffer_is_bounded_between_flushes(self) -> None:
        config = {"endpoint_url": "http://localhost:8080/ingest", "max_buffer_records": 2}
        async with KelvinAppTest(main.app, manifest=_manifest().set_configuration(config).build()) as harness:
            for value in (1.0, 2.0, 3.0):
                await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "temperature"), payload=value))
            await harness.run_until_idle(timeout=1)  # before the first flush: collect enforces the cap
            assert [r["value"] for r in main.BUFFER] == [2.0, 3.0]

    @pytest.mark.asyncio
    async def test_backlog_goes_out_in_batches(
        self, endpoint: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(main, "MAX_BATCH", 2)
        async with KelvinAppTest(main.app, manifest=_manifest().build()) as harness:
            for value in (1.0, 2.0, 3.0):
                await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "temperature"), payload=value))
            await harness.run_until_idle(timeout=FLUSH)
        assert [[r["value"] for r in json.loads(req.content)] for req in endpoint] == [[1.0, 2.0], [3.0]]
        assert main.BUFFER == []

    @pytest.mark.asyncio
    async def test_flush_sends_only_the_backlog_it_started_with(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(main, "MAX_BATCH", 2)
        main.BUFFER.extend({"tag": "PUMP1.TEMP", "value": v} for v in (1.0, 2.0, 3.0))
        sent: list[list[float]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append([r["value"] for r in json.loads(request.content)])
            main.BUFFER.append({"tag": "PUMP1.TEMP", "value": 9.0})  # sustained input: one record per request
            return httpx.Response(503 if len(sent) > 4 else 200)  # an unbounded loop ends here instead of hanging

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await main.flush(client, "http://localhost:8080/ingest", 100) == 3
        assert sent == [[1.0, 2.0], [3.0]]  # the records that arrived meanwhile wait for the next cycle
        assert [r["value"] for r in main.BUFFER] == [9.0, 9.0]

    @pytest.mark.asyncio
    async def test_bad_endpoint_url_keeps_the_loop_alive(self, endpoint: list[httpx.Request]) -> None:
        bad = {"endpoint_url": "http://localhost:notaport/ingest"}  # httpx.InvalidURL, not an httpx.HTTPError
        async with KelvinAppTest(main.app, manifest=_manifest().set_configuration(bad).build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-1", "temperature"), payload=1.0))
            await harness.run_until_idle(timeout=FLUSH)
            assert endpoint == [] and len(main.BUFFER) == 1
            fixed = {"endpoint_url": "http://localhost:8080/ingest"}
            await harness.publish(_manifest().set_configuration(fixed).build())  # the operator fixes the URL
            await harness.run_until_idle(timeout=FLUSH)
        assert [r["value"] for r in json.loads(endpoint[0].content)] == [1.0]  # flush_loop survived and delivered
        assert main.BUFFER == []
