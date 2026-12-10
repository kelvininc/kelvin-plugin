"""Tests for the multi-input-decision SmartApp: one decision per asset per tick, through the publish guard."""

from __future__ import annotations

from pathlib import Path

import main
import pytest
from main import EVALUATE_EVERY, app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Boolean, Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
TICK = EVALUATE_EVERY


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    # fresh module state per test, restored afterwards; the handlers look the names up on `main` each call
    monkeypatch.setattr(main, "_state", {})


def _manifest(**parameters: float) -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-01", parameters=parameters)


def _alerts(harness: KelvinAppTest) -> list[object]:
    return [
        o.payload
        for o in harness.outputs
        if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "dry_run_alert"
    ]


async def _publish(harness: KelvinAppTest, running: bool, flow: float) -> None:
    """Every input for one asset back to back, as the platform delivers them, cached before the next tick."""
    await harness.publish(Boolean(resource=KRNAssetDataStream("pump-01", "pump_running"), payload=running))
    await harness.publish(Number(resource=KRNAssetDataStream("pump-01", "flow_rate"), payload=flow))
    await harness.run_until_idle()  # deliver now (virtual time < one tick) so arrival time is "now", not the tick


class TestRegistration:
    def test_handlers_registered(self) -> None:
        names = {key.rsplit(".", 1)[-1] for key in app.tasks}
        assert names == {"cache_input", "evaluate"}


class TestEvaluate:
    @pytest.mark.asyncio
    async def test_burst_publishes_exactly_one_output(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, running=True, flow=1.0)
            await harness.run_until_idle(timeout=TICK + 1)
        assert _alerts(harness) == [True]

    @pytest.mark.asyncio
    async def test_incomplete_inputs_publish_nothing(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-01", "flow_rate"), payload=1.0))
            await harness.run_until_idle(timeout=TICK + 1)
        assert _alerts(harness) == []

    @pytest.mark.asyncio
    async def test_persisting_condition_republishes_once_per_cooldown(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(action_cooldown_seconds=2 * TICK).build()) as harness:
            await _publish(harness, running=True, flow=1.0)
            for _ in range(4):  # ticks at 60, 120, 180, 240 s: publish at 60 (edge) and 180 (cooldown)
                await harness.run_until_idle(timeout=TICK + 1)
        assert _alerts(harness) == [True, True]

    @pytest.mark.asyncio
    async def test_clears_once_when_the_condition_ends(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, running=True, flow=1.0)
            await harness.run_until_idle(timeout=TICK + 1)
            await _publish(harness, running=True, flow=9.0)  # flow recovered
            await harness.run_until_idle(timeout=TICK + 1)
            await harness.run_until_idle(timeout=TICK + 1)  # stays clear: no second False
        assert _alerts(harness) == [True, False]

    @pytest.mark.asyncio
    async def test_stale_input_is_skipped(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(max_input_age_seconds=30).build()) as harness:
            await _publish(harness, running=True, flow=1.0)
            await harness.run_until_idle(timeout=TICK + 1)  # 60 s later the inputs are older than 30 s
        assert _alerts(harness) == []

    @pytest.mark.asyncio
    async def test_uses_per_asset_parameter(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(min_flow_rate=0.5).build()) as harness:
            await _publish(harness, running=True, flow=1.0)  # above this asset's minimum
            await harness.run_until_idle(timeout=TICK + 1)
        assert _alerts(harness) == []

    @pytest.mark.asyncio
    async def test_flow_at_the_minimum_is_not_a_dry_run(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(min_flow_rate=5.0).build()) as harness:
            await _publish(harness, running=True, flow=5.0)  # the minimum itself: `<` not `<=`
            await harness.run_until_idle(timeout=TICK + 1)
        assert _alerts(harness) == []

    @pytest.mark.asyncio
    async def test_two_assets_are_decided_separately(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().add_asset("pump-02", parameters={}).build()) as harness:
            await _publish(harness, running=True, flow=1.0)  # pump-01 runs dry
            await harness.publish(Boolean(resource=KRNAssetDataStream("pump-02", "pump_running"), payload=True))
            await harness.publish(
                Number(resource=KRNAssetDataStream("pump-02", "flow_rate"), payload=9.0)
            )  # pump-02 is fine
            await harness.run_until_idle()
            await harness.run_until_idle(timeout=TICK + 1)
        raised = [
            o.resource.asset
            for o in harness.outputs
            if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "dry_run_alert"
        ]
        assert raised == ["pump-01"]
