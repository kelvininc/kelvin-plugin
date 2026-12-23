# Testing with the harness (Python)

The page is [../testing.md](../testing.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

`kelvin.testing`: `KelvinAppTest` replaces the platform stream with in-memory queues and the wall clock with a `VirtualClock`, so handlers, timers, windows and schedules run instantly and deterministically under `pytest`. Importers use the same harness: declare the operator-mapped streams with `ManifestBuilder.add_datastream(..., configuration={...})` ([importer-io.md](../importer-io.md)).

## Code
The shape every recipe's `tests/test_main.py` uses. Module state in `main.py` (`_last_state` here) is a plain module variable: the autouse fixture replaces it per test with `monkeypatch`, which restores it afterwards, so `main.py` carries no test code. It works because the handlers look the name up on the module at each call; a handler that captured the object at import time (a default argument, a closure, `from main import _last_state` elsewhere) would keep the old one.

```python
"""Tests for the <app name> SmartApp."""

from __future__ import annotations

from pathlib import Path

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_last_state", {})  # fresh module state per test, restored afterwards


def _manifest(limit: float = 80.0) -> ManifestBuilder:
    # from_app_yaml does not read defaults.parameters: give each asset its values.
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", parameters={"max_temperature": limit})


def _payloads(harness: KelvinAppTest, stream: str) -> list[object]:
    # o.resource is typed KRN | None: narrow it before reading .data_stream (Pyright).
    return [
        o.payload
        for o in harness.outputs
        if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == stream
    ]


class TestRegistration:
    def test_handlers_registered(self) -> None:
        assert {k.rsplit(".", 1)[-1] for k in app.tasks} == {"check_temperature"}


class TestCheckTemperature:
    @pytest.mark.asyncio
    async def test_above_limit_raises_the_flag(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await harness.publish(Number(resource=KRNAssetDataStream("pump-001", "temperature"), payload=95.0))
            await harness.run_until_idle()

        assert _payloads(harness, "temperature_alert") == [True]
```

The scaffold already provides the project files: `tests/__init__.py` (empty), `[tool.pytest.ini_options] pythonpath = ["."]` and `asyncio_mode = "strict"` in `pyproject.toml` (mark async tests `@pytest.mark.asyncio`), and the `dev` group `kelvin-python-sdk[testing]`, `pytest`, `pytest-asyncio`. Test dependencies never go in `dependencies` (they would ship in the image). Run from the app directory: `uv run pytest`.

## Test
The manifest is what the harness exposes to the app: assets, inputs, outputs, control changes, custom actions, data quality metrics and the app configuration. An asset the manifest does not name has its messages dropped before any handler (one `Dropping message for unknown asset` warning per asset). A message the app publishes on a datastream the manifest does not let it write is an `UndeclaredOutputWarning`, once per asset and stream (or data quality metric), naming the asset, the stream and the asset's declared outputs: the test still passes and pytest lists the warning in its warnings summary; an undeclared input passes silently. So declare everything through `from_app_yaml` and add only what the test needs:

| Need | Call |
| --- | --- |
| the app's own declaration | `ManifestBuilder.from_app_yaml(APP_YAML)` (reads `data_streams`, `control_changes`, `data_quality`, `defaults.configuration`; adds no asset) |
| an asset, its parameters, its properties | `.add_asset("pump-001", parameters={"max_temperature": 80}, properties={"location": "site-a"})`; a property may be a list, a parameter may not; `title` and the asset type stay `None` in tests |
| the app configuration | `.set_configuration({"window_size": 60})` (app-wide, `app.app_configuration`; not per-asset parameters) |
| a stream the operator maps at deploy (importer, exporter) | `.add_datastream(name, data_type, way=WayEnum.input, unit=None, configuration={...})` |
| a stream without an `app.yaml` | `.add_input(name, data_type)`, `.add_output(...)`, `.add_control_change_input(...)`, `.add_control_change_output(...)`, `.add_custom_action_input(...)`, `.add_custom_action_output(...)`, `.add_data_quality_output(name, data_streams=[...])`, `.add_data_quality_input(...)`; a repeated name overwrites |
| a snapshot | `ManifestBuilder.from_dict({"resources": [...], "datastreams": [...], "data_quality": {"outputs": [...]}, "configuration": {...}})` (`data_quality` in the `app.yaml` form) |

Always `.build()` last and pass the `RuntimeManifest`, never the builder, to `KelvinAppTest`. `app.yaml` defaults are not read for parameters: `defaults.parameters` has no effect in a test, every asset gets its values from `add_asset`. When the app ties `auto_accepted` to a boolean parameter of its own, set it `False` to assert the manual path (`payload.state is None`) and `True` for `payload.state == "auto_accepted"`.

How to drive each handler and what to assert on:

| Handler in `main.py` | Drive the test with | Assert on |
| --- | --- | --- |
| `@app.stream(...)`, `on_asset_input` | `harness.publish(Number(...))`, then `run_until_idle()` | outputs filtered by stream or by message class |
| `@app.timer(interval=N)` | `run_until_idle(timeout=N + 1)` (the first fire is one interval after connect) | output count, payloads |
| `@app.schedule(...)` | `run_until_idle()` once, then `advance_time(seconds=...)`; pin the date with `clock=VirtualClock(start_time=...)` | outputs at the expected boundaries |
| `@app.task` loop with `await app.clock.sleep(n)` | `run_until_idle(timeout=...)` above `n` | outputs, logs |
| window loop in an `@app.task` | publish N messages, then `run_until_idle(timeout > window size)` | the aggregate outputs |
| `on_control_change` | publish a primitive (`Number`, ...) on the control-change datastream with `trace_id=str(change_id)`, never the `ControlChange` builder | `ControlChangeAck` (`ControlAck.of` publishes it): `payload.state`, `payload.control_change_id` |
| `on_custom_action` / `on_custom_action_report` | publish a `CustomAction` / `CustomActionReport` | `CustomActionResultMsg`, what the handler does next |
| `on_asset_change`, `on_app_configuration` | publish a second manifest (`harness.publish(builder.build())`); `on_app_configuration` fires only if the configuration changed, `on_asset_change` on every later manifest | the reaction |
| recommendations, insights, data quality | trigger the handler | `RecommendationMsg` (actions under `payload.actions`), `DataTagMsg`, a `KRNAssetDataQuality` resource |

Harness facts:
- Always `async with KelvinAppTest(app, manifest=...) as harness:`; after publishing, `await harness.run_until_idle(...)` before reading `harness.outputs` (every published message since connect, in order; it accumulates across calls).
- `timeout=` of `run_until_idle` is virtual seconds: set it just above the slowest timer, window or sleep involved; `advance_time(seconds=...)` jumps without waiting on queues.
- Virtual: `app.clock` (`now()`, `perf_counter()`, `sleep()`), timers, schedules, windows. Real: `asyncio.sleep`, file I/O, network, `Message.timestamp` defaults and builder expirations (wall clock). Use `app.clock.sleep` in `main.py`; patch files and HTTP (`httpx.MockTransport`, `monkeypatch`).
- Pin the virtual date for schedule tests: `KelvinAppTest(app, manifest, clock=VirtualClock(start_time=datetime(2026, 1, 5, 7, 59, tzinfo=timezone.utc)))` with `from kelvin.application.clock import VirtualClock`; the default start is the real now.
- Outputs are encoded like on the platform: a payload the platform rejects fails the test, it does not pass silently. Primitive payloads keep the Python type the app published (`int` stays `int`): `pytest.approx(...)` for floats.
- Outputs are read against the manifest like on the platform: data goes to an output (`output`, `input_cc_output`), a `ControlChange` to a control-change output (`output_cc`, `input_output_cc`), a `ControlAck` to a control-change input (`input_cc`, `input_cc_output`); anything else is an `UndeclaredOutputWarning` (`from kelvin.testing import UndeclaredOutputWarning`) from the next `run_until_idle`, `advance_time` or `outputs`, or at the end of the `async with`, and the message is still in `harness.outputs`; `pytest.warns(UndeclaredOutputWarning)` around that call asserts it, `-W error::kelvin.testing.UndeclaredOutputWarning` fails the test on it. `from_app_yaml` gives a stream under both `data_streams` and `control_changes` the combined way. A data quality metric goes to a data quality output of the asset at the level of its KRN (`KRNAssetDataQuality` an asset-level one, `KRNAssetDataStreamDataQuality` one declared on that stream), never a `kelvin_` name; anything else is the same warning, once per KRN. Nothing checks this at run time: `app.publish` sends the message.
- A control change arriving at the app is a primitive on an `input_cc` datastream; `ControlAck(...)` publishes `ControlChangeAck`, not `ControlChangeMsg`. A custom action's user type is `msg.type.type`.
- `@app.stream` registers its queue when its task starts (after connect and `on_connect`); check registration with `app.tasks`. Background tasks are cancelled at harness exit, so a `while True` task does not hang the test.
- Neither `on_asset_change` nor `on_app_configuration` fires on the first manifest. `on_asset_change` fires on every later manifest, identical or not; `on_app_configuration` only when the configuration differs: start with an empty configuration and publish a second manifest with the wanted one.
- A function that calls the platform API gets a test of the request it builds: replace `app._api` with a stand-in whose method calls the client with `_dry_run=True` to capture the body (`await Timeseries.get_timeseries_range(data=data, _dry_run=True)`), then assert the whole body (a misspelled key is dropped by the client without an error).
- `capfd` (not `capsys`) captures `print(..., flush=True)` from background tasks; `structlog.testing.capture_logs()` captures `logger` calls.

Recorded or synthetic inputs (a CSV to replay, a sine wave, random values): give the harness a data source instead of hand-building messages. Every source is in `kelvin.testing`:

| Source | Feeds | Pace |
| --- | --- | --- |
| `CSVSource(path)` | one message per cell: a number becomes `Number`, `true`/`false` `Boolean`, other text `String`; a blank cell nothing | one row per `.with_timing(...)` (default 1 s virtual) |
| `DataFrameSource(df)` | the same from a pandas DataFrame (pandas comes with `kelvin-python-sdk[testing]`) | as `CSVSource` |
| `SyntheticSource(pattern, "stream", sample_rate=timedelta(seconds=1), duration=...)` | `Number` from `SineWave(amplitude, period, offset, phase)`; `SquareWave(amplitude, period, offset, duty_cycle)` (`offset + amplitude` for the first `duty_cycle` of each period, then `offset - amplitude`); `RampWave(min_value, max_value, period)` (a sawtooth from `min_value` toward `max_value`, back each period); `ConstantWave(value)`; `NoiseWave(base, std_dev, seed)` | `sample_rate`; `.with_timing` is ignored; no `duration` runs until the harness stops |
| `RandomSource(datastreams=[...], min_value, max_value, seed=1, count=N, value_type="number")` | random `Number`, `Boolean` or `String` | one per `.with_timing(...)` |

```python
from datetime import timedelta
from pathlib import Path

import main
import pytest
from main import app

from kelvin.message import Boolean
from kelvin.testing import CSVSource, KelvinAppTest, ManifestBuilder, SineWave, SyntheticSource

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
DATA = Path(__file__).resolve().parent / "data" / "pump_temps.csv"  # timestamp,asset_name,temperature


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_last_state", {})


def _manifest() -> ManifestBuilder:
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-001", parameters={"max_temperature": 80})


@pytest.mark.asyncio
async def test_replays_the_recorded_excursion() -> None:
    harness = KelvinAppTest(app, manifest=_manifest().build()).add_source(CSVSource(DATA, now_offset=True))
    async with harness:  # sources start on connect: add them before
        await harness.run_until_idle(timeout=30)  # above rows x interval, or the last rows never arrive

    assert [o.payload for o in harness.outputs if isinstance(o, Boolean)] == [True, False]


@pytest.mark.asyncio
async def test_sine_crosses_the_limit_once_per_period() -> None:
    sine = SyntheticSource(
        SineWave(amplitude=20, period=timedelta(seconds=60), offset=75),
        "temperature",
        duration=timedelta(seconds=60),
    ).with_asset("pump-001")  # without an asset the source yields nothing, silently
    harness = KelvinAppTest(app, manifest=_manifest().build()).add_source(sine)
    async with harness:
        await harness.run_until_idle(timeout=90)

    assert len(harness.inputs) == 60  # what the sources fed, with anything the test published
    assert [o.payload for o in harness.outputs if isinstance(o, Boolean)] == [False, True, False]
```

- Keep the data file next to the tests (`tests/data/`) and find it from `__file__`, never from the working directory.
- The CSV header is `timestamp`, `asset_name` and one column per stream (`asset_column=`, `timestamp_column=` rename the first two; `.with_asset("pump-001")` fills rows without an asset). `.with_columns("temp_c")` keeps only those columns and `.with_column_mapping({"temp_c": "temperature"})` renames a column to its stream.
- Rows are replayed one per interval whatever their timestamps, but each message carries the row's timestamp: a 2024 row stays 2024, so an app that compares `msg.timestamp` with `app.clock.now()` (freshness, windows) sees it as old. `now_offset=True` moves the first row to the virtual now and keeps the gaps; `ignore_timestamps=True` stamps every row with the virtual now; `playback=True` also waits out the gaps between rows on the virtual clock (set `timeout=` above the recording's span).
- A row whose asset the manifest does not declare is dropped like any other message: `add_asset` every asset the data names.
- A handler that raises on a source's value (a `String` where the code expects a number) is logged, not raised: the test still passes unless it asserts on the outputs.
- A source the table lacks (Parquet, a query, a computed sequence): subclass `DataSource`, call `super().__init__()`, and write `async def generate(self, clock)`, an async generator that yields messages and waits with `await clock.sleep(...)` between them (`self.asset` and `self.interval` hold what `.with_asset(...)` and `.with_timing(...)` set). For rows, subclass `TabularSource` instead and implement `_iter_rows()` (one `dict` per row, column name to value), `_get_columns()`, `_has_timestamp_column()` and `_is_empty()`: it turns cells into messages and reads timestamps and assets as `CSVSource` does, with the same keywords (`now_offset`, `playback`, `asset_column`, ...) passed to `super().__init__(...)`.

Which class to filter `harness.outputs` by (primitives serve both inputs and outputs; every other output has its own `*Msg`):

| Published by the app | Filter with | From |
| --- | --- | --- |
| `Number(...)`, `Boolean(...)`, `String(...)` | the same class | `kelvin.message` |
| an object, `Message(type=KMessageTypeData(primitive="object", icd=...), ...)` | the stream name; `str(o.type)` is `data;icd=<icd>` | `kelvin.message`, `kelvin.message.msg_type` |
| `Recommendation(...)` | `RecommendationMsg` | `kelvin.message` |
| `ControlChange(...)` | `ControlChangeMsg` | `kelvin.message` |
| `ControlAck.of(...)`, `ControlAck(...)` | `ControlChangeAck` | `kelvin.message` |
| `CustomAction(...)` / `CustomActionResult(...)` | `CustomActionMsg` / `CustomActionResultMsg` | `kelvin.message` |
| `Insight(...)` | `DataTagMsg` | `kelvin.message` |
| `AssetParameters(...)`, `AppParameters(...)` | `ParametersMsg` | `kelvin.message.base_messages` |
| data quality (`Number` with a quality KRN) | `Number` + `isinstance(o.resource, KRNAssetDataQuality \| KRNAssetDataStreamDataQuality)` | `kelvin.message`, `kelvin.krn` |

Where a builder field lands in the wire payload (assert against the wire shape, not the kwarg):

| Builder field | Wire payload path | Note |
| --- | --- | --- |
| `Recommendation(control_changes=[...])` | `msg.payload.actions.control_changes` | nested under `actions` |
| `Recommendation(actions=[CustomAction(...)])` | `msg.payload.actions.custom_actions` | nested under `actions` |
| `Recommendation(auto_accepted=True)` / `False` | `msg.payload.state == "auto_accepted"` / `is None` | a state, not a boolean |
| `ControlChange(expiration_delta=timedelta(minutes=5))` inside a recommendation | `cc.expiration_delta == 300.0`, `cc.expiration_date is None` | float seconds |
| `ControlChange(expiration_delta=...)` standalone | `msg.payload.expiration_date` (a `datetime`) | resolved to now + delta at build time |
| `ControlChange(queueing=ControlChangeQueueing.ENQUEUE)` | `cc.queueing.mode == ControlChangeQueueing.ENQUEUE` | wrapped in `QueueingMode` |
| `ControlChange()` with no expiration inside a recommendation | inherits `msg.payload.expiration_date` | assert the recommendation's |
| `CustomAction(type="send-email")` | `msg.type.type == "send-email"` | on the message-type wrapper |
| `Recommendation(type="generic")` | `msg.payload.type == "generic"` | payload-level category |

## Rules
- The checklist of [../testing.md](../testing.md#rules) names the handlers `@app.stream`, `@app.timer`, `@app.schedule`, `@app.task` and the `on_*` callbacks.
- Module state is replaced per test by an autouse `monkeypatch` fixture; no real `sleep`, no `datetime.now()` in tests.
- `uv run pytest` passes and `kelvin app validate --offline` reports no errors (validate warns when `tests/test_main.py` is missing).
