"""Tests for the recommendation-control-change SmartApp."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import main
import pytest
from main import EXPIRATION, app

from kelvin.api.client.async_api.timeseries import Timeseries
from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number, RecommendationMsg
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
COOLDOWN = 900.0
SETPOINT = 1600.0  # the current setpoint the tests read back; 5 % less is 1520


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    # fresh module state per test, restored afterwards; the handlers look the names up on `main` each call
    monkeypatch.setattr(main, "_state", {})

    async def nothing_stored(asset: str) -> float | None:
        return None  # the platform holds no setpoint yet: tests arm the asset through the stream

    monkeypatch.setattr(main, "fetch_last_setpoint", nothing_stored)


def _params(**overrides: float | bool) -> dict[str, float | bool]:
    return {
        "max_speed": 1800.0,
        "speed_reduction_percent": 5.0,
        "speed_hysteresis": 50.0,
        "action_cooldown_seconds": COOLDOWN,
        "closed_loop": False,
        **overrides,
    }


def _manifest(**overrides: float | bool) -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("motor-01", parameters=_params(**overrides))


def _recs(harness: KelvinAppTest) -> list[RecommendationMsg]:
    return [o for o in harness.outputs if isinstance(o, RecommendationMsg)]


async def _publish(harness: KelvinAppTest, stream: str, value: float, asset: str = "motor-01") -> None:
    """Publish one reading and let every handler finish before the test asserts."""
    await harness.publish(Number(resource=KRNAssetDataStream(asset, stream), payload=value))
    await harness.run_until_idle()


async def _publish_speed(harness: KelvinAppTest, value: float, asset: str = "motor-01") -> None:
    await _publish(harness, "motor_speed", value, asset)


async def _arm(harness: KelvinAppTest, setpoint: float = SETPOINT, asset: str = "motor-01") -> None:
    """The platform reports the current setpoint: a recommendation can now be relative to it."""
    await _publish(harness, "speed_setpoint", setpoint, asset)


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"check_speed", "track_setpoint"}


class TestCheckSpeed:
    @pytest.mark.asyncio
    async def test_recommends_relative_to_the_current_setpoint(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness)
            await _publish_speed(harness, 1900.0)

        recs = _recs(harness)
        assert len(recs) == 1
        payload = recs[0].payload
        assert payload.type == "speed_reduction"
        assert payload.state is None  # only auto_accepted sets a state
        assert "from 1600 to 1520 rpm (5% less)" in (payload.description or "")
        assert len(payload.actions.control_changes) == 1
        cc = payload.actions.control_changes[0]
        assert cc.payload == 1520.0  # 5 % below the setpoint read back, not below the measured speed
        assert str(cc.resource) == "krn:ad:motor-01/speed_setpoint"
        # Wire format: the builder's timedelta becomes float seconds, retry_interval is carried as `timeout`.
        assert cc.expiration_delta == 600.0
        assert cc.retries == 3
        assert cc.timeout == 60

    @pytest.mark.asyncio
    async def test_no_setpoint_seen_recommends_nothing_until_one_arrives(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish_speed(harness, 1900.0)  # above the limit, but relative to what?
            assert _recs(harness) == []
            await _arm(harness, 1000.0)
            await _publish_speed(harness, 1900.0)  # the next sample above the limit recommends

        assert [r.payload.actions.control_changes[0].payload for r in _recs(harness)] == [950.0]

    @pytest.mark.asyncio
    async def test_stored_setpoint_seeds_a_restarted_app(self, monkeypatch: pytest.MonkeyPatch) -> None:
        asked: list[str] = []

        async def stored(asset: str) -> float | None:
            asked.append(asset)
            return 1000.0

        monkeypatch.setattr(main, "fetch_last_setpoint", stored)
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish_speed(harness, 1900.0)  # no setpoint on the stream yet: the stored one serves
            await _publish_speed(harness, 1950.0)  # still open: no second lookup, no second recommendation

        assert asked == ["motor-01"]
        assert [r.payload.actions.control_changes[0].payload for r in _recs(harness)] == [950.0]

    @pytest.mark.asyncio
    async def test_storage_error_is_retried_on_the_next_sample(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = {"n": 0}

        async def flaky(asset: str) -> float | None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("503")
            return 1000.0

        monkeypatch.setattr(main, "fetch_last_setpoint", flaky)
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish_speed(harness, 1900.0)  # the lookup fails: nothing to recommend yet
            assert _recs(harness) == []
            await _publish_speed(harness, 1900.0)  # retried, answered, recommended

        assert calls["n"] == 2
        assert [r.payload.actions.control_changes[0].payload for r in _recs(harness)] == [950.0]

    @pytest.mark.asyncio
    async def test_posts_one_last_value_query(self, monkeypatch: pytest.MonkeyPatch) -> None:
        requests: list[object] = []

        async def get_timeseries_last(data: dict[str, Any]) -> Any:
            request = await Timeseries.get_timeseries_last(data=data, _dry_run=True)  # the body the client would POST
            requests.append(request["data"])
            return [SimpleNamespace(last_value=1600.0)]

        fake_api = SimpleNamespace(timeseries=SimpleNamespace(get_timeseries_last=get_timeseries_last))
        monkeypatch.undo()  # drop the autouse stand-in for fetch_last_setpoint: this test exercises the real one
        monkeypatch.setattr(app, "_api", fake_api)  # what `app.api` returns once initialised

        assert await main.fetch_last_setpoint("motor-01") == 1600.0
        assert requests == [{"selectors": [{"resource": "krn:ad:motor-01/speed_setpoint"}]}]

    @pytest.mark.asyncio
    async def test_uses_the_latest_setpoint(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness, 1600.0)
            await _publish_speed(harness, 1900.0)
            await _publish_speed(harness, 1700.0)  # back in band
            await harness.advance_time(seconds=COOLDOWN + 1)
            await _arm(harness, 1000.0)  # the operator moved the setpoint meanwhile
            await _publish_speed(harness, 1900.0)

        assert [r.payload.actions.control_changes[0].payload for r in _recs(harness)] == [1520.0, 950.0]

    @pytest.mark.asyncio
    async def test_uses_per_asset_reduction(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(speed_reduction_percent=10.0).build()) as harness:
            await _arm(harness)
            await _publish_speed(harness, 1900.0)

        assert _recs(harness)[0].payload.actions.control_changes[0].payload == 1440.0

    @pytest.mark.asyncio
    async def test_closed_loop_auto_accepts(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(closed_loop=True).build()) as harness:
            await _arm(harness)
            await _publish_speed(harness, 1900.0)

        assert _recs(harness)[0].payload.state == "auto_accepted"

    @pytest.mark.asyncio
    async def test_one_recommendation_per_excursion(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness)
            for value in (1900.0, 1950.0, 1700.0):  # out, still out, back below 1800 - 50
                await _publish_speed(harness, value)
            await harness.advance_time(seconds=COOLDOWN + 1)
            await _publish_speed(harness, 1900.0)  # a new excursion after the cooldown

        assert len(_recs(harness)) == 2

    @pytest.mark.asyncio
    async def test_chatter_inside_the_hysteresis_band_raises_once(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness)
            for value in (1810.0, 1790.0, 1810.0, 1760.0, 1810.0):  # never below 1750
                await _publish_speed(harness, value)

        assert len(_recs(harness)) == 1

    @pytest.mark.asyncio
    async def test_new_excursion_within_the_cooldown_waits(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness)
            for value in (1900.0, 1700.0):
                await _publish_speed(harness, value)
            await harness.advance_time(seconds=COOLDOWN / 2)
            await _publish_speed(harness, 1900.0)  # back out, but only half the cooldown has passed
            assert len(_recs(harness)) == 1
            await harness.advance_time(seconds=COOLDOWN)
            await _publish_speed(harness, 1900.0)  # still out, cooldown over: raise

        assert len(_recs(harness)) == 2

    @pytest.mark.asyncio
    async def test_recommends_again_after_expiration_while_still_high(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness)
            await _publish_speed(harness, 1900.0)
            await harness.advance_time(seconds=EXPIRATION.total_seconds() / 2)
            await _publish_speed(harness, 1900.0)  # still open: nothing new
            await harness.advance_time(seconds=EXPIRATION.total_seconds())
            await _publish_speed(harness, 1900.0)  # expired, still too fast: raise again

        assert len(_recs(harness)) == 2

    @pytest.mark.asyncio
    async def test_in_band_publishes_nothing(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness)
            await _publish_speed(harness, 1000.0)

        assert _recs(harness) == []

    @pytest.mark.asyncio
    async def test_speed_at_the_limit_recommends_nothing(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _arm(harness)
            await _publish_speed(harness, 1800.0)  # the limit itself: `>` not `>=`

        assert _recs(harness) == []

    @pytest.mark.asyncio
    async def test_two_assets_recommend_independently(self) -> None:
        manifest = _manifest().add_asset("motor-02", parameters=_params()).build()
        async with KelvinAppTest(app, manifest=manifest) as harness:
            await _arm(harness, 1600.0, "motor-01")
            await _arm(harness, 1000.0, "motor-02")
            await _publish_speed(harness, 1900.0, "motor-01")  # motor-01 out of band
            await _publish_speed(harness, 1000.0, "motor-02")  # motor-02 fine

        recs = _recs(harness)
        assert [str(r.resource) for r in recs] == ["krn:asset:motor-01"]
        assert recs[0].payload.actions.control_changes[0].payload == 1520.0  # motor-01's own setpoint
