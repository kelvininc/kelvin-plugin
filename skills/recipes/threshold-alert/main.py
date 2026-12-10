"""Threshold alert SmartApp.

Shape: stream -> compare against a per-asset parameter -> publish a boolean flag
and a human readable message. No pandas, no timers.
"""

from __future__ import annotations

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Boolean, String

app = KelvinApp()

# Per-asset memory of the last alert state so we only publish on change.
_last_state: dict[str, bool] = {}


@app.stream(inputs=["temperature"])
async def check_temperature(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    value = float(msg.payload)
    params = app.assets[asset].parameters
    limit = float(params.get("max_temperature", 80.0))
    hysteresis = float(params.get("temperature_hysteresis", 2.0))  # 0 turns it off

    was_alert = _last_state.get(asset, False)
    # Raise above the limit; clear at or below limit - hysteresis, so a value hovering at the limit
    # does not flip the flag on every sample.
    in_alert = value > (limit - hysteresis if was_alert else limit)
    if _last_state.get(asset) == in_alert:
        return  # unchanged, nothing to publish
    _last_state[asset] = in_alert

    logger.info("temperature checked", asset=asset, value=value, limit=limit, alert=in_alert)
    ts = msg.timestamp  # the outputs describe the reading, not the moment it was processed
    await app.publish(Boolean(resource=KRNAssetDataStream(asset, "temperature_alert"), payload=in_alert, timestamp=ts))
    text = f"temperature {value:.1f} above limit {limit:.1f}" if in_alert else "temperature back to normal"
    await app.publish(String(resource=KRNAssetDataStream(asset, "alert_message"), payload=text, timestamp=ts))


if __name__ == "__main__":
    app.run()
