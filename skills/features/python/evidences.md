# Evidences (Python)

The page is [../evidences.md](../evidences.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from __future__ import annotations

from collections import deque
from datetime import timedelta

from kelvin.application import KelvinApp
from kelvin.krn import KRNAsset, KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Recommendation
from kelvin.message.evidences import AggregationTypes, DataExplorer, DataExplorerSelector, LineChart, LineSeries, Markdown

app = KelvinApp()
HISTORY = 20  # samples per asset kept for the chart: bounded, the message is one JSON document
_recent: dict[str, deque[float]] = {}  # asset -> last samples: the chart's data
_open: set[str] = set()  # assets with an open recommendation: one output per excursion


@app.stream(inputs=["motor_speed"])
async def check_speed(msg: AssetDataMessage) -> None:
    asset, speed = msg.resource.asset, float(msg.payload)
    max_speed = float(app.assets[asset].parameters.get("max_speed", 1800.0))
    samples = _recent.setdefault(asset, deque(maxlen=HISTORY))
    samples.append(speed)
    if speed <= max_speed:
        _open.discard(asset)
        return
    if asset in _open:
        return
    _open.add(asset)
    evidences = [
        Markdown(title="Why", markdown=f"Observed **{speed:.0f} rpm**, limit **{max_speed:.0f} rpm**."),
        LineChart(  # a Highcharts config from values the app holds; x_axis / y_axis are free dicts
            title="Motor speed vs limit",
            x_axis={"title": {"text": "sample"}},
            y_axis={"title": {"text": "rpm"}},
            series=[
                LineSeries(name="motor_speed", data=list(samples)),
                LineSeries(name="max_speed", data=[max_speed] * len(samples)),
            ],
        ),
        DataExplorer(  # the platform charts the stored history over the window; the app fetches nothing
            title="Last hour",
            start_time=msg.timestamp - timedelta(hours=1),  # aware datetimes; a naive one is taken as local time
            end_time=msg.timestamp,
            selectors=[
                DataExplorerSelector(resource=KRNAssetDataStream(asset, "motor_speed")),
                DataExplorerSelector(resource=KRNAssetDataStream(asset, "motor_speed"), agg=AggregationTypes.mean, time_bucket="5m"),
            ],
        ),
    ]
    logger.warning("speed above limit", asset=asset, speed=speed)
    await app.publish(
        Recommendation(
            resource=KRNAsset(asset),
            type="speed_reduction",
            description=f"Motor speed {speed:.0f} rpm exceeds {max_speed:.0f} rpm.",
            expiration_date=timedelta(hours=1),
            evidences=evidences,  # any mix of the classes below, in display order
        )
    )


if __name__ == "__main__":
    app.run()
```
Every class (`kelvin.message.evidences`), what the operator sees with the recommendation, and the minimal call. `title` is optional except on `DataExplorer`:

| Class | Wire `type` | The operator sees | Minimal example |
| --- | --- | --- | --- |
| `Markdown` | `markdown` | the text rendered as Markdown | `Markdown(markdown="Observed **1900 rpm**, limit **1800 rpm**.")` |
| `Image` | `image` | the image, with `description` as caption | `Image(url="https://files.example.com/motor-01.png", description="IR camera", timestamp=now)` |
| `IFrame` | `iframe` | the page embedded in a frame | `IFrame(title="Vendor dashboard", url="https://dash.example.com/motor-01")` |
| `LineChart` | `line-chart` | a Highcharts line chart | `LineChart(series=[LineSeries(name="motor_speed", data=[1700.0, 1900.0])], x_axis={...}, y_axis={...})` |
| `BarChart` | `bar-chart` | a Highcharts bar chart | `BarChart(series=[BarSeries(name="oil_rate", data=[100, 120, 95])])` |
| `Dynacard` | `dynacard` | a line chart with the axes preset to position (inch) and load (lbs) | `Dynacard(series=[Series(name="card", data=[[0.0, 12.0], [1.5, 18.0]])])` ( `[position, load]` pairs) |
| `Chart` | `chart` | any other Highcharts config, every option as an extra key | `Chart(title="Custom", **highcharts_options)` |
| `DataExplorer` | `data-explorer` | the platform's data explorer opened on the window with the selected streams | `DataExplorer(title="Last hour", start_time=t0, end_time=t1, selectors=[DataExplorerSelector(resource=KRNAssetDataStream("motor-01", "torque"), agg=AggregationTypes.max, time_bucket="1m")])` |

Imports for the table (`Series`, `BarSeries`, `LineSeries` take `name`, `data`, optional `type`, extra Highcharts keys):
```python
from kelvin.message.evidences import AggregationTypes, BarChart, BarSeries, Chart, DataExplorer, DataExplorerSelector
from kelvin.message.evidences import Dynacard, IFrame, Image, LineChart, LineSeries, Markdown, Series
```

## Configuration and parameters
`max_speed` is read with `.parameters.get(name, default)` at every message; `HISTORY` (the chart depth) and the one-hour `DataExplorer` window are module constants.

## Test
```python
from __future__ import annotations

from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number, RecommendationMsg
from kelvin.message.evidences import DataExplorer, LineChart, Markdown
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_recent", {})  # fresh module state per test
    monkeypatch.setattr(main, "_open", set())


@pytest.mark.asyncio
async def test_recommendation_carries_the_evidences() -> None:
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).add_asset("motor-01", parameters={"max_speed": 1800.0})
    async with KelvinAppTest(app, manifest=manifest.build()) as harness:
        for speed in (1700.0, 1750.0, 1900.0):
            await harness.publish(Number(resource=KRNAssetDataStream("motor-01", "motor_speed"), payload=speed))
        await harness.run_until_idle()
    recs = [o for o in harness.outputs if isinstance(o, RecommendationMsg)]
    assert len(recs) == 1
    evidences = recs[0].payload.evidences  # list of BaseEvidence(type, payload), in the order given
    assert [e.type for e in evidences] == ["markdown", "line-chart", "data-explorer"]
    why, chart, explorer = (e.payload for e in evidences)
    assert isinstance(why, Markdown) and "1900 rpm" in why.markdown
    assert isinstance(chart, LineChart)
    assert [s.name for s in chart.series] == ["motor_speed", "max_speed"]
    assert chart.series[0].data == [1700.0, 1750.0, 1900.0]
    assert chart.model_dump(by_alias=True)["xAxis"] == {"title": {"text": "sample"}}  # camelCase on the wire
    assert isinstance(explorer, DataExplorer)
    assert [str(s.resource) for s in explorer.selectors] == ["krn:ad:motor-01/motor_speed"] * 2
    assert explorer.selectors[1].time_bucket == "5m" and (explorer.end_time - explorer.start_time).total_seconds() == 3600
```

## Rules
- **Platform limit.** `Image.url` and `IFrame.url` are `AnyHttpUrl` (`ValidationError` at construction); `agg` is an `AggregationTypes` member (`count_` for `count`); `DataExplorer` requires `title`, `start_time`, `end_time`, `selectors`. The SDK sets no size limit: bound the chart data with a `deque(maxlen=...)` per asset.
- On the message an evidence is `payload.evidences[i].type` with the object under `.payload`; the harness gives the typed object back (`isinstance(e.payload, LineChart)`).
- Charts are Highcharts configs: `Chart` and its subclasses accept any Highcharts option as an extra key and send snake_case fields camelCase (`x_axis` -> `xAxis`); every chart takes an optional `timestamp`. `LineChart` takes `LineSeries`, `BarChart` takes `BarSeries`, `Dynacard` takes `Series` (`LineSeries` is a `Series` too); `data` is a list of numbers or `[x, y]` pairs. `Dynacard` carries no axis fields: the platform presets them.
- `DataExplorerSelector.resource` is a `KRNAssetDataStream`, or a quality KRN (`KRNAssetDataStreamDataQuality`, `KRNAssetDataQuality`) to show a quality metric ([data-quality.md](../data-quality.md)). `start_time` / `end_time` are serialized RFC 3339 in UTC; a naive datetime is taken as local time, so pass aware ones (`msg.timestamp`, `app.clock.now()`).
