"""Tests for the control-change-handler SmartApp."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import main
import pytest
from main import app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import ControlChangeAck, Number
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"


def _ack_messages(harness: KelvinAppTest) -> list[ControlChangeAck]:
    return [o for o in harness.outputs if isinstance(o, ControlChangeAck)]


def _acks(harness: KelvinAppTest) -> list[str]:
    return [o.payload.state for o in _ack_messages(harness)]


def _manifest() -> ManifestBuilder:
    # from_app_yaml registers `valve_setpoint` as a control-change input (way=input_cc).
    return ManifestBuilder.from_app_yaml(APP_YAML).add_asset(
        "valve-01", parameters={"min_setpoint": 0.0, "max_setpoint": 100.0}
    )


async def _send_setpoint(harness: KelvinAppTest, value: float, change: UUID | str | None = None) -> None:
    # A control change ARRIVES as a primitive on the CC datastream, not as a ControlChange builder;
    # its trace_id is the control change id.
    trace_id = str(change or uuid4())
    await harness.publish(
        Number(resource=KRNAssetDataStream("valve-01", "valve_setpoint"), payload=value, trace_id=trace_id)
    )
    await harness.run_until_idle()


class TestRegistration:
    def test_callback_registered(self) -> None:
        assert app.on_control_change.__name__ == "on_control_change"


class TestOnControlChange:
    @pytest.mark.asyncio
    async def test_in_range_is_applied_and_mirrored(self) -> None:
        change = uuid4()
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _send_setpoint(harness, 55.0, change)

        [ack] = _ack_messages(harness)
        assert (ack.payload.state, ack.payload.message) == ("applied", "applied")
        assert ack.payload.control_change_id == change  # the platform matches the ack to its change
        assert ack.resource == KRNAssetDataStream("valve-01", "valve_setpoint")
        mirrored = [
            o.payload
            for o in harness.outputs
            if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "valve_position"
        ]
        assert mirrored == [55.0]

    @pytest.mark.asyncio
    async def test_out_of_range_is_rejected(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _send_setpoint(harness, 150.0)

        assert _acks(harness) == ["rejected"]
        assert _ack_messages(harness)[0].payload.message == "150.0 outside [0.0, 100.0]"
        assert not [o for o in harness.outputs if isinstance(o, Number)]

    @pytest.mark.asyncio
    async def test_a_trace_id_that_is_not_a_uuid_still_gets_its_ack(self) -> None:
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _send_setpoint(harness, 55.0, "not-a-uuid")

        [ack] = _ack_messages(harness)
        assert ack.payload.state == "applied" and ack.payload.control_change_id is None

    @pytest.mark.asyncio
    async def test_failed_write_is_acknowledged_as_failed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def broken_write(asset: str, value: float) -> None:
            raise ConnectionError("PLC unreachable")

        monkeypatch.setattr(main, "write_setpoint", broken_write)
        async with KelvinAppTest(app, manifest=_manifest().build()) as harness:
            await _send_setpoint(harness, 55.0)

        assert _acks(harness) == ["failed"]
        assert not [o for o in harness.outputs if isinstance(o, Number)]
