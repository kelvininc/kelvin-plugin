# API permissions and historical data (Python)

The page is [../api-permissions.md](../api-permissions.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
The rows of the main page's permission table are the `app.api.<accessor>` names. Any other method: read the **Permission Required** line of the method's docstring (`python -c "from kelvin.api.client.async_api.<accessor> import <Accessor>; help(<Accessor>.<method>)"`, or the file `kelvin/api/client/async_api/<accessor>.py` in the installed SDK): never guess a permission string.

One `@app.schedule` (or a minutes-scale `@app.timer`) calls one `fetch_*` function that holds every `app.api` call, so tests monkeypatch that function and never touch the client. Here: each hour compared with the same hour over the previous 7 days (fetched once, then only the new hour), a drop below a per-asset fraction of that baseline flagged on change.

```python
"""Baseline compare SmartApp: hourly means from the timeseries API against the same hour on past days."""

from __future__ import annotations

from datetime import datetime, timedelta

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import Boolean, String

app = KelvinApp()

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
BASELINE_DAYS = 7
MIN_BASELINE_DAYS = 3  # fewer same-hour means than this is no baseline: a new asset waits instead of flagging

_hourly_means: dict[tuple[str, str], dict[datetime, float]] = {}  # (asset, stream) -> {hour start: mean}
_fetched_until: dict[tuple[str, str], datetime] = {}  # (asset, stream) -> end of the range already fetched
_last_state: dict[str, bool] = {}  # asset -> last published flag: the outputs change only when the decision does


async def fetch_hourly_means(asset: str, stream: str, start: datetime, end: datetime) -> dict[datetime, float]:
    """Hourly means of `stream` over [start, end), aggregated server-side. The only function that touches app.api."""
    series = await app.api.timeseries.get_timeseries_range(
        data={
            "selectors": [{"resource": f"krn:ad:{asset}/{stream}"}],
            "start_time": start,
            "end_time": end,
            "agg": "mean",  # enum.TimeseriesAgg: mean, sum, max, min, count, first, last, median, stddev, ...
            "time_bucket": "1h",  # us/ms/s/m/h only; buckets align to the clock
            "fill": "none",
        }
    )
    return {p.timestamp: float(p.payload) async for p in series if isinstance(p.payload, (int, float))}


async def _update_history(asset: str, stream: str, hour_end: datetime) -> dict[datetime, float]:
    """The hourly means this asset needs: fetched once for the baseline, then only the new hours."""
    key = (asset, stream)
    oldest = hour_end - HOUR - BASELINE_DAYS * DAY  # the same hour, BASELINE_DAYS days before the hour judged
    means = _hourly_means.setdefault(key, {})
    start = max(_fetched_until.get(key, oldest), oldest)  # first run: 7 days + 1 hour; later: the new hour(s)
    if start < hour_end:
        means.update(await fetch_hourly_means(asset, stream, start, hour_end))
        _fetched_until[key] = hour_end  # only after a successful fetch: a failed range is fetched again
    for hour in [h for h in means if h < oldest]:
        del means[hour]
    return means


# The schedule is fixed at import time. Five minutes past the hour, so late samples of the hour are stored.
@app.schedule(cron="5 * * * *", timezone="UTC", name="compare_with_baseline")
async def compare_with_baseline() -> None:
    stream = str(app.app_configuration.get("source_stream", "production_rate"))
    hour_end = app.clock.now().replace(minute=0, second=0, microsecond=0)  # app.clock, never datetime.now()
    hour_start = hour_end - HOUR  # the hour that just ended
    for asset in list(app.assets):
        try:
            means = await _update_history(asset, stream, hour_end)
        except Exception:  # one asset's failed fetch must not skip the others; retried next run
            logger.error("history fetch failed", asset=asset, stream=stream, exc_info=True)
            continue

        current = means.get(hour_start)
        same_hour = [means[h] for h in (hour_start - d * DAY for d in range(1, BASELINE_DAYS + 1)) if h in means]
        if current is None or len(same_hour) < MIN_BASELINE_DAYS:
            logger.warning("not enough history", asset=asset, stream=stream, hour=hour_start, days=len(same_hour))
            continue
        baseline = sum(same_hour) / len(same_hour)
        fraction = float(app.assets[asset].parameters.get("min_baseline_fraction", 0.8))
        dropped = current < fraction * baseline

        logger.info("baseline compared", asset=asset, current=current, baseline=baseline, dropped=dropped)
        if _last_state.get(asset) == dropped:
            continue  # unchanged, nothing to publish
        _last_state[asset] = dropped

        ts = hour_start  # the outputs describe the hour that just ended, not the moment it was evaluated
        await app.publish(
            Boolean(resource=KRNAssetDataStream(asset, "production_drop_alert"), payload=dropped, timestamp=ts)
        )
        relation = "below" if dropped else "back above"
        text = f"{stream} {current:.1f} {relation} {fraction:.0%} of the {BASELINE_DAYS}-day baseline {baseline:.1f}"
        await app.publish(
            String(resource=KRNAssetDataStream(asset, "production_drop_message"), payload=text, timestamp=ts)
        )


if __name__ == "__main__":
    app.run()
```

Other reads, same `data={...}` style; `sort_by=[...]`, `direction="desc"` where the docstring lists them. Results are models under `kelvin.api.client.model` (`responses`, `type`, `enum`); request fields come from `requests`: inspect the model the signature names, never invent a field, an enum value or a payload shape. The table uses these names (`type` shadows the builtin, hence the alias):
```python
from kelvin.api.client.model import enum, manifest, responses, type as type_
```

| `app.api.<accessor>.<method>(...)` | Returns (fields) |
| --- | --- |
| `timeseries.get_timeseries_last(data={"selectors": [{"resource": "krn:ad:<asset>/<stream>"}]})`: a one-time bootstrap at startup, live values then arrive through `@app.stream` | `list[responses.TimeseriesLastGet]`: `resource`, `last_value`, `last_timestamp`, `data_type` |
| `timeseries.get_timeseries_range(data={"start_time", "end_time", "selectors", "agg", "time_bucket", "fill"})` | `AsyncKIterator[responses.TimeseriesRangeGet]`: `resource`, `timestamp`, `payload`; `await series.to_df(datastreams_as_column=True)` needs `[ai]` |
| `control_change.get_control_change_last(data={"resources": [...], "states": ["applied", "sent"]})` · `list_control_changes(data={"resources", "states"})` · `get_control_change_range(data={"start_date", "end_date", "resources"})` · `get_control_change(control_change_id=...)` | `list[responses.ControlChangeGet]`: `id`, `resource`, `payload`, `last_state` (`enum.ControlChangeState`), `timestamp`, `created_by` |
| `recommendation.get_recommendation_last(data={"resources": ["krn:asset:<asset>"], "states": ["pending", "accepted"]})` · `list_recommendations(...)` · `get_recommendation_range(data={"start_date", "end_date", "resources"})` · `get_recommendation(recommendation_id=...)` | `list[type_.Recommendation]`: `id`, `type`, `type_title`, `resource`, `description`, `state` (`enum.RecommendationState`), `created`, `expiration_date` |
| `data_tag.list_data_tag(data={"start_date", "end_date", "acceptance": ["accepted"]})` (insights keep the data tag names in the API; omit `acceptance` for all, `["snoozed"]` while snoozed) · `get_data_tag(datatag_id=...)` | `list[type_.DataTag]`: `id`, `tag_name`, `resource`, `start_date`, `end_date`, `acceptance` (`enum.DataTagAcceptance`) |
| `custom_actions.list_custom_actions(data={"states": ["pending", "completed"]})` · `get_custom_action(action_id=...)` (plus `payload`) | `list[type_.CustomAction]`: `id`, `type`, `resource`, `state` (`enum.CustomActionState`), `message` |
| `apps.list_apps(app_types=["app"])` · `get_app(app_name=...)` · `get_app_version(app_name=..., app_version=...)` · `list_apps_context(data={"resources": [...]})` | `list[type_.AppShort]` (`name`, `title`, `type`, `latest_version`, `status`) · `responses.AppGet` (`deployment`) · `responses.AppVersionGet` (`flags`, `io`, `parameters`) · `list[type_.AppsResourceContext]` (`resource`, `source`) |
| `app_parameters.list_app_parameters(data={"app_names": ["<app>"], "names": [...]})`: the parameters an app declares, not their values (needs `kelvin.permission.parameter.read`) | `list[type_.AppParameter]`: `app_name`, `name`, `title`, `data_type` (`enum.ParameterType`) |
| `app_workloads.list_workloads(app_names=[...], statuses=["running"])` · `get_workload(workload_name=...)` | `list[type_.WorkloadSummary]` · `responses.WorkloadGet`: `name`, `app_name`, `app_version`, `cluster_name`, `status.state` |

## Configuration and parameters
- `source_stream` (`defaults.configuration`, the form on [../api-permissions.md](../api-permissions.md)) is set at deploy; the schedule reads `app.app_configuration` at each run, so with `flags.enable_runtime_update.configuration: true` a runtime change applies at the next run and the new stream bootstraps its own baseline ([configuration.md](../configuration.md)).
- `min_baseline_fraction` is per asset (`defaults.parameters` where the operator sets nothing), read with `.parameters.get(name, default)` at each evaluation: a runtime parameter update applies at the next run.
- The cadence (`cron="5 * * * *"`) is fixed at import, never a configuration key.

## Test
```python
"""Tests for the baseline-compare SmartApp."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import main
import pytest
from main import app

from kelvin.api.client.async_api.timeseries import Timeseries
from kelvin.api.client.model.responses import TimeseriesRangeGet
from kelvin.application.clock import VirtualClock
from kelvin.krn import KRNAssetDataStream
from kelvin.message import Message
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
START = datetime(2026, 10, 1, 9, 30, tzinfo=timezone.utc)  # the first run fires at 10:05...
FIRST_HOUR = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)  # ...and judges 09:00-10:00

Fetch = Callable[[str, str, datetime, datetime], Awaitable[dict[datetime, float]]]


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_hourly_means", "_fetched_until", "_last_state"):
        monkeypatch.setattr(main, name, {})  # fresh module state per test; the handlers look the names up each call


def _manifest(*assets: str, fraction: float = 0.8) -> ManifestBuilder:
    builder = ManifestBuilder.from_app_yaml(APP_YAML)
    for asset in assets or ("well-01",):
        builder = builder.add_asset(asset, parameters={"min_baseline_fraction": fraction})
    return builder


def _history(values: dict[datetime, float], calls: list[tuple[datetime, datetime]], default: float = 100.0) -> Fetch:
    """A fetch_hourly_means stand-in: `default` for every hour of the range except those in `values`."""

    async def fetch(asset: str, stream: str, start: datetime, end: datetime) -> dict[datetime, float]:
        calls.append((start, end))
        return {start + i * HOUR: values.get(start + i * HOUR, default) for i in range(int((end - start) / HOUR))}

    return fetch


async def _run_hours(harness: KelvinAppTest, hours: int) -> None:
    await harness.run_until_idle()  # let the scheduler task start
    for _ in range(hours):
        await harness.advance_time(seconds=3600)  # cross exactly one hh:05 boundary
        await harness.run_until_idle(timeout=2.0)


def _outputs(harness: KelvinAppTest, stream: str) -> list[Message]:
    return [
        o for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == stream
    ]


def _alerts(harness: KelvinAppTest) -> list[object]:
    return [o.payload for o in _outputs(harness, "production_drop_alert")]


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"compare_with_baseline"}


class TestFetchHourlyMeans:
    @pytest.mark.asyncio
    async def test_posts_one_hourly_mean_query(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bodies: list[object] = []

        async def points() -> AsyncIterator[TimeseriesRangeGet]:
            for hour, mean in ((FIRST_HOUR, 80.0), (FIRST_HOUR + HOUR, None)):  # a bucket without a mean is skipped
                yield TimeseriesRangeGet(
                    resource=KRNAssetDataStream("well-01", "production_rate"), timestamp=hour, payload=mean
                )

        async def get_timeseries_range(data: dict[str, Any]) -> AsyncIterator[TimeseriesRangeGet]:
            request = await Timeseries.get_timeseries_range(data=data, _dry_run=True)  # the body the client would POST
            bodies.append(request["data"])
            return points()

        fake_api = SimpleNamespace(timeseries=SimpleNamespace(get_timeseries_range=get_timeseries_range))
        monkeypatch.setattr(app, "_api", fake_api)  # what `app.api` returns once initialised
        start, end = FIRST_HOUR - 7 * DAY, FIRST_HOUR + HOUR

        assert await main.fetch_hourly_means("well-01", "production_rate", start, end) == {FIRST_HOUR: 80.0}
        assert bodies == [
            {
                "selectors": [{"resource": "krn:ad:well-01/production_rate"}],
                "start_time": "2026-09-24T09:00:00.000000Z",
                "end_time": "2026-10-01T10:00:00.000000Z",
                "agg": "mean",
                "time_bucket": "1h",
                "fill": "none",
            }
        ]


class TestCompareWithBaseline:
    @pytest.mark.asyncio
    async def test_bootstraps_seven_days_then_fetches_only_the_new_hour(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[datetime, datetime]] = []
        monkeypatch.setattr(main, "fetch_hourly_means", _history({}, calls))

        async with KelvinAppTest(app, manifest=_manifest().build(), clock=VirtualClock(start_time=START)) as harness:
            await _run_hours(harness, 3)

        assert calls == [
            (FIRST_HOUR - 7 * DAY, FIRST_HOUR + HOUR),  # once: the 7 days the baseline needs + the hour judged
            (FIRST_HOUR + HOUR, FIRST_HOUR + 2 * HOUR),
            (FIRST_HOUR + 2 * HOUR, FIRST_HOUR + 3 * HOUR),
        ]

    @pytest.mark.asyncio
    async def test_flags_a_drop_below_the_fraction_only_on_change(self, monkeypatch: pytest.MonkeyPatch) -> None:
        hours = {FIRST_HOUR: 70.0, FIRST_HOUR + HOUR: 60.0, FIRST_HOUR + 2 * HOUR: 95.0}
        monkeypatch.setattr(main, "fetch_hourly_means", _history(hours, []))

        async with KelvinAppTest(app, manifest=_manifest().build(), clock=VirtualClock(start_time=START)) as harness:
            await _run_hours(harness, 3)

        assert _alerts(harness) == [True, False]  # the second drop is unchanged state: nothing published
        alert, message = _outputs(harness, "production_drop_alert")[0], _outputs(harness, "production_drop_message")[0]
        assert message.payload == "production_rate 70.0 below 80% of the 7-day baseline 100.0"
        assert alert.timestamp == message.timestamp == FIRST_HOUR  # stamped with the hour judged

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("current", "fraction"), [(80.0, 0.8), (70.0, 0.5)], ids=["exactly-the-fraction", "per-asset-fraction"])
    async def test_at_or_above_the_fraction_is_not_a_drop(self, current: float, fraction: float, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(main, "fetch_hourly_means", _history({FIRST_HOUR: current}, []))  # baseline 100

        async with KelvinAppTest(app, manifest=_manifest(fraction=fraction).build(), clock=VirtualClock(start_time=START)) as harness:
            await _run_hours(harness, 1)

        assert _alerts(harness) == [False]  # `<` not `<=`; the asset's own fraction

    @pytest.mark.asyncio
    async def test_too_few_baseline_days_publishes_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def two_days(asset: str, stream: str, start: datetime, end: datetime) -> dict[datetime, float]:
            means = await _history({FIRST_HOUR: 70.0}, [])(asset, stream, start, end)
            return {h: v for h, v in means.items() if h >= FIRST_HOUR - 2 * DAY}  # 2 days only

        monkeypatch.setattr(main, "fetch_hourly_means", two_days)

        async with KelvinAppTest(app, manifest=_manifest().build(), clock=VirtualClock(start_time=START)) as harness:
            await _run_hours(harness, 1)

        assert harness.outputs == []  # a drop against 2 days is no drop: below MIN_BASELINE_DAYS

    @pytest.mark.asyncio
    async def test_failed_fetch_skips_only_that_asset_and_is_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []
        history = _history({FIRST_HOUR: 70.0, FIRST_HOUR + HOUR: 70.0}, [])

        async def fail_once(asset: str, stream: str, start: datetime, end: datetime) -> dict[datetime, float]:
            calls.append(asset)
            if len(calls) == 1:
                raise RuntimeError("API unavailable")
            return await history(asset, stream, start, end)

        monkeypatch.setattr(main, "fetch_hourly_means", fail_once)

        async with KelvinAppTest(app, manifest=_manifest("well-01", "well-02").build(), clock=VirtualClock(start_time=START)) as harness:
            await _run_hours(harness, 2)

        assert calls == ["well-01", "well-02", "well-01", "well-02"]  # well-02 still ran; well-01 bootstraps again next run
        assert [(o.resource.asset, o.timestamp) for o in _outputs(harness, "production_drop_alert")] == [("well-02", FIRST_HOUR), ("well-01", FIRST_HOUR + HOUR)]
```

## Rules
- `app.api` is the Kelvin API client (`kelvin.api.client.AsyncClient`), created on first use from the platform-injected credentials. The increment since the previous evaluation is `_fetched_until` above.
- Off the platform `app.api` is an `UnavailableApiClient`: the first attribute access raises `UnavailableApiClientError`. Keep every call in one function and `monkeypatch.setattr(main, "fetch_hourly_means", fake)` in tests; one test checks the request body with `_dry_run=True` on the client method (`app._api` is what `app.api` returns once initialised).
- `get_timeseries_range` returns an `AsyncKIterator` (`async for p in series`); `get_timeseries_last` returns a list. Request fields come from `kelvin.api.client.model.requests.TimeseriesRangeGet` (`agg` values in `enum.TimeseriesAgg`).
- A call that must not end the schedule run goes in `try/except (APIError, ResponseError)` from `kelvin.api.base.error` (an API-level failure, an unexpected response shape), plus `except Exception` for network failures; log with `exc_info=True`.
- Variants: `BASELINE_DAYS` and `MIN_BASELINE_DAYS` set the baseline length and how many same-hour means make one (a new asset waits that many days); flip `<` to `>` (and the default fraction above 1) to flag a rise. A daily report over yesterday's history is the same read on a `@app.schedule`.
