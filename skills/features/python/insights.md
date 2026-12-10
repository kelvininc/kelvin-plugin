# Insights (data tags) (Python)

The page is [../insights.md](../insights.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
`@app.stream` tracks the episode per asset (open at the first sample above the limit, closed at the first sample at or below `limit - hysteresis`) and publishes one `Insight` when it ends; `@app.on_insight` keeps the last `maintenance` window per asset, and an episode that overlaps it is not published.

```python
"""Insight episode: one insight per excursion, with its start and end."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from kelvin.application import KelvinApp
from kelvin.krn import KRNAsset, KRNDatastream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Insight, InsightAcceptance

app = KelvinApp()


@dataclass
class Episode:
    start: datetime  # timestamp of the first sample above the limit
    peak: float  # highest value during the episode


_episodes: dict[str, Episode] = {}  # asset -> its open episode
_maintenance: dict[str, tuple[datetime, datetime]] = {}  # asset -> (start, end) of the last maintenance insight


def _in_maintenance(asset: str, start: datetime, end: datetime) -> bool:
    window = _maintenance.get(asset)
    return window is not None and start <= window[1] and end >= window[0]  # the two intervals overlap


@app.stream(inputs=["temperature"])
async def detect_overheat(msg: AssetDataMessage) -> None:
    asset, value = msg.resource.asset, float(msg.payload)
    params = app.assets[asset].parameters
    limit = float(params.get("max_temperature", 80.0))
    hysteresis = float(params.get("temperature_hysteresis", 2.0))  # 0 turns it off
    episode = _episodes.get(asset)
    if value > limit:
        if episode is None:
            _episodes[asset] = Episode(start=msg.timestamp, peak=value)  # open the episode
        else:
            episode.peak = max(episode.peak, value)
        return
    if episode is None or value > limit - hysteresis:
        return  # in band, or an open episode inside the hysteresis band: it stays open
    del _episodes[asset]  # close it BEFORE awaiting: handlers run concurrently
    end = msg.timestamp  # message time, never datetime.now(): the sample that ended the episode
    if _in_maintenance(asset, episode.start, end):
        logger.info("overheat during maintenance, no insight", asset=asset, start=episode.start, end=end)
        return
    logger.info("overheat episode", asset=asset, start=episode.start, end=end, peak=episode.peak)
    await app.publish(
        Insight(
            tag_name="overheat",  # as declared under data_tags.outputs
            resource=KRNAsset(asset),
            start_date=episode.start,
            end_date=end,
            description=f"temperature above {limit:g}, peak {episode.peak:.1f}",  # truncated to 256 characters
            contexts=[KRNDatastream("temperature")],  # datastream names, not asset/datastream pairs
        )
    )


@app.on_insight
async def on_insight(insight: Insight) -> None:
    if insight.tag_name != "maintenance":  # every insight the app receives lands here: filter by name
        return
    asset = insight.resource.asset
    if insight.acceptance == InsightAcceptance.SNOOZED:  # snoozed for this asset: do not act on it
        logger.info("skipping snoozed insight", asset=asset, tag_name=insight.tag_name)
        return
    _maintenance[asset] = (insight.start_date, insight.end_date or insight.start_date)
    logger.info("maintenance window", asset=asset, start=insight.start_date, end=insight.end_date)


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
The handler reads both parameters with `app.assets[asset].parameters.get(name, default)` at each sample, so an edit applies to the next one.

## Test
```python
"""Tests for the insight-episode SmartApp."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAsset, KRNAssetDataStream
from kelvin.message import DataTagMsg, Insight, InsightAcceptance, Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
PARAMS = {"max_temperature": 80.0, "temperature_hysteresis": 2.0}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_episodes", "_maintenance"):
        monkeypatch.setattr(main, name, {})  # fresh module state per test; the handlers look the names up each call


def _manifest() -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", parameters=PARAMS)


def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


async def _publish(harness: KelvinAppTest, *samples: tuple[float, float], asset: str = "pump-001") -> None:
    """(value, minutes) pairs with explicit timestamps: the insight interval is asserted on."""
    for value, minutes in samples:
        resource = KRNAssetDataStream(asset, "temperature")
        await harness.publish(Number(resource=resource, payload=value, timestamp=_at(minutes)))
    await harness.run_until_idle()


async def _receive(
    harness: KelvinAppTest, start: float, end: float, acceptance: InsightAcceptance = InsightAcceptance.ACCEPTED, tag_name: str = "maintenance"
) -> None:
    """An insight the platform delivers: the harness routes it to on_insight as an Insight builder."""
    msg = Insight(tag_name=tag_name, resource=KRNAsset("pump-001"), start_date=_at(start), end_date=_at(end)).to_message()
    msg.payload.acceptance = acceptance  # set by the platform on a received insight; not a constructor argument
    await harness.publish(msg)
    await harness.run_until_idle()  # callbacks run in the read loop, stream handlers on their own task


def _insights(harness: KelvinAppTest) -> list[DataTagMsg]:
    return [o for o in harness.outputs if isinstance(o, DataTagMsg)]  # an Insight is published as a DataTagMsg


def _intervals(harness: KelvinAppTest) -> list[tuple[datetime, datetime]]:
    return [(i.payload.start_date, i.payload.end_date) for i in _insights(harness)]


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"detect_overheat"}
        assert app.on_insight.__name__ == "on_insight"


class TestDetectOverheat:
    @pytest.mark.asyncio
    async def test_publishes_one_insight_per_episode(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, (60.0, 0), (80.0, 1), (95.0, 2), (97.0, 3))  # at the limit is in band; then open
            assert harness.outputs == [] and main._episodes["pump-001"].start == _at(2)
            await _publish(harness, (60.0, 5))  # back in band: the episode ends

        (insight,) = _insights(harness)
        assert insight.resource == KRNAsset("pump-001")
        assert insight.payload.tag_name == "overheat"
        assert (insight.payload.start_date, insight.payload.end_date) == (_at(2), _at(5))  # first sample above to the one back in band
        assert [str(c) for c in insight.payload.contexts or []] == ["krn:datastream:temperature"]
        assert insight.payload.description == "temperature above 80, peak 97.0"

    @pytest.mark.asyncio
    async def test_hysteresis_keeps_one_episode_near_the_limit_and_each_episode_gets_its_own(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, (81.0, 0), (79.0, 1), (81.0, 2), (77.9, 3), (95.0, 4), (60.0, 5))  # ends at or below 80 - 2

        assert _intervals(harness) == [(_at(0), _at(3)), (_at(4), _at(5))]

    @pytest.mark.asyncio
    async def test_two_assets_keep_separate_episodes_and_limits(self) -> None:
        manifest = _manifest().add_asset("pump-002", parameters={**PARAMS, "max_temperature": 100.0}).build()
        async with KelvinAppTest(app, manifest=manifest) as harness:
            await _publish(harness, (95.0, 0), asset="pump-001")
            await _publish(harness, (95.0, 0), (60.0, 5), asset="pump-002")  # below this asset's limit: no episode
            await _publish(harness, (60.0, 5), asset="pump-001")

        assert [str(i.resource) for i in _insights(harness)] == ["krn:asset:pump-001"]


class TestOnInsight:
    @pytest.mark.asyncio
    async def test_maintenance_insight_suppresses_an_overlapping_episode(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _receive(harness, start=0, end=60)
            await _publish(harness, (95.0, 10), (60.0, 70))  # starts inside the window, ends after it
            await _publish(harness, (95.0, 80), (60.0, 90))  # after the window: published

        assert _intervals(harness) == [(_at(80), _at(90))]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("acceptance", "tag_name"),
        [(InsightAcceptance.SNOOZED, "maintenance"), (InsightAcceptance.ACCEPTED, "overheat")],
        ids=["snoozed", "other-name"],
    )
    async def test_snoozed_or_other_insight_is_ignored(self, acceptance: InsightAcceptance, tag_name: str) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _receive(harness, start=0, end=60, acceptance=acceptance, tag_name=tag_name)
            await _publish(harness, (95.0, 10), (60.0, 20))

        assert main._maintenance == {}
        assert [i.payload.tag_name for i in _insights(harness)] == ["overheat"]
```

## Rules
- `contexts` accepts `KRNDatastream` only. Build the interval from `msg.timestamp` (tz-aware) or `app.clock.now()`, never `datetime.now()`; overlap is `start <= window_end and end >= window_start`.
- `Insight(tag_name, resource=KRNAsset(asset), start_date, end_date=None, contexts=None, description=None)`; `end_date` omitted means a point in time and the wire `payload.end_date` is then `start_date` (a received insight always has `end_date`); a `description` over 256 characters is truncated by the builder. `app.publish(Insight(...))` sends a `DataTagMsg`, which is what lands in `harness.outputs` (`payload.tag_name`, `.start_date`, `.end_date`, `.contexts`, `.description`).
- `insight.acceptance` is set by the platform (`InsightAcceptance.ACCEPTED`, `SNOOZED` while the tag is snoozed for the asset, `None` when unset): not a constructor argument, not sent by `to_message()`; `Insight.from_message` fills it from `payload.acceptance`, which is what a test sets on the message it injects. Skip snoozed insights when the app acts on them.
- `on_insight` receives the `Insight` builder, not `DataTagMsg`, and every insight the platform sends regardless of `data_tags.inputs`: filter on `insight.tag_name`. It runs inline in the read loop while `@app.stream` handlers run on their own task: when the order between an insight and a sample matters, `await harness.run_until_idle()` between them. `harness.publish(Insight(...).to_message())` is all an insight input needs; `ManifestBuilder` has no data-tag entries.
- Deprecated names: `DataTag`, `@app.on_data_tag` and `filters.is_data_tag` still work with a `DeprecationWarning` (`on_data_tag` is the same slot as `on_insight`); never use them in new code. The rename stops at the SDK surface: the `app.yaml` key is `data_tags`, the message class `DataTagMsg`, the API accessor `app.api.data_tag` (`list_data_tag`, `acceptance` filter `["accepted"]` / `["snoozed"]`, omitted for all; `kelvin.permission.datatag.read`, [api-permissions.md](../api-permissions.md)).
- The `maintenance` input is this page's example of `on_insight`: when the request says nothing about maintenance or operator insights, drop `data_tags.inputs`, `_maintenance`, `_in_maintenance`, `on_insight` and `TestOnInsight`; an app that silently swallows episodes nobody asked it to swallow is wrong.
- For a low limit flip both comparisons (end above `limit + hysteresis`); to skip short blips, compare `end - episode.start` with a minimum before publishing. An episode still open when the app stops is lost (module state).
