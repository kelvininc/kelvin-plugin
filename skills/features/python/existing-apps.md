# Existing apps: change what is there (Python)

The page is [../existing-apps.md](../existing-apps.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
Detect the layout first; the two that exist:

| Files present | Layout | Install and run tests with |
| --- | --- | --- |
| `pyproject.toml` + `uv.lock`, `tests/` (`kelvin app create`, any type) | uv | `uv sync`, `uv run pytest`; add a package with `uv add <name>`, never pip |
| `requirements.txt` (`kelvin-python-sdk[ai]`), `config.yaml`, a `Dockerfile` that runs `pip install -r requirements.txt`, `ui_schemas/configuration.json`, usually no tests (written by a `kelvin app create` older than the uv templates) | pip | leave the layout alone: `uv run --no-project --with "kelvin-python-sdk[testing]" --with pytest --with pytest-asyncio python -m pytest -q` runs the tests in a throwaway environment without touching the app's files (`python -m pytest`, not the `pytest` script, which uv may resolve to a stale shim); a new runtime package goes in `requirements.txt` |

`kelvin app validate --offline` accepts both: on a pip app it prints an info line about the legacy layout and warns when `tests/test_main.py` is missing. Do not convert a pip app to uv unless the request asks.

The pip template's `main.py` is a manual loop: `async def main()` that builds `app = KelvinApp()` inside, `await app.connect()`, `while True` and `asyncio.run(main())`. Apps written against the SDK documentation use decorators and `app.run()`. Add the new handler in the style the file already uses: a new `@app.stream` next to the existing ones in a decorator app; the new condition inside the loop, dispatched on `msg.resource.data_stream`, in a loop app. One exception: the harness imports a module-level `app`, so a loop app whose `app` lives inside `main()` cannot be tested until `app = KelvinApp()` moves to module level, the loop becomes an `@app.task` (or each condition an `@app.stream` handler) and `asyncio.run(main())` becomes `app.run()`; make that move when the change needs tests (it always does), keep every condition's logic as it was, and say so in the reply.

A work order, ticket or command is a `CustomAction` ([custom-actions.md](../custom-actions.md)): its outcome arrives in `on_custom_action_report`, never from `app.publish` returning.

The new handler gets its own module state (a separate dict), its own parameters read with `.parameters.get(name, default)`, and a `logger` line with the asset. Deprecated names, renamed only when the request is about them: `DataTag` → `Insight`, `on_data_tag` → `on_insight`, `is_data_tag` → `is_insight`, `kelvin.message.krn` → `kelvin.krn`, `metadata=` → `response=` on `action.result(...)`, the `timeout` field of a control change builder.

## Configuration and parameters
A new parameter is read per call; a new app-wide setting the way the app already reads its configuration: a loop app re-reads `app.app_configuration` per cycle, a decorator app through `on_app_configuration` ([configuration.md](../configuration.md)).

## Test
With `tests/`: one `TestXxx` class for the new handler, and its name in `TestRegistration`. Without: `tests/__init__.py` (empty), `tests/test_main.py` from the [testing.md](testing.md) skeleton with a test per existing handler, and for a pip app a `pytest.ini`:
```text
[pytest]
pythonpath = .
asyncio_mode = strict
```
`ManifestBuilder.from_app_yaml(APP_YAML)` picks up the new declaration. The tests a second alarm needs, written for a pip app (`discharge_alarm` kept, `suction_alarm` added, each with its own module dict and per-asset limit): the [checklist](../testing.md#rules) of [../testing.md](../testing.md), plus the old alarm untouched by the new input.

```python
"""Tests for the compressor-alarms SmartApp."""

from __future__ import annotations

from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
PARAMS = {"max_discharge_pressure": 12.0, "max_suction_pressure": 6.0}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "last_alarm", {})  # the existing alarm's state, as the file names it
    monkeypatch.setattr(main, "last_suction_alarm", {})  # the new one's


def _manifest(*assets: str) -> ManifestBuilder:
    builder = ManifestBuilder.from_app_yaml(APP_YAML)  # picks up the new input, output and parameter
    for asset in assets or ("c-01",):
        builder = builder.add_asset(asset, parameters=PARAMS)
    return builder


def _flags(harness: KelvinAppTest, stream: str) -> list[tuple[str, object]]:
    return [
        (o.resource.asset, o.payload)
        for o in harness.outputs
        if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == stream
    ]


class TestRegistration:
    def test_both_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"discharge_alarm", "suction_alarm"}


class TestSuctionAlarm:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("value", "alarm"), [(6.5, True), (6.0, False), (5.0, False)], ids=["above", "at", "below"])
    async def test_limit(self, value: float, alarm: bool) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("c-01", "suction_pressure"), payload=value))
            await harness.run_until_idle()

        assert _flags(harness, "suction_alarm") == [("c-01", alarm)]
        assert _flags(harness, "discharge_alarm") == []  # the new input never touches the old alarm

    @pytest.mark.asyncio
    async def test_two_assets_keep_separate_state(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest("c-01", "c-02").build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("c-01", "suction_pressure"), payload=7.0))
            await harness.publish(Number(resource=KRNAssetDataStream("c-02", "suction_pressure"), payload=2.0))
            await harness.publish(Number(resource=KRNAssetDataStream("c-01", "suction_pressure"), payload=7.5))  # unchanged: no publish
            await harness.run_until_idle()

        assert _flags(harness, "suction_alarm") == [("c-01", True), ("c-02", False)]
```

The same shape, one class per handler, covers the existing alarm when the app had no tests. Run them with the layout's command (table above), then validate as the main page says.

## Rules
- The manual-loop template connects with `await app.connect()` and never calls `app.run()`: do not add decorated handlers to such a file expecting them to run; either keep the loop or convert the whole file (and say so).
