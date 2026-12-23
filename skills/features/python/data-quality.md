# Data quality (Python)

The page is [../data-quality.md](../data-quality.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
A `@app.stream` handler publishes a stream-level score per sample; an `@app.task` consumes platform metrics through `app.stream_filter(filters.is_data_quality_message)` and publishes an asset-level score. A quality message is a `Number` whose resource is a quality KRN.

```python
"""Data quality score SmartApp."""

from __future__ import annotations

from kelvin.application import KelvinApp, filters
from kelvin.krn import KRNAssetDataQuality, KRNAssetDataStreamDataQuality
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Number

app = KelvinApp()


@app.stream(inputs=["temperature"])
async def score_temperature(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    limit = float(app.assets[asset].parameters.get("max_temperature", 80.0))
    confidence = 1.0 if 0.0 <= float(msg.payload) <= limit else 0.0
    await app.publish(
        Number(
            resource=KRNAssetDataStreamDataQuality(asset, "temperature", "temperature_confidence"),
            payload=confidence,
            timestamp=msg.timestamp,  # the score describes the sample, not the moment it was processed
        )
    )


@app.task
async def watch_stale_flags() -> None:
    # Quality inputs never reach @app.stream (their resource is not an asset/datastream pair):
    # consume them from a filtered stream inside a task.
    async for msg in app.stream_filter(filters.is_data_quality_message):
        if (
            not filters.is_asset_data_stream_quality_message(msg)
            or msg.resource.data_quality != "kelvin_stale_detection"
        ):
            continue
        try:
            asset = msg.resource.asset
            stale = float(msg.payload) > 0  # assumption: non-zero means the platform flagged the stream stale
            logger.info("stale detection", asset=asset, stream=msg.resource.data_stream, stale=stale)
            await app.publish(
                Number(
                    resource=KRNAssetDataQuality(asset, "asset_confidence"),
                    payload=0.0 if stale else 1.0,
                    timestamp=msg.timestamp,
                )
            )
        except Exception:  # an exception that escapes an @app.task ends it for good: skip this message only
            logger.error("stale flag skipped", exc_info=True)


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
`max_temperature` is read with `app.assets[asset].parameters.get(name, default)` at each sample.

## Test
```python
"""Tests for the data-quality-score SmartApp."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from main import app

from kelvin.krn import KRNAssetDataQuality, KRNAssetDataStream, KRNAssetDataStreamDataQuality
from kelvin.message import Message, Number, String
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
SAMPLE_TIME = datetime(2026, 10, 1, 8, tzinfo=timezone.utc)


def _manifest(limit: float = 80.0) -> ManifestBuilder:
    # Inputs, outputs and data quality metrics come straight from app.yaml.
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", parameters={"max_temperature": limit})


async def _publish(harness: KelvinAppTest, *messages: Number | String) -> None:
    await harness.publish_batch(messages)
    await harness.run_until_idle()  # deliveries land before the assertions


def _temperature(value: float) -> Number:
    return Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=value, timestamp=SAMPLE_TIME)


def _platform_metric(name: str, value: float) -> Number:
    # A platform quality input is a Number whose resource is a quality KRN.
    return Number(resource=KRNAssetDataStreamDataQuality("pump-001", "temperature", name), payload=value)


def _quality(harness: KelvinAppTest, kind: type[KRNAssetDataQuality | KRNAssetDataStreamDataQuality]) -> list[Message]:
    return [o for o in harness.outputs if isinstance(o.resource, kind)]


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"score_temperature", "watch_stale_flags"}


class TestScoreTemperature:
    @pytest.mark.asyncio
    async def test_scores_each_sample_against_the_limit(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, *(_temperature(v) for v in (50.0, 80.0, 95.0, -1.0)))

        scores = _quality(harness, KRNAssetDataStreamDataQuality)
        assert [o.payload for o in scores] == [1.0, 1.0, 0.0, 0.0]  # the limit itself still scores 1
        assert str(scores[0].resource) == "krn:dqad:temperature_confidence:pump-001/temperature"
        assert scores[0].timestamp == SAMPLE_TIME  # stamped with the sample it scores

    @pytest.mark.asyncio
    async def test_uses_per_asset_limit(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest(limit=100.0).build()) as harness:
            await _publish(harness, _temperature(95.0))

        assert [o.payload for o in _quality(harness, KRNAssetDataStreamDataQuality)] == [1.0]


class TestWatchStaleFlags:
    @pytest.mark.asyncio
    async def test_stale_flag_lowers_asset_confidence_and_clears(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, _platform_metric("kelvin_stale_detection", 1.0))
            await _publish(harness, _platform_metric("kelvin_stale_detection", 0.0))

        confidence = _quality(harness, KRNAssetDataQuality)
        assert [o.payload for o in confidence] == [0.0, 1.0]
        assert confidence[0].resource == KRNAssetDataQuality("pump-001", "asset_confidence")

    @pytest.mark.asyncio
    async def test_other_quality_metrics_are_ignored(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(
                harness,
                _platform_metric("kelvin_outlier_detection", 1.0),
                Number(resource=KRNAssetDataQuality("pump-001", "kelvin_score"), payload=0.2),
            )

        assert harness.outputs == []

    @pytest.mark.asyncio
    async def test_bad_metric_does_not_end_the_task(self) -> None:
        bad = String(
            resource=KRNAssetDataStreamDataQuality("pump-001", "temperature", "kelvin_stale_detection"), payload="n/a"
        )
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _publish(harness, bad)  # float("n/a") raises inside the task
            await _publish(harness, _platform_metric("kelvin_stale_detection", 1.0))

        assert [o.payload for o in _quality(harness, KRNAssetDataQuality)] == [0.0]
```

## Rules
- Importers and exporters: `ImporterConfig` and `ExporterConfig` carry the same `data_quality` model; an importer publishes a quality `Number` with `app.publish` from its own loop and reads quality inputs from `app.stream_filter(filters.is_data_quality_message)` as above ([importer-io.md](../importer-io.md)). No platform metric needed: drop `watch_stale_flags` with `data_quality.inputs`.
- Publish with `Number(resource=KRNAssetDataQuality(asset, name), payload=...)` or `KRNAssetDataStreamDataQuality(asset, stream, name)`; wire form `krn:dqasset:<name>:<asset>` and `krn:dqad:<name>:<asset>/<stream>`. `AssetDataQualityMessage` / `AssetDataStreamDataQualityMessage` are typing classes the filters narrow to; calling them does not build a message.
- Consume with `@app.task` + `app.stream_filter(filters.is_data_quality_message)`, narrowing with `filters.is_asset_data_quality_message` / `is_asset_data_stream_quality_message`; `msg.resource.data_quality` is the metric name. `@app.stream(inputs=[...])` never sees quality messages. Catch per message inside the task.
- In tests, filter outputs by `isinstance(o.resource, KRNAssetDataQuality | KRNAssetDataStreamDataQuality)`. `ManifestBuilder.from_app_yaml` declares the `data_quality` block on every asset; without an `app.yaml`, `.add_data_quality_output(name, data_streams=[...])` and `.add_data_quality_input(...)` (no `data_streams` for an asset-level metric). A metric the manifest does not let the app write (another name, the other level, a datastream it does not name, a `kelvin_` name) is an `UndeclaredOutputWarning` once per KRN, like an undeclared output ([testing.md](testing.md)).
