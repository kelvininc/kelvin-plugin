"""Tests for the rest-poll-importer.

The pure helpers and `poll_once` are tested with a fake HTTP transport and a patched `app.publish`.
`TestWithHarness` runs the real path through the kelvin.testing harness: importers declare no
streams, so the manifest carries the operator's mapping (`add_datastream(..., configuration=...)`),
`build_routes()` reads it from `app.assets`, and the publish is captured in `harness.outputs`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import main
import pytest
from main import Route, app, build_routes, coerce, extract_field, join_url, poll_once

from kelvin.message import WayEnum
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    # fresh module state per test, restored afterwards; the handlers look the names up on `main` each call
    monkeypatch.setattr(main, "_unmapped_reported", set())


class TestRegistration:
    def test_no_handlers_the_importer_owns_the_loop(self) -> None:
        assert not app.tasks  # main() polls; `kelvin app validate` warns on @app.stream / app.run() in importers


class TestExtractField:
    def test_nested_dict_and_list(self) -> None:
        body = {"readings": [{"temperature": 21.5}, {"temperature": 22.0}]}
        assert extract_field(body, "readings.1.temperature") == 22.0

    def test_missing_path_is_none(self) -> None:
        assert extract_field({"a": 1}, "b.c") is None
        assert extract_field({"a": [1]}, "a.5") is None


class TestJoinUrl:
    def test_exactly_one_slash_whatever_the_operator_typed(self) -> None:
        assert join_url("http://h", "/devices/1") == "http://h/devices/1"
        assert join_url("http://h", "devices/1") == "http://h/devices/1"  # a path without a leading slash
        assert join_url("http://h/", "/devices/1") == "http://h/devices/1"
        assert join_url("http://h/api/", "devices/1") == "http://h/api/devices/1"


class TestCoerce:
    def test_primitives(self) -> None:
        assert coerce("3.5", "number") == 3.5
        assert coerce("yes", "boolean") is True
        assert coerce(False, "boolean") is False
        assert coerce(12, "string") == "12"

    def test_booleans_by_value_and_by_word(self) -> None:
        assert coerce(0, "boolean") is False and coerce(2, "boolean") is True  # numbers by value
        assert coerce(1.0, "boolean") is True
        assert coerce("off", "boolean") is False and coerce(" On ", "boolean") is True

    def test_bad_number_raises(self) -> None:
        with pytest.raises(ValueError):
            coerce("n/a", "number")

    def test_unknown_boolean_word_raises_instead_of_defaulting(self) -> None:
        with pytest.raises(ValueError):
            coerce("garbage", "boolean")  # never a silent False

    def test_unknown_primitive_raises(self) -> None:
        with pytest.raises(ValueError):
            coerce("1", "integer")


class TestPollInterval:
    def test_number_or_numeric_string(self) -> None:
        assert main.poll_interval({"poll_interval_seconds": 15}) == 15.0
        assert main.poll_interval({"poll_interval_seconds": "2.5"}) == 2.5

    def test_missing_or_unreadable_is_the_default(self) -> None:
        assert main.poll_interval({}) == main.DEFAULT_POLL_INTERVAL
        assert main.poll_interval({"poll_interval_seconds": "30s"}) == main.DEFAULT_POLL_INTERVAL
        assert main.poll_interval({"poll_interval_seconds": None}) == main.DEFAULT_POLL_INTERVAL
        assert main.poll_interval({"poll_interval_seconds": "nan"}) == main.DEFAULT_POLL_INTERVAL
        assert main.poll_interval({"poll_interval_seconds": "inf"}) == main.DEFAULT_POLL_INTERVAL

    def test_zero_or_negative_is_the_minimum_never_a_busy_loop(self) -> None:
        assert main.poll_interval({"poll_interval_seconds": 0}) == main.MIN_POLL_INTERVAL
        assert main.poll_interval({"poll_interval_seconds": -5}) == main.MIN_POLL_INTERVAL


class TestPollOnce:
    @pytest.mark.asyncio
    async def test_publishes_mapped_fields(self, monkeypatch: pytest.MonkeyPatch) -> None:
        published: list[Any] = []

        async def fake_publish(msg: Any) -> bool:
            published.append(msg)
            return True

        monkeypatch.setattr(main.app, "publish", fake_publish)

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/devices/pump-1"
            return httpx.Response(200, json={"status": {"temp": "41.2", "running": "true"}})

        routes = {
            "/devices/pump-1": [
                Route("pump-1", "temperature", "status.temp", "number"),
                Route("pump-1", "running", "status.running", "boolean"),
                Route("pump-1", "missing", "status.nope", "number"),
            ]
        }
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            count = await poll_once(client, "http://unit.test", routes)

        assert count == 2
        assert [(str(m.resource), m.payload) for m in published] == [
            ("krn:ad:pump-1/temperature", 41.2),
            ("krn:ad:pump-1/running", True),
        ]

    @pytest.mark.asyncio
    async def test_http_error_is_skipped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_publish(msg: Any) -> bool:
            raise AssertionError("must not publish")

        monkeypatch.setattr(main.app, "publish", fake_publish)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500)

        routes = {"/x": [Route("a", "s", "f", "number")]}
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await poll_once(client, "http://unit.test", routes) == 0

    @pytest.mark.asyncio
    async def test_invalid_base_url_is_skipped(self) -> None:
        routes = {"/x": [Route("a", "s", "f", "number")]}
        async with httpx.AsyncClient() as client:  # httpx.InvalidURL is not an httpx.HTTPError
            assert await poll_once(client, "http://localhost:notaport", routes) == 0

    @pytest.mark.asyncio
    async def test_path_without_leading_slash_is_polled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_publish(msg: Any) -> bool:
            return True

        monkeypatch.setattr(main.app, "publish", fake_publish)
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(200, json={"v": 1})

        routes = {"devices/pump-1": [Route("pump-1", "value", "v", "number")]}  # as an operator may type it
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await poll_once(client, "http://unit.test/", routes) == 1
        assert seen == ["http://unit.test/devices/pump-1"]

    @pytest.mark.asyncio
    async def test_unreadable_value_is_skipped_not_defaulted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        published: list[Any] = []

        async def fake_publish(msg: Any) -> bool:
            published.append(msg)
            return True

        monkeypatch.setattr(main.app, "publish", fake_publish)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"running": "maybe", "ok": "no"})

        routes = {"/x": [Route("a", "running", "running", "boolean"), Route("a", "ok", "ok", "boolean")]}
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await poll_once(client, "http://unit.test", routes) == 1
        assert [(str(m.resource), m.payload) for m in published] == [("krn:ad:a/ok", False)]

    @pytest.mark.asyncio
    async def test_non_finite_number_is_skipped_not_published(self, monkeypatch: pytest.MonkeyPatch) -> None:
        published: list[Any] = []

        async def fake_publish(msg: Any) -> bool:
            published.append(msg)
            return True

        monkeypatch.setattr(main.app, "publish", fake_publish)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"nan": "NaN", "inf": "inf", "temp": "41.2"})  # float() reads all three

        routes = {"/x": [Route("a", s, s, "number") for s in ("nan", "inf", "temp")]}
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await poll_once(client, "http://unit.test", routes) == 1
        assert [(str(m.resource), m.payload) for m in published] == [("krn:ad:a/temp", 41.2)]


class TestWithHarness:
    @pytest.mark.asyncio
    async def test_failed_cycle_does_not_end_the_loop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken() -> dict[str, list[Route]]:
            raise RuntimeError("mapping unreadable")

        monkeypatch.setattr(main, "build_routes", broken)
        manifest = ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-1").build()
        async with KelvinAppTest(app, manifest=manifest):
            await main.poll_cycle()  # logs the failure and returns: main()'s loop sleeps and polls again

    @pytest.mark.asyncio
    async def test_unmapped_stream_is_skipped_and_reported_once(self) -> None:
        manifest = (
            ManifestBuilder.from_app_yaml(APP_YAML)
            .add_datastream("temperature", "number", WayEnum.output, configuration={"path": "/devices/pump-1"})
            .add_asset("pump-1")
            .build()
        )
        async with KelvinAppTest(app, manifest=manifest):
            assert build_routes() == {} and build_routes() == {}
        assert main._unmapped_reported == {("pump-1", "temperature")}

    @pytest.mark.asyncio
    async def test_operator_mapping_becomes_a_published_value(self) -> None:
        mapping = {"path": "/devices/pump-1", "field": "status.temp", "primitive": "number"}  # the io form
        manifest = (
            ManifestBuilder.from_app_yaml(APP_YAML)
            .add_datastream("temperature", "number", WayEnum.output, configuration=mapping)
            .add_asset("pump-1")
            .build()
        )

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/devices/pump-1"
            return httpx.Response(200, json={"status": {"temp": "41.2"}})

        async with KelvinAppTest(app, manifest=manifest) as harness:
            routes = build_routes()
            assert routes == {"/devices/pump-1": [Route("pump-1", "temperature", "status.temp", "number")]}
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                assert await poll_once(client, "http://unit.test", routes) == 1
            await harness.run_until_idle()
        assert [(str(o.resource), o.payload) for o in harness.outputs] == [("krn:ad:pump-1/temperature", 41.2)]
