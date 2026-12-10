"""Tests for the config-driven-poller SmartApp.

The provider API is `httpx.MockTransport` patched into `main.TRANSPORT`: every test runs the real loop in
the kelvin.testing harness, records each request the poller builds (with its virtual time) and asserts
method, URL and query. Virtual time only: `app.clock.sleep` advances with `run_until_idle(timeout=...)`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
URL = "http://provider.test/v1/current"
INTERVAL = 60
CONFIG: dict[str, Any] = {"api_url": URL, "poll_interval_seconds": INTERVAL, "request_timeout_seconds": 5}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    # fresh module state per test, restored afterwards; the handlers look the names up on `main` each call
    monkeypatch.setattr(main, "_in_use", {})
    monkeypatch.setattr(main, "_signals", {})


class FakeProvider:
    """The provider API: records each request with the app's (virtual) time and answers `status`."""

    def __init__(self) -> None:
        self.requests: list[tuple[float, httpx.Request]] = []
        self.status = 200

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((app.clock.perf_counter(), request))
        if self.status != 200:
            return httpx.Response(self.status)
        return httpx.Response(200, json={"temperature": 21.5})

    def calls(self) -> list[tuple[float, str, str]]:
        return [(t, r.method, str(r.url)) for t, r in self.requests]


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr(main, "TRANSPORT", httpx.MockTransport(fake.handle))  # read by poll_once every cycle
    return fake


def _manifest(*sites: str, **config: Any) -> ManifestBuilder:
    # from_app_yaml seeds defaults.configuration; set_configuration replaces the whole dictionary.
    builder = ManifestBuilder.from_app_yaml(APP_YAML).set_configuration({**CONFIG, **config})
    for site in sites or ("site-01",):
        builder = builder.add_asset(site)
    return builder


def _readings(harness: KelvinAppTest) -> list[tuple[str, object]]:
    return [
        (o.resource.asset, o.payload)
        for o in harness.outputs
        if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "ambient_temperature"
    ]


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"poll_loop"}
        assert app.on_app_configuration.__name__ == "on_app_configuration"


class TestPollLoop:
    @pytest.mark.asyncio
    async def test_polls_every_asset_at_the_configured_url_and_interval(self, provider: FakeProvider) -> None:
        async with KelvinAppTest(app, manifest=_manifest("site-01", "site-02").build()) as harness:
            await harness.run_until_idle()  # the first poll runs at connect
            await harness.run_until_idle(timeout=INTERVAL + 1)  # one interval later: the second

        assert provider.calls() == [
            (0.0, "GET", f"{URL}?site=site-01"),
            (0.0, "GET", f"{URL}?site=site-02"),
            (INTERVAL, "GET", f"{URL}?site=site-01"),
            (INTERVAL, "GET", f"{URL}?site=site-02"),
        ]
        assert provider.requests[0][1].url.params["site"] == "site-01"
        assert _readings(harness) == [("site-01", 21.5), ("site-02", 21.5)] * 2

    @pytest.mark.asyncio
    async def test_runtime_configuration_change_applies_at_once(self, provider: FakeProvider) -> None:
        other = "http://backup.test/readings"
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.run_until_idle()
            await harness.advance_time(seconds=10)  # the loop is 10 s into its 60 s sleep
            # A second manifest with a different configuration is the admin's runtime edit.
            await harness.publish(_manifest(api_url=other, poll_interval_seconds=30).build())
            await harness.run_until_idle()  # no time passes: the callback woke the loop
            await harness.run_until_idle(timeout=31)  # then the new interval

        assert [(t, url) for t, _, url in provider.calls()] == [
            (0.0, f"{URL}?site=site-01"),
            (10.0, f"{other}?site=site-01"),  # at once, at the new URL
            (40.0, f"{other}?site=site-01"),  # and every 30 s from there
        ]

    @pytest.mark.asyncio
    async def test_http_error_is_logged_and_the_loop_survives(
        self, provider: FakeProvider, capsys: pytest.CaptureFixture[str]
    ) -> None:
        provider.status = 503
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.run_until_idle()
            assert _readings(harness) == []
            provider.status = 200
            await harness.run_until_idle(timeout=INTERVAL + 1)

        assert [t for t, _, _ in provider.calls()] == [0.0, INTERVAL]  # the loop polled again
        assert _readings(harness) == [("site-01", 21.5)]
        assert "poll failed" in capsys.readouterr().out


class TestOnAppConfiguration:
    @pytest.mark.asyncio
    async def test_fires_only_when_the_configuration_changes(
        self, provider: FakeProvider, capsys: pytest.CaptureFixture[str]
    ) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.run_until_idle()
            await harness.publish(_manifest().build())  # identical: the SDK compares and does not call back
            await harness.run_until_idle()
            assert "configuration updated" not in capsys.readouterr().out  # nor for the first manifest
            await harness.publish(_manifest(poll_interval_seconds=120, token="s3cret").build())
            await harness.run_until_idle()

        out = capsys.readouterr().out
        assert out.count("configuration updated") == 1 and "token" in out and "s3cret" not in out
        assert [t for t, _, _ in provider.calls()] == [0.0, 0.0]  # the change woke the loop: a poll at once
