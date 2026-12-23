# Process apps: logic over connected assets (Python)

The page is [../process.md](../process.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Boolean, Number

app = KelvinApp()

_levels: dict[str, float] = {}  # last level of each tank, by asset name


@app.stream(manifest_names=["source_tank"], inputs=["level"])
async def track_level(msg: AssetDataMessage) -> None:
    tank = msg.resource.asset
    level = float(msg.payload)
    _levels[tank] = level
    process = app.process  # ProcessInfo: the Process, its bound assets and the connections between them

    # The pumps this tank feeds, directly or through other assets: worked out by the platform at deploy.
    for pump in process.downstream(tank, manifest_name="pump"):
        feed = KRNAssetDataStream(pump.name, "feed_level")
        await app.publish(Number(resource=feed, payload=level, timestamp=msg.timestamp))

    # The Process can transfer once every tank has reported a level at or above the minimum.
    minimum = float(process.parameters.get("minimum_level", 20.0))
    tanks = process.assets_of("source_tank")
    ready = all(_levels.get(t.name, float("-inf")) >= minimum for t in tanks)
    logger.info("tank level", tank=tank, tank_level=level, minimum=minimum, transfer_ready=ready)
    # `transfer_ready` is a datastream of the Process, not of an asset: publish on its own resource.
    transfer_ready = process.datastreams["transfer_ready"].resource
    await app.publish(Boolean(resource=transfer_ready, payload=ready, timestamp=msg.timestamp))


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
`app.process.parameters` holds the root parameters (one value for the Process); `app.assets[name].parameters` the ones a node declares, per asset. Both are read at decision time, so an edit applies to the next message. `@app.on_process_change` is called with `(new, old)` when a later manifest changes the Process (an asset bound or unbound, a connection, a property, a root parameter); `@app.on_asset_change` still fires per asset.

## Test
```python
from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream, KRNProcessDataStream
from kelvin.message import Number
from kelvin.testing import KelvinAppTest, ManifestBuilder, MockAsset, MockProcess, MockRelationship, ProcessBindingError

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"

# A tank that reaches two pumps through a valve the app does not bind, and a second tank that feeds one of them.
PLANT = MockProcess(
    name="transfer",
    parameters={"minimum_level": 30},
    assets=[
        MockAsset(name="tank-01", manifest_name="source_tank"),
        MockAsset(name="tank-02", manifest_name="source_tank"),
        MockAsset(name="pump-01", manifest_name="pump"),
        MockAsset(name="pump-02", manifest_name="pump"),
    ],
    relationships=[
        MockRelationship(source="tank-01", target="valve-07", type="feeds"),
        MockRelationship(source="valve-07", target="pump-01", type="feeds"),
        MockRelationship(source="valve-07", target="pump-02", type="feeds"),
        MockRelationship(source="tank-02", target="pump-02", type="feeds"),
    ],
)


@pytest.fixture(autouse=True)
def _state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_levels", {})


def _feeds(harness: KelvinAppTest) -> list[tuple[str, object]]:
    return [(o.resource.asset, o.payload) for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream)]


def _ready(harness: KelvinAppTest) -> list[object]:
    return [o.payload for o in harness.outputs if isinstance(o.resource, KRNProcessDataStream)]


async def _level(harness: KelvinAppTest, tank: str, value: float) -> None:
    await harness.publish(Number(resource=KRNAssetDataStream(tank, "level"), payload=value))
    await harness.run_until_idle()


def test_handlers_registered() -> None:
    assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"track_level"}


@pytest.mark.asyncio
async def test_smallest_process_that_fits() -> None:
    # No Process given: one asset per node (`source_tank-1`, `pump-1`) and one direct relationship per requirement.
    async with KelvinAppTest(app, manifest=ManifestBuilder.from_app_yaml(APP_YAML).build()) as harness:
        assert [a.name for a in app.process.assets_of("pump")] == ["pump-1"]
        await _level(harness, "source_tank-1", 19.9)
        await _level(harness, "source_tank-1", 20.0)  # the default minimum, inclusive

    assert _feeds(harness) == [("pump-1", 19.9), ("pump-1", 20.0)]
    assert _ready(harness) == [False, True]


@pytest.mark.asyncio
async def test_each_tank_feeds_only_the_pumps_it_reaches() -> None:
    manifest = ManifestBuilder.from_app_yaml(APP_YAML, process=PLANT).build()
    async with KelvinAppTest(app, manifest=manifest) as harness:
        assert sorted(app.process.assets) == ["pump-01", "pump-02", "tank-01", "tank-02"]  # the valve is not bound
        assert app.process.is_connected("tank-01", "pump-01") and not app.process.is_connected("tank-02", "pump-01")
        assert not app.process.is_connected("tank-01", "pump-01", direct=True)  # only through the valve
        await _level(harness, "tank-01", 42.0)
        await _level(harness, "tank-02", 25.0)
        await _level(harness, "tank-02", 30.0)

    assert _feeds(harness) == [("pump-01", 42.0), ("pump-02", 42.0), ("pump-02", 25.0), ("pump-02", 30.0)]
    # not ready until every tank has reported, then held back by tank-02 under the Process's minimum of 30
    assert _ready(harness) == [False, False, True]


def test_a_process_that_does_not_fit_is_refused() -> None:
    backwards = MockProcess(
        name="transfer",
        assets=[MockAsset(name="tank-01", manifest_name="source_tank"), MockAsset(name="pump-01", manifest_name="pump")],
        relationships=[MockRelationship(source="pump-01", target="tank-01", type="feeds")],  # the wrong way round
    )
    with pytest.raises(ProcessBindingError) as refused:
        ManifestBuilder.from_app_yaml(APP_YAML, process=backwards)

    assert {f.reason for f in refused.value.failures} == {"relationship"}  # one failure per asset left unconnected
```

## Rules
- `app.process` is a `ProcessInfo`, new at each manifest; it raises `RuntimeError` before connect and on an app that is not `type: process`. `app.assets` holds the bound assets, as in a SmartApp; `AssetInfo.manifest_name` is the node.

  | `ProcessInfo` | Gives |
  | --- | --- |
  | `name`, `title`, `properties`, `parameters`, `resource` | the Process; `resource` is its `KRNProcess`, for a recommendation, insight or custom action about it |
  | `datastreams[io_name].resource` | the `KRNProcessDataStream` of a root datastream, to publish on |
  | `assets`, `manifest_names`, `assets_of(node)`, `asset_of(node)` | the bound assets; `asset_of` raises `LookupError` unless the node has exactly one |
  | `relationships`, `relationships_from/to(asset)`, `relationships_between(a, b)` | the connections as sent: `source`, `target`, `indirect`, `type`, `properties` |
  | `downstream(asset)`, `upstream(asset)`, `neighbors(asset)`, `is_connected(a, b)` | the connected assets; `type=`, `direct=True` and `manifest_name=` narrow them |
- **No traversal.** The lookups read the list the platform sent and never chain it: with tank to valve to pump, the pump is downstream of the tank only because the requirement has `allow_indirect`. An indirect connection has no type and no properties; `type="feeds"` therefore keeps direct ones only. An untyped direct relationship has `type` `None`.
- **Node filter.** `@app.stream(manifest_names=[...], inputs=[...])` (and the windows) delivers the inputs of the assets bound to those nodes. The set is resolved once, when the stream or window starts, as with `assets=`: an asset bound to the node by a later update is delivered after the app restarts (`@app.on_process_change` says when the Process changes).
- **Two kinds of datastream.** An asset datastream is published on `KRNAssetDataStream(asset, name)`. A root one never is: take `process.datastreams[name].resource`. Root inputs arrive in `@app.on_process_input` as a `ProcessDataMessage` (`msg.resource.process`, `.data_stream`), not in `@app.stream`. A root datastream under `control_changes.inputs` arrives in `@app.on_control_change` instead, with the assets' control changes: tell it by `isinstance(msg.resource, KRNProcessDataStream)` and acknowledge with `ControlAck.of(msg, state)`, as for an asset's.
- **Data quality of the Process.** Publish `Number(resource=KRNProcessDataQuality(app.process.name, name), ...)` or `KRNProcessDataStreamDataQuality(app.process.name, stream, name)` (`kelvin.krn`). Consume in an `@app.task` from `app.stream_filter(filters.is_process_data_quality_message)` or `filters.is_process_data_stream_quality_message`; `filters.is_data_quality_message` matches the assets' data quality only.
- **Outputs about the Process.** `Recommendation(resource=app.process.resource, ...)`, `Insight` and `CustomAction` take the Process the same way; a root parameter is written with `ProcessParameter(resource=app.process.resource, name=..., value=...)` inside `AppParameters`.
- **Tests.** `ManifestBuilder.from_app_yaml(APP_YAML)` builds the smallest Process that fits; `process=` takes a `MockProcess` or the path of a `process.yaml`. Either is bound as the platform binds it: a Process that does not fit raises `ProcessBindingError`, whose `failures` carry `reason` (`not_in_process`, `unknown_manifest`, `count`, `asset_type`, `property`, `relationship`), `manifest_name` and `asset`. An asset that appears only as the end of a relationship is unbound.
