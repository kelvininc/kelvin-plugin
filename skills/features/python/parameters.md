# Parameters: per-asset tunable values (Python)

The page is [../parameters.md](../parameters.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from typing import Optional

from kelvin.application import AssetInfo, KelvinApp
from kelvin.krn import KRNAssetDataStream, KRNAssetParameter
from kelvin.logs import logger
from kelvin.message import AppParameter, AppParameters, AssetDataMessage, Boolean

app = KelvinApp()
_baseline_sent: set[str] = set()  # assets whose baseline this app already wrote


@app.stream(inputs=["temperature"])
async def check_temperature(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    # Read per message, with the app.yaml default and a cast: app.assets already holds runtime edits.
    limit = float(app.assets[asset].parameters.get("max_temperature", 80.0))
    in_alert = float(msg.payload) > limit
    logger.info("temperature checked", asset=asset, limit=limit, alert=in_alert)
    await app.publish(Boolean(resource=KRNAssetDataStream(asset, "temperature_alert"), payload=in_alert))

    # The app writes a parameter, once per asset.
    if float(app.assets[asset].parameters.get("baseline_temperature", 0.0)) == 0.0 and asset not in _baseline_sent:
        _baseline_sent.add(asset)
        await app.publish(AppParameters(parameters=[
            AppParameter(resource=KRNAssetParameter(asset, "baseline_temperature"), value=float(msg.payload),
                         comment="learned from the first sample"),  # comment is optional
        ]))


@app.on_asset_change
async def on_asset_change(new: Optional[AssetInfo], old: Optional[AssetInfo]) -> None:
    # Optional: reset per-asset state on an edit. Fires for every asset of every manifest after the
    # first (changed or not) and once with (None, old) per removed asset: diff old and new.
    if new is not None and old is not None and new.parameters != old.parameters:
        logger.info("parameters changed", asset=new.name, old=old.parameters, new=new.parameters)
    elif new is None and old is not None:
        logger.info("asset removed", asset=old.name)


if __name__ == "__main__":
    app.run()
```
When the logic keeps parameters in state (to detect a change, to pass them to a helper), type them as the SDK does:
```python
from collections.abc import Mapping

from kelvin.application import KelvinApp
from kelvin.message import ParameterType  # bool | int | float | str

app = KelvinApp()
_last_params: dict[str, dict[str, ParameterType]] = {}  # never dict[str, object]


def limit_of(params: Mapping[str, ParameterType]) -> float:  # a helper that only reads takes a Mapping
    return float(params.get("max_temperature", 80.0))


def params_changed(asset: str) -> bool:
    current = dict(app.assets[asset].parameters)  # a copy: a snapshot, not the SDK's own dict
    changed = current != _last_params.get(asset)
    _last_params[asset] = current
    return changed
```

## Configuration and parameters
Each edit replaces `app.assets[asset].parameters`. The Code reads `.parameters.get(name, default)` plus a cast on every message, so an edit applies to the next message with no restart and no callback needed; `on_asset_change` is for resetting state, not for caching the value.

## Test
```python
from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Boolean, Number
from kelvin.message.base_messages import ParametersMsg
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_baseline_sent", set())


def _manifest(limit: float, baseline: float = 0.0) -> ManifestBuilder:
    # from_app_yaml does not read defaults.parameters: set the asset's values explicitly.
    params = {"max_temperature": limit, "baseline_temperature": baseline}
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", parameters=params)


@pytest.mark.asyncio
async def test_uses_the_asset_parameter() -> None:
    async with KelvinAppTest(app, manifest=_manifest(100.0).build()) as harness:
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
        await harness.run_until_idle()

    assert [o.payload for o in harness.outputs if isinstance(o, Boolean)] == [False]


@pytest.mark.asyncio
async def test_runtime_update_applies_without_restart() -> None:
    async with KelvinAppTest(app, manifest=_manifest(100.0).build()) as harness:
        await harness.publish(_manifest(80.0).build())  # a second manifest is a runtime parameter update
        await harness.run_until_idle()
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
        await harness.run_until_idle()

    assert [o.payload for o in harness.outputs if isinstance(o, Boolean)] == [True]


@pytest.mark.asyncio
async def test_writes_the_baseline_once() -> None:
    async with KelvinAppTest(app, manifest=_manifest(100.0).build()) as harness:
        for value in (70.0, 72.0):
            await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=value))
        await harness.run_until_idle()

    writes = [o for o in harness.outputs if isinstance(o, ParametersMsg)]  # AppParameters -> ParametersMsg
    assert len(writes) == 1
    (group,) = writes[0].payload.resource_parameters  # one entry per asset
    assert str(group.resource) == "krn:asset:pump-001"
    assert [(p.name, p.value, p.comment) for p in group.parameters] == [
        ("baseline_temperature", 70.0, "learned from the first sample")
    ]
```

## Rules
- `app.assets[asset].parameters` holds the asset's values; every `.parameters.get("<name>")` names a declared parameter (an undeclared one returns the default).
- Always `.get(name, default)` plus a cast (`float`, `int`, `str`, `bool`): values arrive as the declared scalar; keep the code default equal to `defaults.parameters`. Never cache the value to use (a runtime edit would be missed); a snapshot kept to detect a change is fine.
- **Typing:** `app.assets[asset].parameters` is `dict[str, ParameterType]`. `dict` is invariant, so a `dict[str, object]` field, argument or return fails basedpyright: type state `dict[str, ParameterType]`, copy with `dict(...)`, take `Mapping[str, ParameterType]` in a read-only helper, cast on use.
- `on_asset_change` never fires for the first manifest; `AssetInfo` is read-only (a mutation is overwritten by the next manifest).
- The app writes parameters with `AppParameters(parameters=[AppParameter(resource=KRNAssetParameter(asset, name), value, comment=None)])`: one message sets several parameters on several assets; on the wire (`ParametersMsg`) they are grouped per asset under `payload.resource_parameters`. `value` is a strict scalar (`bool`, `int`, `float`, `str`); `None`, a list, a dict or a non-parameter KRN is a `ValidationError`. Write only declared parameters: `kelvin app validate` does not read the code, so nothing checks the `KRNAssetParameter` names before the platform. `resource=KRNAppVersion(...)` on `AppParameters` targets another app version; the default is this app. `AssetParameter` / `AssetParameters` are deprecated aliases.
