"""Recommendation with embedded control change.

Shape: stream -> band check with hysteresis -> Recommendation(type, control_changes=[ControlChange], evidences).
The setpoint the app commands is also read back (`speed_setpoint` under data_streams.inputs), so the
recommended value is relative to the current setpoint ("reduce by 5%"); `auto_accepted` follows the
app's own per-asset `closed_loop` parameter (False when the request is silent).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta

from kelvin.application import KelvinApp
from kelvin.krn import KRNAsset, KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, ControlChange, ParameterType, Recommendation
from kelvin.message.evidences import Markdown

app = KelvinApp()
EXPIRATION = timedelta(hours=1)  # how long the operator has to act; also the re-raise period


@dataclass
class AssetState:
    setpoint: float | None = None  # the current speed_setpoint, read back from the platform; None until seen
    looked_up: bool = False  # the stored value was asked for once (a restart, a setpoint only published on change)
    open: bool = False  # a recommendation went out during the current excursion
    raised_at: float | None = None  # when, app.clock.perf_counter()


@dataclass
class Limits:
    max_speed: float
    reduction_percent: float  # the recommended setpoint is the current one minus this much
    hysteresis: float  # back in band at or below max_speed - hysteresis
    cooldown: float  # minimum seconds between two recommendations for one asset


_state: dict[str, AssetState] = {}


def _limits(params: Mapping[str, ParameterType]) -> Limits:
    """Per-asset parameters, read on every message so operator edits apply at once."""
    return Limits(
        max_speed=float(params.get("max_speed", 1800.0)),
        reduction_percent=float(params.get("speed_reduction_percent", 5.0)),
        hysteresis=float(params.get("speed_hysteresis", 50.0)),
        cooldown=float(params.get("action_cooldown_seconds", 900.0)),
    )


async def fetch_last_setpoint(asset: str) -> float | None:
    """The stored speed_setpoint of the asset (None when nothing is stored): what a relative change starts from
    until the live stream delivers one. Needs `kelvin.permission.storage.read`."""
    rows = await app.api.timeseries.get_timeseries_last(
        data={"selectors": [{"resource": str(KRNAssetDataStream(asset, "speed_setpoint"))}]}
    )
    for row in rows:
        if isinstance(row.last_value, (int, float)):
            return float(row.last_value)
    return None


@app.stream(inputs=["speed_setpoint"])  # the setpoint this app commands, read back so a change can be relative to it
async def track_setpoint(msg: AssetDataMessage) -> None:
    _state.setdefault(msg.resource.asset, AssetState()).setpoint = float(msg.payload)


@app.stream(inputs=["motor_speed"])
async def check_speed(msg: AssetDataMessage) -> None:
    asset = msg.resource.asset
    params = app.assets[asset].parameters
    limits = _limits(params)
    speed = float(msg.payload)
    st = _state.setdefault(asset, AssetState())

    if speed <= limits.max_speed - limits.hysteresis:
        st.open = False  # back in band: the next excursion may recommend, after the cooldown
        return
    if speed <= limits.max_speed:
        return  # inside the hysteresis band: no change either way
    if st.setpoint is None and not st.looked_up:
        try:  # once per asset: the stored value seeds it; an API error is retried on the next sample
            st.setpoint = await fetch_last_setpoint(asset)
            st.looked_up = True
        except Exception:
            logger.error("could not read the stored setpoint", asset=asset, exc_info=True)
    if st.setpoint is None:
        logger.warning("speed above limit but no setpoint seen yet", asset=asset, speed=speed)
        return  # nothing to recommend relative to; the next setpoint reading arms the asset
    now = app.clock.perf_counter()
    if st.raised_at is not None:
        since = now - st.raised_at
        if since < limits.cooldown or (st.open and since < EXPIRATION.total_seconds()):
            return  # too soon after the last one, or the one sent is still open

    target = st.setpoint * (1 - limits.reduction_percent / 100)
    st.open, st.raised_at = True, now  # record BEFORE awaiting: handlers run concurrently
    logger.warning("speed above limit", asset=asset, speed=speed, max_speed=limits.max_speed, target=target)
    await app.publish(
        Recommendation(
            resource=KRNAsset(asset),
            type="speed_reduction",
            description=(
                f"Motor speed {speed:.0f} rpm exceeds {limits.max_speed:.0f} rpm; reduce the setpoint "
                f"from {st.setpoint:.0f} to {target:.0f} rpm ({limits.reduction_percent:g}% less)."
            ),
            control_changes=[
                ControlChange(
                    resource=KRNAssetDataStream(asset, "speed_setpoint"),
                    payload=target,
                    expiration_delta=timedelta(minutes=10),  # clock starts when accepted
                    retries=3,
                    retry_interval=60,
                )
            ],
            evidences=[
                Markdown(
                    title="Why",
                    markdown=(
                        f"Observed **{speed:.0f} rpm**, limit **{limits.max_speed:.0f} rpm**; "
                        f"setpoint **{st.setpoint:.0f} rpm**."
                    ),
                )
            ],
            expiration_date=EXPIRATION,
            auto_accepted=bool(params.get("closed_loop", False)),
        )
    )


if __name__ == "__main__":
    app.run()
