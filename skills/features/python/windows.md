# Windows (tumbling, hopping, rolling) (Python)

The page is [../windows.md](../windows.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
There is no `@app.window` decorator: build the window and iterate `.stream()` inside an `@app.task`.
```python
from datetime import timedelta

import pandas as pd

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import Number

app = KelvinApp()


@app.task
async def window_stats() -> None:
    window = timedelta(seconds=int(app.app_configuration.get("window_seconds", 60)))
    # Variants: app.hopping_window(window_size=window, hop_size=timedelta(seconds=10), inputs=[...])
    #           app.rolling_window(count_size=20, slide=5, inputs=[...])  # count-based, no pre-fill
    async for asset, df in app.tumbling_window(window_size=window, inputs=["pressure"]).stream():
        try:
            if df.empty:
                continue
            mean = float(df["pressure"].mean())  # columns are the input names; mean() skips NaN
            maximum = float(df["pressure"].max())
            if pd.isna(mean) or pd.isna(maximum):
                continue
            logger.info("window stats", asset=asset, mean=mean, max=maximum, points=len(df))
            await app.publish(Number(resource=KRNAssetDataStream(asset, "pressure_mean"), payload=mean))
            await app.publish(Number(resource=KRNAssetDataStream(asset, "pressure_max"), payload=maximum))
        except Exception:  # per window: an exception escaping the task would end it for good
            logger.error("window skipped", asset=asset, exc_info=True)


if __name__ == "__main__":
    app.run()
```

Windows yield DataFrames, so the runtime dependency needs the `[ai]` extra:
```toml
# pyproject.toml: windows yield DataFrames, so the runtime dependency needs the [ai] extra
dependencies = ["kelvin-python-sdk[ai]"]
```

## Configuration and parameters
`window_seconds` is read once, when the task builds the window (the queue is created once): an edit applies on the next deploy or restart.

## Test
```python
from datetime import timedelta
from pathlib import Path

import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
WINDOW = 10


def _manifest() -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).set_configuration({"window_seconds": WINDOW}).add_asset("comp-01")


def _payloads(harness: KelvinAppTest, stream: str) -> list[object]:
    return [o.payload for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == stream]


def test_handlers_registered() -> None:
    assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"window_stats"}


@pytest.mark.asyncio
async def test_publishes_mean_and_max_per_window() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        now = harness.clock.now()
        for i, value in enumerate((10.0, 20.0, 30.0), start=1):  # timestamps inside the first window
            await harness.publish(
                Number(resource=KRNAssetDataStream("comp-01", "pressure"), payload=value, timestamp=now + timedelta(seconds=i))
            )
        await harness.run_until_idle(timeout=WINDOW + 5)  # above window_size: the first window closes
    assert _payloads(harness, "pressure_mean") == [20.0]
    assert _payloads(harness, "pressure_max") == [30.0]


@pytest.mark.asyncio
async def test_empty_window_publishes_nothing() -> None:
    async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
        await harness.run_until_idle(timeout=WINDOW + 5)
    assert harness.outputs == []
```

## Rules
- A window, `fetch_pre_fill` or `.to_df(` needs `kelvin-python-sdk[ai]` in `pyproject.toml` (run `uv lock` after the change): without the extra the SDK raises `ImportError: missing requirements to use this feature` when a window is used. `pre_fill=True` needs the permission on the main page; every `inputs=[...]` name is declared.
- Signatures: `tumbling_window(window_size: timedelta, assets=None, inputs=None, round_to=None, pre_fill=None)`; `hopping_window(window_size, hop_size, assets=None, inputs=None, round_to=None, pre_fill=None)`; `rolling_window(count_size: int, assets=None, inputs=None, round_to=None, slide=1)`. `assets` / `inputs` default to everything configured; always pass `inputs=[...]`.
- Cadence: a time window first yields `window_size` after the task starts, then every `window_size` (tumbling) or `hop_size` (hopping); `.stream(window_start=...)` aligns the first boundary. A rolling window yields when an asset has `count_size` messages, then drops the oldest `slide`.
- The DataFrame has a UTC `DatetimeIndex` and one column per input. With several inputs each row holds NaN for the inputs with no value at that timestamp: aggregate per column (`.mean()`, `.max()` skip NaN) or pass `round_to=timedelta(seconds=1)` so timestamps snap to a step and the streams merge into one row; `df.dropna()` on the whole frame silently loses data. Guard `df.empty` and `pd.isna(...)` on every result.
- Dropped with a warning log only: messages for assets or inputs the window was not built with, and messages older than the current window start.
- An asset is yielded only once it has data (pre-fill or live); from then on every window yields it, with an empty DataFrame when nothing arrived.
- `pre_fill=True` (tumbling and hopping only): on the first `stream()` call the window fetches `[start - window_size, start)` from the timeseries API for its assets and inputs (IO names resolved to the mapped datastreams; columns come back as IO names) and yields that window at once. A live message that reaches the window before the first yield with the same timestamp as a fetched row replaces it. A failed or empty fetch logs `Failed to fetch pre-fill data from timeseries API` and the window starts empty: the app does not crash, so add the permission in the same change. From the second window on, each window is emitted one `hop_size` after it closes (tumbling: the second yield `2 × window_size` after start, then every `window_size`): size test timeouts for that extra hop.
- `await app.fetch_pre_fill(window_size, *, assets=None, inputs=None, end_time=None) -> dict[str, pd.DataFrame]` is the same fetch without a window, to seed state at start: keyed by asset, one column per IO name, indexed by `timestamp`; an asset with no data is absent, the result is `{}` on any failure. `end_time` defaults to the real `datetime.now(UTC)`, so pass `end_time=app.clock.now()`. It needs `[ai]` and `kelvin.permission.storage.read` under `api_permissions`, like `pre_fill=True`; validate does not read the code, so it checks neither.
  ```python
  from datetime import timedelta

  import pandas as pd

  from kelvin.application import KelvinApp

  app = KelvinApp()
  _baseline: dict[str, float] = {}


  @app.task
  async def seed_baseline() -> None:
      history = await app.fetch_pre_fill(timedelta(hours=1), inputs=["pressure"], end_time=app.clock.now())
      for asset, df in history.items():
          mean = df["pressure"].mean()
          if not pd.isna(mean):
              _baseline[asset] = float(mean)
  ```
- Tests: publish every input with an explicit `timestamp=` inside the window, then one `run_until_idle(timeout=window_size + margin)`; a second window needs a second call; set the window size through `set_configuration({...})` so tests run on a short window. For pre-fill, `monkeypatch.setattr(app, "fetch_pre_fill", fake)` with `async def fake(window_size, *, assets=None, inputs=None, end_time=None)` returning `{"comp-01": pd.DataFrame({"pressure": [42.0]}, index=pd.DatetimeIndex([end_time - timedelta(seconds=5)], name="timestamp"))}`; it serves `pre_fill=True` and direct calls, and the first window is in `harness.outputs` after `run_until_idle(timeout=0.5)`. Without the fake the harness has no API: the fetch fails and the window starts empty.
