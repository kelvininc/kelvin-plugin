"""Control change handler SmartApp.

Shape: on_control_change callback -> validate against per-asset limits -> write to the equipment ->
ControlAck applied / rejected / failed, then mirror the applied value on an output stream.
The setpoint's trace_id is the control change id: ControlAck.of(msg, ...) sends it back as control_change_id.
"""

from __future__ import annotations

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, ControlAck, Number, StateEnum

app = KelvinApp()


async def write_setpoint(asset: str, value: float) -> None:
    """Apply the setpoint to the equipment (PLC write, Modbus, vendor API). Raise when the write fails."""
    logger.info("setpoint written", asset=asset, value=value)


@app.on_control_change
async def on_control_change(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    params = app.assets[asset].parameters
    low = float(params.get("min_setpoint", 0.0))
    high = float(params.get("max_setpoint", 100.0))
    value = float(msg.payload)

    if not low <= value <= high:
        logger.warning("setpoint rejected", asset=asset, value=value, low=low, high=high, change=msg.trace_id)
        await app.publish(ControlAck.of(msg, StateEnum.rejected, message=f"{value} outside [{low}, {high}]"))
        return

    try:
        await write_setpoint(asset, value)
    except Exception as exc:
        logger.error("setpoint write failed", asset=asset, value=value, exc_info=True)
        await app.publish(ControlAck.of(msg, StateEnum.failed, message=f"write failed: {exc}"))
        return

    await app.publish(ControlAck.of(msg, StateEnum.applied, message="applied"))
    await app.publish(Number(resource=KRNAssetDataStream(asset, "valve_position"), payload=value))


if __name__ == "__main__":
    app.run()
