"""Tests for the tumbling-window-stats SmartApp."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import main
import pandas as pd
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
WINDOW = 10


def _manifest() -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).set_configuration({"window_seconds": WINDOW}).add_asset("comp-01")


async def _publish_pressure(harness: KelvinAppTest, values: tuple[float, ...], offset: int = 0) -> None:
    now = harness.clock.now()
    for i, value in enumerate(values, start=1):
        await harness.publish(
            Number(
                resource=KRNAssetDataStream("comp-01", "pressure"),
                payload=value,
                timestamp=now + timedelta(seconds=offset + i),
            )
        )


def _outputs(harness: KelvinAppTest, stream: str) -> list[object]:
    return [
        o.payload
        for o in harness.outputs
        if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == stream
    ]


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"window_stats"}


class TestWindowStats:
    @pytest.mark.asyncio
    async def test_publishes_mean_and_max_per_window(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish_pressure(harness, (10.0, 20.0, 30.0))
            await harness.run_until_idle(timeout=WINDOW + 5)

        assert _outputs(harness, "pressure_mean") == [20.0]
        assert _outputs(harness, "pressure_max") == [30.0]

    @pytest.mark.asyncio
    async def test_each_window_publishes_its_own_values(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish_pressure(harness, (10.0, 20.0, 30.0))
            await harness.run_until_idle(timeout=WINDOW + 5)
            await harness.advance_time(seconds=WINDOW)  # a whole window with no data: nothing published for it
            await _publish_pressure(harness, (40.0, 60.0))
            await harness.run_until_idle(timeout=WINDOW + 5)

        assert _outputs(harness, "pressure_mean") == [20.0, 50.0]
        assert _outputs(harness, "pressure_max") == [30.0, 60.0]

    @pytest.mark.asyncio
    async def test_empty_window_publishes_nothing(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.run_until_idle(timeout=WINDOW + 5)

        assert harness.outputs == []

    @pytest.mark.asyncio
    async def test_failing_window_does_not_stop_the_task(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real, calls = main.publish_stats, []

        async def fail_first(asset: str, df: pd.DataFrame) -> None:
            calls.append(asset)
            if len(calls) == 1:
                raise RuntimeError("boom")
            await real(asset, df)

        monkeypatch.setattr(main, "publish_stats", fail_first)
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish_pressure(harness, (10.0,))
            await harness.run_until_idle(timeout=WINDOW + 1)  # first window raises
            await _publish_pressure(harness, (40.0,))
            await harness.run_until_idle(timeout=WINDOW + 1)  # the task is still alive

        assert len(calls) == 2
        assert _outputs(harness, "pressure_mean") == [40.0]
