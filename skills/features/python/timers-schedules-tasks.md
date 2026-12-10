# Timers, schedules and tasks (Python)

The page is [../timers-schedules-tasks.md](../timers-schedules-tasks.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import Number, String

app = KelvinApp()
_beats: dict[str, int] = {}


@app.timer(interval=60)  # seconds; first fire one interval after connect
async def heartbeat() -> None:
    for asset in list(app.assets):  # handlers take no arguments: iterate app.assets, never hard-code one
        _beats[asset] = _beats.get(asset, 0) + 1
        await app.publish(Number(resource=KRNAssetDataStream(asset, "heartbeat"), payload=float(_beats[asset])))


@app.schedule(every="day", at="08:00", timezone="UTC")  # or cron="0 8 * * *"; every/at and cron are exclusive
async def daily_report() -> None:
    day = app.clock.now().date().isoformat()  # app.clock, never datetime.now(): tests run on a virtual clock
    for asset in list(app.assets):
        await app.publish(String(resource=KRNAssetDataStream(asset, "daily_report"), payload=f"report {day}"))


@app.task
async def uptime() -> None:
    started = app.clock.now()
    while True:
        await app.clock.sleep(60)  # virtual under the harness; asyncio.sleep is real time
        try:
            seconds = (app.clock.now() - started).total_seconds()
            for asset in list(app.assets):
                await app.publish(Number(resource=KRNAssetDataStream(asset, "uptime_seconds"), payload=seconds))
        except Exception:  # per iteration: one failure skips a cycle instead of ending the task
            logger.error("uptime cycle failed", exc_info=True)


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
`interval=`, `every=`, `at=`, `cron=` and `timezone=` are fixed at import time (`app.app_configuration` raises before connect). A cadence the operator tunes is a `@app.task` loop that re-reads `app.app_configuration.get("poll_interval_seconds", 60)` each cycle and sleeps with `await app.clock.sleep(seconds)` ([configuration.md](../configuration.md)); a per-asset cadence reads `app.assets[asset].parameters` the same way ([parameters.md](../parameters.md)).

## Test
```python
from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
ONE_DAY = 24 * 3600


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_beats", {})


def _manifest() -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-01")


def _payloads(harness: KelvinAppTest, stream: str) -> list[object]:
    return [o.payload for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == stream]


def test_handlers_registered() -> None:
    assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"heartbeat", "daily_report", "uptime"}


@pytest.mark.asyncio
async def test_timer_fires_once_per_interval() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        await harness.run_until_idle(timeout=61)  # timeout above the 60 s interval: one fire
        assert _payloads(harness, "heartbeat") == [1.0]
        await harness.run_until_idle(timeout=61)  # one more interval
    assert _payloads(harness, "heartbeat") == [1.0, 2.0]


@pytest.mark.asyncio
async def test_schedule_fires_once_per_day() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        await harness.run_until_idle()  # let the scheduler start and compute its next fire
        await harness.advance_time(seconds=ONE_DAY)  # cross exactly one 08:00 boundary
        await harness.run_until_idle(timeout=2.0)
    assert len(_payloads(harness, "daily_report")) == 1


@pytest.mark.asyncio
async def test_task_loop_advances_on_the_virtual_clock() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        await harness.run_until_idle(timeout=61)
    assert _payloads(harness, "uptime_seconds") == [60.0]
```

## Rules
- `timezone` must be a valid IANA name and `at` is required with `every`: `ValueError` at import, so `pytest` fails on `from main import app`. `interval` must be > 0, checked when the timer starts after connect: it logs `interval must be positive` and never fires.
- A timer or schedule never runs twice at once. A timer handler that outlasts `interval` logs `Timer is overlapping` and fires again about one `interval` after it returns; a schedule handler that outlasts the next match skips it (`Scheduler skipping missed tick`).
- The first timer fire is one `interval` after connect, never at start; a schedule's first fire is the next match after connect (matches in the past are skipped, not replayed).
- `name=` (all three) replaces the default key `module.function` in `app.tasks` and in the logs.
- `@app.schedule` parameters (validated at import):

  | Parameter | Value |
  | --- | --- |
  | `every` | `"day"`, `"monday"` … `"sunday"`, `"weekday"` (Mon-Fri), `"weekend"` (Sat, Sun); needs `at` |
  | `at` | `"HH:MM"` or a list (`["09:00", "17:30"]`), 24 h, no duplicates; only with `every` |
  | `cron` | standard 5-field expression (`"*/5 * * * *"`, `"0 9 * * MON-FRI"`); excludes `every` and `at` |
  | `timezone` | IANA name, default `"UTC"`; `at` and `cron` are read in it |
  | `interval` | fire every Nth match (>= 1). With `start_time` the count runs from that instant and survives restarts; without it the first match fires and the count restarts with the app |
  | `start_time` | tz-aware `datetime` anchoring `interval`; a past one is fast-forwarded without replaying, a future one delays the first fire |
  | `name` | key in `app.tasks` and logs |
- Tests: `run_until_idle(timeout=...)` above the largest delay fires timers and clock sleeps; for a schedule call `run_until_idle()` first, then `advance_time(seconds)` across the boundary, then `run_until_idle(timeout=2.0)`. Never `asyncio.sleep` in a test (real time).
