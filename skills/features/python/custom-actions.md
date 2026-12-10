# Custom actions (Python)

The page is [../custom-actions.md](../custom-actions.md) (declaration, schema, what the operator sets, platform rules); this is its Python side.

## Code
```python
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from kelvin.application import KelvinApp
from kelvin.krn import KRNAsset, KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, CustomAction, CustomActionReport, CustomActionState, String

app = KelvinApp()
EXPIRATION = timedelta(days=1)  # how long the executor has to finish a work order
_covered: set[str] = set()  # assets whose current excursion has a work order (open or done): raise no other
_pending: dict[uuid.UUID, tuple[str, datetime]] = {}  # action id -> (asset, expires_at): no report yet


def _work_order(action_id: uuid.UUID, asset: str, value: float, expires_at: datetime) -> CustomAction:
    return CustomAction(
        resource=KRNAsset(asset),
        type="work_order",  # as declared under custom_actions.outputs
        title=f"Inspect {asset}: vibration {value:.1f} mm/s",
        expiration_date=expires_at,  # absolute, from app.clock (a timedelta resolves from datetime.now())
        payload={"priority": "high", "equipment_id": asset},  # must satisfy ui_schemas/work_order.json
        custom_action_id=action_id,  # chosen here: left unset, to_message() mints an id the app never sees
    )


async def _publish_status(asset: str, status: str) -> None:
    await app.publish(String(resource=KRNAssetDataStream(asset, "work_order_status"), payload=status))


async def _drop_expired() -> None:
    now = app.clock.now()  # reports come at most once: forget work orders past their expiration_date
    for action_id, (asset, expires_at) in list(_pending.items()):
        if expires_at <= now:
            del _pending[action_id]
            _covered.discard(asset)  # outcome unknown: the next sample above the limit raises again
            logger.warning("work order expired without a report", asset=asset, action_id=str(action_id))
            await _publish_status(asset, "expired")


@app.stream(inputs=["vibration"])
async def check_vibration(msg: AssetDataMessage) -> None:
    await _drop_expired()
    asset, value = msg.resource.asset, float(msg.payload)
    limit = float(app.assets[asset].parameters.get("max_vibration", 5.0))
    if value <= limit:
        _covered.discard(asset)  # back in band: the next excursion gets its own work order
        return
    if asset in _covered:
        return
    action_id, expires_at = uuid.uuid4(), app.clock.now() + EXPIRATION
    _pending[action_id] = (asset, expires_at)  # record BEFORE awaiting
    _covered.add(asset)
    logger.warning("vibration above limit, work order raised", asset=asset, value=value, limit=limit)
    await app.publish(_work_order(action_id, asset, value, expires_at))  # True = it left the app, not "created"
    await _publish_status(asset, "open")  # the outcome ("created", failed, ...) comes from on_work_order_report


@app.on_custom_action_report  # one per created action, on its terminal state; delivered at most once
async def on_work_order_report(report: CustomActionReport) -> None:
    pending = _pending.pop(report.action_id, None)
    if pending is None:
        return  # created before a restart, already expired here, or delivered twice
    asset = pending[0]
    logger.info("work order ended", asset=asset, state=report.state.value, response=report.response)
    if report.state == CustomActionState.FAILED:
        _covered.discard(asset)  # nothing was done: the next sample above the limit raises again
    await _publish_status(asset, report.state.value)


async def restart_pump(action: CustomAction) -> dict[str, Any]:
    # Do the work (PLC write, vendor API); raise when it fails. The return value is the creator's `response`.
    logger.info("pump restarted", resource=str(action.resource), reason=action.payload.get("reason"))
    return {"restarted": True}


@app.on_custom_action  # one branch per custom_actions.inputs type
async def execute_action(action: CustomAction) -> None:
    if action.type != "restart_pump":  # the SDK delivers every type it receives, declared or not
        logger.warning("unknown custom action type", type=action.type, resource=str(action.resource))
        await app.publish(action.result(success=False, message=f"unknown action type {action.type}"))
        return
    try:
        response = await restart_pump(action)
    except Exception as exc:  # acknowledge failures explicitly; the creator reads them in its report
        logger.error("custom action failed", type=action.type, resource=str(action.resource), exc_info=True)
        await app.publish(action.result(success=False, message=f"{action.type} failed: {exc}"))
        return
    await app.publish(action.result(success=True, message=f"{action.type} done", response=response))


if __name__ == "__main__":
    app.run()
```
`CustomActionReport` fields (`kelvin.message`); the rows down to `updated_by` are required to build one, e.g. in a test:

| Field | Type | Meaning |
| --- | --- | --- |
| `resource` | KRN | what the action targeted |
| `action_id` | `UUID` | the action's id: the correlation key for standalone actions |
| `type`, `title` | `str` | the action as created |
| `state` | `CustomActionState` | terminal: `completed`, `failed`, `cancelled` (the enum also has `pending`, `ready`, `in_progress`; legacy `"canceled"` parses as `CANCELLED`) |
| `expiration_date` | `datetime` | as set on the action |
| `created`, `updated`, `created_by`, `updated_by` | `datetime`, `str` | audit timestamps and KRN strings (workload, user or recommendation), not parsed `KRN` objects |
| `description`, `timestamp` | `str` / `datetime` or `None` | as set on the action |
| `payload` | `dict` or `None` | the payload the action was created with: a key you put there correlates too |
| `response` | `dict` or `None` | the executor's `response`; `None` means none was reported |
| `failure_reason` | `CustomActionFailureReason` or `None` | `none`, `other`, `reported_failed`, `expired`, `lost`, `executor_gone` |
| `message` | `str` or `None` | message reported with the terminal state |
| `status_logs` | `list[CustomActionStatusLog]` | history, default `[]`; each entry has `state`, `source` (`str`), `timestamp`, optional `failure_reason`, `message` |
| `trace_id` | `str` or `None` | the `trace_id` set on the action (the envelope `msg.trace_id` of a `CustomActionReportMsg` carries the action id instead) |

## Configuration and parameters
- `max_vibration` is per asset, read with `app.assets[asset].parameters.get(name, default)` at every sample; an operator edit (a new runtime manifest, `on_asset_change`) applies to the next sample and changes nothing about a work order already raised.
- `EXPIRATION` and the work order's `priority` are constants; make them parameters when the request wants them tunable ([parameters.md](../parameters.md)). A minimum time between two work orders for one asset is the `action_cooldown_seconds` guard of [publish-guard.md](../publish-guard.md).

## Test
```python
from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import main
import pytest
from main import EXPIRATION, app

from kelvin.krn import KRNAsset, KRNAssetDataStream
from kelvin.message import CustomAction, CustomActionMsg, CustomActionReport, CustomActionResultMsg, CustomActionState, Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
PUMP = KRNAsset("pump-01")


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "_covered", set())  # fresh module state per test
    monkeypatch.setattr(main, "_pending", {})


def _harness() -> KelvinAppTest:
    # The SDK routes actions and reports by message type: the manifest needs no custom_actions entries.
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).add_asset("pump-01", parameters={"max_vibration": 5.0}).build()
    return KelvinAppTest(app, manifest=manifest)


async def _vibration(harness: KelvinAppTest, value: float) -> list[CustomActionMsg]:
    await harness.publish(Number(resource=KRNAssetDataStream("pump-01", "vibration"), payload=value))
    await harness.run_until_idle()
    return [o for o in harness.outputs if isinstance(o, CustomActionMsg)]


def _statuses(harness: KelvinAppTest) -> list[object]:
    return [o.payload for o in harness.outputs if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "work_order_status"]


def _report(harness: KelvinAppTest, action_id: uuid.UUID, state: CustomActionState, **kwargs: Any) -> CustomActionReport:
    now = harness.clock.now()  # the ten required fields, then what the executor reported
    return CustomActionReport(resource=PUMP, action_id=action_id, type="work_order", title="Inspect", state=state, expiration_date=now + EXPIRATION,
                              created=now, created_by="krn:user:tester", updated=now, updated_by="krn:user:tester", **kwargs)


@pytest.mark.asyncio
async def test_one_work_order_per_excursion_with_the_chosen_id() -> None:
    async with _harness() as harness:
        assert await _vibration(harness, 5.0) == []  # at the limit is in band
        orders = await _vibration(harness, 7.0)
        raised_at = harness.clock.now()
        assert len(await _vibration(harness, 8.0)) == 1  # same excursion: nothing new
    assert len(orders) == 1 and orders[0].type.type == "work_order" and orders[0].resource == PUMP  # the type is on the message type
    assert orders[0].payload.payload == {"priority": "high", "equipment_id": "pump-01"}
    assert orders[0].payload.expiration_date == raised_at + EXPIRATION  # virtual time, not datetime.now()
    assert list(main._pending) == [orders[0].id] and _statuses(harness) == ["open"]  # the id the app chose is the one on the wire


@pytest.mark.asyncio
async def test_completed_report_closes_it_until_the_next_excursion() -> None:
    async with _harness() as harness:
        order_id = (await _vibration(harness, 7.0))[0].id
        report = _report(harness, order_id, CustomActionState.COMPLETED, response={"ticket": "WO-17"})
        await harness.publish(report)
        await harness.publish(report)  # the SDK does not deduplicate: the handler must
        await harness.publish(_report(harness, uuid.uuid4(), CustomActionState.COMPLETED))  # not this app's
        await harness.run_until_idle()
        assert main._pending == {}
        assert len(await _vibration(harness, 8.0)) == 1  # same excursion, its work order is done
        await _vibration(harness, 3.0)  # back in band
        assert len(await _vibration(harness, 7.0)) == 2  # a new excursion gets a new work order
    assert _statuses(harness) == ["open", "completed", "open"]


@pytest.mark.asyncio
async def test_failed_report_raises_again_on_the_next_sample() -> None:
    async with _harness() as harness:
        order_id = (await _vibration(harness, 7.0))[0].id
        await harness.publish(_report(harness, order_id, CustomActionState.FAILED, message="no technician"))
        await harness.run_until_idle()
        assert len(await _vibration(harness, 8.0)) == 2  # still above, nothing was done: retry
    assert _statuses(harness) == ["open", "failed", "open"]


@pytest.mark.asyncio
async def test_work_order_without_report_expires_and_is_raised_again() -> None:
    async with _harness() as harness:
        await _vibration(harness, 7.0)
        await harness.advance_time(EXPIRATION.total_seconds() / 2)
        assert len(await _vibration(harness, 8.0)) == 1  # still open: nothing new
        await harness.advance_time(EXPIRATION.total_seconds())
        orders = await _vibration(harness, 8.0)  # expired, no report came: drop it and raise again
    assert len(orders) == 2 and list(main._pending) == [orders[1].id]
    assert _statuses(harness) == ["open", "expired", "open"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("action_type", "success", "message"), [("restart_pump", True, "restart_pump done"), ("open_valve", False, "unknown action type open_valve")])
async def test_execute_action_acks(action_type: str, success: bool, message: str) -> None:
    action = CustomAction(resource=PUMP, type=action_type, title="Restart", expiration_date=timedelta(minutes=5), payload={"reason": "stall"})
    async with _harness() as harness:
        await harness.publish(action)  # what the platform sends; the handler gets it back as a CustomAction
        await harness.run_until_idle()
    results = [o for o in harness.outputs if isinstance(o, CustomActionResultMsg)]
    assert [(r.payload.success, r.payload.message, r.payload.response) for r in results] == [(success, message, {"restarted": True} if success else None)]
    assert results[0].payload.id == harness.inputs[0].id  # the result carries the action's id
```

## Rules
- **Reports.** `@app.on_custom_action_report` receives each `CustomActionReport`: `pop` the pending entry with a default, and `_drop_expired` drops `_pending` entries at the action's own `expiration_date`. `report.response` may be `None` even when `COMPLETED`.
- **Correlation.** Standalone: set `custom_action_id` on the builder (the report's `action_id`); otherwise `trace_id` on the action or a key in `payload`.
- **Outcome.** `app.publish(action)` returning `True` is the send, not the outcome; the outcome is the report in `on_custom_action_report`.
- **Importers and exporters** use the same builders and assign the callbacks (`app.on_custom_action = handler`) before `await app.connect()`.
- **Excursion guard.** A report closes the pending entry, it does not re-arm the trigger: guard on the excursion (`_covered`, cleared back in band), or every report is followed by another work order on the next sample. A `timedelta` `expiration_date` resolves from `datetime.now()` (naive, not `app.clock`) at build time: for an expiry the app tracks itself, pass `app.clock.now() + delta` and keep that value.
- **Inputs.** The handler receives the `CustomAction` builder (`type`, `title`, `payload`, `resource`, `custom_action_id`, `trace_id`), not a `CustomActionMsg`, for every type it receives, declared or not: answer an unknown type, and an executor that raises, with `success=False`. `action.result(success, message, response)` carries the action's id and trace id; `response` reaches the creator in its report (`metadata=` is the deprecated name). Build `CustomActionResult(resource, action_id, success, ...)` by hand only without the action in hand; it has no `payload` field. `CustomActionState` and `CustomActionFailureReason` are `str` enums (`report.state == "completed"` also works); an unknown state is a `ValidationError`.
- **Knobs.** An app that only creates work orders drops `custom_actions.inputs`, `restart_pump`, `execute_action`, `ui_schemas/restart_pump.json` and `test_execute_action_acks`; one that only executes: [Execute only](../custom-actions.md#rules). For operator approval first, embed the action in a `Recommendation` (`actions=[...]`). For "above the limit for N minutes, then a work order", start from [sustained-condition.md](../sustained-condition.md) and raise it where `check_hold` publishes `True`.
