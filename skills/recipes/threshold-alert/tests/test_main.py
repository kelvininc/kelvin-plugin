"""Tests for the threshold-alert SmartApp."""

from __future__ import annotations

from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    # fresh module state per test, restored afterwards; the handlers look the names up on `main` each call
    monkeypatch.setattr(main, "_last_state", {})


def _manifest(limit: float = 80.0) -> ManifestBuilder:
    # Inputs/outputs come straight from app.yaml so the test never drifts from it.
    params = {"max_temperature": limit, "temperature_hysteresis": 2.0}
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", parameters=params)


async def _publish(harness: KelvinAppTest, value: float) -> None:
    """Publish one reading and let every handler finish before the test asserts."""
    await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=value))
    await harness.run_until_idle()


def _outputs(harness: KelvinAppTest, stream: str) -> list[object]:
    return [
        o.payload
        for o in harness.outputs
        if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == stream
    ]


class TestRegistration:
    def test_handlers_registered(self) -> None:
        names = {k.rsplit(".", 1)[-1] for k in app.tasks}
        assert names == {"check_temperature"}


class TestCheckTemperature:
    @pytest.mark.asyncio
    async def test_above_limit_publishes_alert(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, 95.0)

        assert _outputs(harness, "temperature_alert") == [True]
        assert "above limit" in str(_outputs(harness, "alert_message")[0])

    @pytest.mark.asyncio
    async def test_below_limit_publishes_clear(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, 20.0)

        assert _outputs(harness, "temperature_alert") == [False]

    @pytest.mark.asyncio
    async def test_only_publishes_on_state_change(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            for value in (90.0, 91.0, 92.0, 10.0):
                await _publish(harness, value)

        assert _outputs(harness, "temperature_alert") == [True, False]

    @pytest.mark.asyncio
    async def test_hysteresis_holds_the_alert_near_the_limit(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            for value in (81.0, 79.0, 81.0, 78.5, 77.9):  # clears at or below 80 - 2
                await _publish(harness, value)

        assert _outputs(harness, "temperature_alert") == [True, False]

    @pytest.mark.asyncio
    async def test_uses_per_asset_parameter(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(limit=100.0).build()) as harness:
            await _publish(harness, 95.0)

        assert _outputs(harness, "temperature_alert") == [False]

    @pytest.mark.asyncio
    async def test_exactly_at_the_limit_is_not_an_alert(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, 80.0)  # the limit itself: `>` not `>=`

        assert _outputs(harness, "temperature_alert") == [False]

    @pytest.mark.asyncio
    async def test_two_assets_keep_separate_state(self) -> None:
        params = {"max_temperature": 80.0, "temperature_hysteresis": 2.0}
        async with KelvinAppTest(app, manifest=_manifest().add_asset("pump-002", parameters=params).build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
            await harness.publish(Number(resource=KRNAssetDataStream("pump-002", "temperature"), payload=20.0))
            await harness.run_until_idle()

        alerts = {
            o.resource.asset: o.payload
            for o in harness.outputs
            if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "temperature_alert"
        }
        assert alerts == {"pump-001": True, "pump-002": False}
