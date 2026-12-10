"""Multi-input decision with the publish guard.

Shape: `@app.stream` only caches the latest value of each input per asset (value + arrival time on the
app clock); `@app.timer` evaluates ONE decision per asset per tick through the guard: complete (every
input present), fresh (none older than `max_input_age_seconds`), edge (publish when the condition
changes), cooldown (while it persists, re-publish at most once per `action_cooldown_seconds`). One
output per decision, never one per arriving message.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Boolean

app = KelvinApp()
INPUTS = ("pump_running", "flow_rate")
OUTPUT = "dry_run_alert"
EVALUATE_EVERY = 60  # seconds; fixed at startup, never per asset


@dataclass
class AssetState:
    values: dict[str, bool | float | str] = field(default_factory=dict)  # latest payload per input, never object
    seen_at: dict[str, float] = field(default_factory=dict)  # arrival time, app.clock.perf_counter()
    active: bool = False  # condition held at the last evaluation (edge)
    published_at: float | None = None  # last True publish, same clock (cooldown)


_state: dict[str, AssetState] = {}


def _condition(values: dict[str, bool | float | str], min_flow: float) -> bool:
    """The decision: pump running while the flow is below the per-asset minimum."""
    return bool(values["pump_running"]) and float(values["flow_rate"]) < min_flow


@app.stream(inputs=list(INPUTS))
async def cache_input(msg: AssetDataMessage) -> None:
    st = _state.setdefault(msg.resource.asset, AssetState())
    st.values[msg.resource.data_stream] = msg.payload
    st.seen_at[msg.resource.data_stream] = app.clock.perf_counter()


@app.timer(interval=EVALUATE_EVERY)
async def evaluate() -> None:
    now = app.clock.perf_counter()
    for asset, st in list(_state.items()):
        info = app.assets.get(asset)
        if info is None or any(name not in st.values for name in INPUTS):  # 1. complete
            logger.debug("skip: inputs incomplete", asset=asset, have=sorted(st.values))
            continue
        max_age = float(info.parameters.get("max_input_age_seconds", 21600))
        if any(now - st.seen_at[name] > max_age for name in INPUTS):  # 2. fresh
            logger.debug("skip: stale input", asset=asset, max_age=max_age)
            continue
        condition = _condition(st.values, float(info.parameters.get("min_flow_rate", 5.0)))
        rising, falling, st.active = condition and not st.active, st.active and not condition, condition
        if falling:  # 3. edge, clearing: a flag goes back to False exactly once
            logger.info("cleared", asset=asset, **st.values)
            await app.publish(Boolean(resource=KRNAssetDataStream(asset, OUTPUT), payload=False))
            continue
        if not condition:
            continue
        cooldown = float(info.parameters.get("action_cooldown_seconds", 3600))
        if not rising and st.published_at is not None and now - st.published_at < cooldown:  # 4. cooldown
            continue
        st.published_at = now  # record BEFORE awaiting: handlers run concurrently
        logger.info("raised", asset=asset, rising=rising, **st.values)
        await app.publish(Boolean(resource=KRNAssetDataStream(asset, OUTPUT), payload=True))


if __name__ == "__main__":
    app.run()
