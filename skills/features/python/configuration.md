# Configuration: app-level settings (Python)

The page is [../configuration.md](../configuration.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
Copy the dictionary into module state in `on_connect`; on an update re-read it in `on_app_configuration`, log old and new, never restart, never block.
```python
from typing import Any

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, String

app = KelvinApp()
_config: dict[str, Any] = {}  # typed copy of app.app_configuration, read by the handlers


def _apply(config: dict[str, Any]) -> None:
    _config["alert_prefix"] = str(config.get("alert_prefix", "ALERT"))
    _config["max_temperature"] = float(config.get("max_temperature", 80.0))


@app.on_connect
async def on_connect() -> None:
    _apply(app.app_configuration)  # the initial configuration is loaded before on_connect fires


@app.on_app_configuration
async def on_app_configuration(config: dict[str, Any]) -> None:
    old = dict(_config)  # the argument is the whole new dictionary, not a diff
    _apply(config)
    logger.info("configuration updated", old=old, new=dict(_config))


@app.stream(inputs=["temperature"])
async def check_temperature(msg: AssetDataMessage) -> None:
    value = float(msg.payload)
    if value > _config["max_temperature"]:
        text = f"{_config['alert_prefix']}: temperature {value:.1f}"
        await app.publish(String(resource=KRNAssetDataStream(msg.resource.asset, "alert_message"), payload=text))


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
The Code reads the values with `.get(key, default)` plus a cast and handles the update in `on_app_configuration`; `config.yaml` (a local run) and the flag are on [../configuration.md](../configuration.md).

## Test
```python
from pathlib import Path
from typing import Any

import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number, String
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


def _manifest(config: dict[str, Any]) -> ManifestBuilder:
    # from_app_yaml seeds the configuration from defaults.configuration; set_configuration replaces it.
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001").set_configuration(config)


@pytest.mark.asyncio
async def test_uses_the_configuration() -> None:
    manifest = _manifest({"alert_prefix": "HOT", "max_temperature": 50.0}).build()
    async with KelvinAppTest(app, manifest=manifest) as harness:
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=60.0))
        await harness.run_until_idle()

    assert [o.payload for o in harness.outputs if isinstance(o, String)] == ["HOT: temperature 60.0"]


@pytest.mark.asyncio
async def test_runtime_update_applies_without_restart() -> None:
    # on_app_configuration never fires for the first manifest and only when the dictionary changes.
    initial = _manifest({"alert_prefix": "ALERT", "max_temperature": 80.0}).build()
    async with KelvinAppTest(app, manifest=initial) as harness:
        await harness.publish(_manifest({"alert_prefix": "ALERT", "max_temperature": 50.0}).build())
        await harness.run_until_idle()
        await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=60.0))
        await harness.run_until_idle()

    assert [o.payload for o in harness.outputs if isinstance(o, String)] == ["ALERT: temperature 60.0"]
```

## Rules
- Without `flags.enable_runtime_update.configuration: true`, `on_app_configuration` never fires. `KelvinAppTest` and `ManifestBuilder` never read `config.yaml`: a test sets the configuration on the manifest.
- Inside `on_app_configuration` the argument and `app.app_configuration` are already the new value: keep your own copy to log the old one. Re-publishing an identical configuration is a no-op (the SDK compares before calling back).
- Nested dictionaries are allowed (sections); flat keys are simpler. `.get(key, default)` plus a cast on every read, with the code default equal to `defaults.configuration`.
