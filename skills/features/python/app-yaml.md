# app.yaml: SmartApp manifest skeleton (Python)

The page is [../app-yaml.md](../app-yaml.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
Module state is lost on every restart and redeploy ([../app-yaml.md](../app-yaml.md#rules)): the code below keeps it in a file under the `persistent` volume's `target`. Metrics use the standard `prometheus_client` (add `prometheus-client` to `dependencies`), served on the `metrics.port`.
```python
from __future__ import annotations

import json
from pathlib import Path

from prometheus_client import Counter, start_http_server

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.message import AssetDataMessage, Boolean

app = KelvinApp()
STATE_FILE = Path("/data/state/last_state.json")  # under the `persistent` volume's target
METRICS_PORT = 9090  # = defaults.system.metrics.port
alerts_published = Counter("alerts_published_total", "Alert state changes published")
_last_state: dict[str, bool] = {}  # lost on restart unless saved to STATE_FILE


def _save_state() -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_last_state))
    tmp.replace(STATE_FILE)  # atomic rename: a restart mid-write never leaves half a file


@app.on_connect
async def on_connect() -> None:
    _last_state.clear()
    if STATE_FILE.exists():  # first start: no file yet
        _last_state.update(json.loads(STATE_FILE.read_text()))


@app.stream(inputs=["temperature"])
async def check_temperature(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    in_alert = float(msg.payload) > float(app.assets[asset].parameters.get("max_temperature", 80.0))
    if _last_state.get(asset) == in_alert:
        return
    _last_state[asset] = in_alert
    _save_state()
    alerts_published.inc()
    await app.publish(Boolean(resource=KRNAssetDataStream(asset, "temperature_alert"), payload=in_alert))


if __name__ == "__main__":
    start_http_server(METRICS_PORT)  # serves /metrics; not started under tests
    app.run()
```
What this code needs in `pyproject.toml` beyond the SDK:
```toml
dependencies = ["kelvin-python-sdk", "prometheus-client"]
```

### Project files
- `pyproject.toml`: `dependencies = ["kelvin-python-sdk"]`; add the `[ai]` extra only when the code uses `tumbling_window`/`hopping_window`/`rolling_window`, `pre_fill`/`fetch_pre_fill` or `.to_df(` (`kelvin app validate` does not check this: a missing extra fails at import in the image). `[dependency-groups] dev = ["kelvin-python-sdk[testing]", "pytest", "pytest-asyncio"]`, never under `dependencies`. `[tool.pytest.ini_options] pythonpath = ["."]` and `asyncio_mode = "strict"`.
- `uv.lock`: run `uv lock` after any change to `pyproject.toml` and commit it; the Dockerfile runs `uv sync --locked --no-dev` from it, so the image build fails while it is stale; without it the build resolves `pyproject.toml` (not reproducible) and `kelvin app validate` errors.
- `Dockerfile`, `.dockerignore`, `.python-version`: from the scaffold (`kelvin app create`); `tests/` and agent files stay out of the image.
- `ui_schemas/*.json`: one file per `ui_schemas` entry; every property must match a declared name.
- `main.py`: `app = KelvinApp()` at module level and `app.run()` under `if __name__ == "__main__":`, so tests can `from main import app`.

## Test
Point `STATE_FILE` at `tmp_path`; a second harness after the module state is replaced is the restart.
```python
from __future__ import annotations

import json
from pathlib import Path

import main
import pytest
from main import app
from prometheus_client import REGISTRY

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


def _manifest() -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", parameters={"max_temperature": 80.0})


class TestDurableState:
    @pytest.mark.asyncio
    async def test_state_survives_restart(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(main, "STATE_FILE", tmp_path / "last_state.json")
        monkeypatch.setattr(main, "_last_state", {})
        before = REGISTRY.get_sample_value("alerts_published_total") or 0.0
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
            await harness.run_until_idle()
        assert json.loads((tmp_path / "last_state.json").read_text()) == {"pump-001": True}
        assert REGISTRY.get_sample_value("alerts_published_total") == before + 1

        monkeypatch.setattr(main, "_last_state", {})  # the restart: module state is gone, the file is not
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=96.0))
            await harness.run_until_idle()
        assert harness.outputs == []  # still in alert: nothing re-published after the restart
```

## Rules
None beyond the main page's.
