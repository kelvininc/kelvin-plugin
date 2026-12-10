"""Tumbling window statistics SmartApp.

Shape: @app.task iterating a tumbling window -> pandas DataFrame per asset -> publish aggregates.
Uses windows, so `pyproject.toml` needs `kelvin-python-sdk[ai]`.
"""

from __future__ import annotations

from datetime import timedelta

import pandas as pd

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import Number

app = KelvinApp()


async def publish_stats(asset: str, df: pd.DataFrame) -> None:
    """Aggregate one window of one asset and publish the results."""
    if df.empty:
        return
    mean = float(df["pressure"].mean())
    maximum = float(df["pressure"].max())
    if pd.isna(mean) or pd.isna(maximum):
        return
    logger.info("window stats", asset=asset, mean=mean, max=maximum, points=len(df))
    await app.publish(Number(resource=KRNAssetDataStream(asset, "pressure_mean"), payload=mean))
    await app.publish(Number(resource=KRNAssetDataStream(asset, "pressure_max"), payload=maximum))


@app.task
async def window_stats() -> None:
    window = timedelta(seconds=int(app.app_configuration.get("window_seconds", 60)))
    async for asset, df in app.tumbling_window(window_size=window, inputs=["pressure"]).stream():
        try:
            await publish_stats(asset, df)
        except Exception:  # an exception that escapes an @app.task ends it for good (the app stays up)
            logger.error("window skipped", asset=asset, exc_info=True)


if __name__ == "__main__":
    app.run()
