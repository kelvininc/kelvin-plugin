"""Tests for the scheduled-report SmartApp."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import main
import pytest
from main import app

from kelvin.api.client.async_api.timeseries import Timeseries
from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number, String
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
ONE_DAY = 24 * 3600


def _manifest() -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("well-01")


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"daily_report"}


class TestFetchDailyMean:
    @pytest.mark.asyncio
    async def test_weighs_hours_by_their_sample_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        requests: list[object] = []
        by_agg = {"sum": (100.0, 400.0, 3000.0), "count": (1.0, 10.0, 100.0)}  # hour means 100, 40, 30

        async def points(agg: str) -> Any:
            for value in by_agg[agg]:
                yield SimpleNamespace(payload=value)

        async def get_timeseries_range(data: dict[str, Any]) -> Any:
            request = await Timeseries.get_timeseries_range(data=data, _dry_run=True)  # the body the client would POST
            requests.append(request["data"])
            return points(data["agg"])

        fake_api = SimpleNamespace(timeseries=SimpleNamespace(get_timeseries_range=get_timeseries_range))
        monkeypatch.setattr(app, "_api", fake_api)  # what `app.api` returns once initialised
        end = datetime(2026, 10, 1, 8, tzinfo=timezone.utc)

        # 3500 over 111 samples, not the mean of the hourly means (56.7): the busy hours weigh more.
        assert await main.fetch_daily_mean("well-01", "flow_rate", end) == pytest.approx(3500 / 111)
        # The whole body: a misspelled key would be dropped by the client without an error.
        assert requests == [
            {
                "selectors": [{"resource": "krn:ad:well-01/flow_rate"}],
                "start_time": "2026-09-30T08:00:00.000000Z",
                "end_time": "2026-10-01T08:00:00.000000Z",
                "agg": agg,
                "time_bucket": "1h",  # us/ms/s/m/h only: the API rejects "1d"
                "fill": "none",
            }
            for agg in ("sum", "count")
        ]

    @pytest.mark.asyncio
    async def test_no_samples_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def nothing(asset: str, stream: str, end: datetime, agg: str) -> list[float]:
            return []

        monkeypatch.setattr(main, "_hourly", nothing)
        assert (
            await main.fetch_daily_mean("well-01", "flow_rate", datetime(2026, 10, 1, 8, tzinfo=timezone.utc)) is None
        )


class TestDailyReport:
    @pytest.mark.asyncio
    async def test_publishes_report_once_per_day(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[str, str]] = []

        async def fake_fetch(asset: str, stream: str, end: datetime) -> float | None:
            calls.append((asset, stream))
            return 42.5

        monkeypatch.setattr(main, "fetch_daily_mean", fake_fetch)

        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.run_until_idle()  # let the scheduler task start
            await harness.advance_time(seconds=ONE_DAY)  # cross exactly one 08:00 boundary
            await harness.run_until_idle(timeout=2.0)

        assert calls == [("well-01", "flow_rate")]
        numbers = [o for o in harness.outputs if isinstance(o, Number)]
        strings = [o for o in harness.outputs if isinstance(o, String)]
        assert [o.payload for o in numbers] == [42.5]
        assert strings[0].payload == "mean flow_rate: 42.50"
        assert numbers[0].timestamp == harness.clock.now()  # the window's end, not whenever the publish ran

    @pytest.mark.asyncio
    async def test_one_failing_asset_does_not_cost_the_others(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_fetch(asset: str, stream: str, end: datetime) -> float | None:
            if asset == "well-01":
                raise RuntimeError("400: no such stream")
            return 7.0

        monkeypatch.setattr(main, "fetch_daily_mean", fake_fetch)
        manifest = _manifest().add_asset("well-02").build()

        async with KelvinAppTest(app, manifest=manifest) as harness:
            await harness.run_until_idle()
            await harness.advance_time(seconds=ONE_DAY)
            await harness.run_until_idle(timeout=2.0)

        reported = [
            (o.resource.asset, o.payload)
            for o in harness.outputs
            if isinstance(o, Number) and isinstance(o.resource, KRNAssetDataStream)  # narrow KRN | None (Pyright)
        ]
        assert reported == [("well-02", 7.0)]

    @pytest.mark.asyncio
    async def test_no_data_publishes_marker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def fake_fetch(asset: str, stream: str, end: datetime) -> float | None:
            return None

        monkeypatch.setattr(main, "fetch_daily_mean", fake_fetch)

        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.run_until_idle()
            await harness.advance_time(seconds=ONE_DAY)
            await harness.run_until_idle(timeout=2.0)

        assert [o.payload for o in harness.outputs] == ["no data"]
