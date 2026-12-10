# Asset properties: platform metadata (Python)

The page is [../asset-properties.md](../asset-properties.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, String

app = KelvinApp()


@app.stream(inputs=["temperature"])
async def check_temperature(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    info = app.assets[asset]  # AssetInfo: properties, parameters, datastreams, title, asset_type_name
    rated = info.properties.get("rated_temperature")  # None when the platform has no value: no app-side default
    if rated is None:
        logger.warning("property not set on the platform, skipping", asset=asset, property="rated_temperature")
        return
    value = float(msg.payload)
    if value > float(rated):  # properties are bool | int | float | str or a list of those: cast
        text = f"{info.title or asset}: temperature {value:.1f} above rated {float(rated):.1f}"
        await app.publish(String(resource=KRNAssetDataStream(asset, "alert_message"), payload=text))


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
The Code reads `app.assets[asset].properties.get(name)` at decision time, so the next message uses the new value; `None` means not set, so log and skip rather than invent a value. `@app.on_asset_change(new, old)` fires for every asset of each later manifest (diff `new.properties != old.properties`) and once with `(None, old)` per asset that left ([parameters.md](../parameters.md) shows the callback).

## Test
```python
from pathlib import Path

import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number, String
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


def _manifest(rated: float | None) -> ManifestBuilder:
    properties = {} if rated is None else {"rated_temperature": rated}
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", properties=properties)


@pytest.mark.asyncio
async def test_uses_the_asset_property() -> None:
    async with KelvinAppTest(app, manifest=_manifest(90.0).build()) as harness:
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
        await harness.run_until_idle()

    assert [o.payload for o in harness.outputs if isinstance(o, String)] == ["pump-001: temperature 95.0 above rated 90.0"]


@pytest.mark.asyncio
async def test_missing_property_skips_the_decision() -> None:
    async with KelvinAppTest(app, manifest=_manifest(None).build()) as harness:
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
        await harness.run_until_idle()

    assert harness.outputs == []


@pytest.mark.asyncio
async def test_runtime_property_edit_applies_to_the_next_message() -> None:
    async with KelvinAppTest(app, manifest=_manifest(90.0).build()) as harness:
        await harness.publish(_manifest(100.0).build())  # a second manifest is a runtime property edit
        await harness.run_until_idle()
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
        await harness.run_until_idle()

    assert harness.outputs == []  # 95 is below the edited rating
```

## Rules
- `flags.enable_runtime_update.resource_properties` is the platform's: the SDK does not act on it, and the harness applies whatever manifest a test publishes.
- Read a property from `.properties`, never from `.parameters`: it is not there, `.get` returns your default and the bug is silent.
- `app.assets` is a `dict[str, AssetInfo]` keyed by asset name with the assets of the current manifest. Each read returns a new dict, but the `AssetInfo` objects are the SDK's own: treat them as read-only. There is no `get_asset_property` helper.

  | `AssetInfo` field | Type | Source |
  | --- | --- | --- |
  | `name` | `str` | the dict key |
  | `properties` | `dict[str, PropertyType]` | platform asset registry |
  | `parameters` | `dict[str, ParameterType]` | `app.yaml` `parameters` + per-asset values |
  | `datastreams` | `dict[str, ResourceDatastream]` | the asset's streams keyed by IO name; `.datastream.name` is the platform datastream |
  | `title`, `asset_type_name`, `asset_type_title` | `str \| None` | platform asset and asset type; branch per equipment class on `asset_type_name` |
- Values: a property is `bool | int | float | str` or a list of one of those; a value typed as text on the platform arrives as `str` even when it looks numeric. Cast on read and guard lists with `isinstance(v, list)`. State that keeps them is `dict[str, PropertyType]` (`from kelvin.message import PropertyType`), filled with `dict(info.properties)`, never `dict[str, object]` ([parameters.md](../parameters.md) Typing).
- A runtime edit builds new `AssetInfo` objects: an `info` read before an `await` keeps the old values, so read `app.assets[asset]` again after it.
- Tests: `add_asset(name, properties={...})` sets them; `title`, `asset_type_name` and `asset_type_title` cannot be set by `ManifestBuilder` and stay `None`, so code reading them needs a fallback.
