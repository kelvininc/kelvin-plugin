"""Scheduled report SmartApp.

Shape: @app.schedule -> timeseries API read (historical data, NOT a stream input) -> publish outputs.
The API call lives in its own function so tests can monkeypatch it.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import Number, String

app = KelvinApp()


async def _hourly(asset: str, stream: str, end: datetime, agg: str) -> list[float]:
    """One `agg` value per hour of the 24 h before `end`, in order, hours without data left out.

    `time_bucket` takes us/ms/s/m/h only ("1d" is a 400), and buckets are aligned to the clock, not to
    `start_time`: a single "24h" bucket over 08:00 -> 08:00 comes back as two (midnight-aligned) partial
    buckets. So the day is read as hourly buckets and combined here.
    """
    series = await app.api.timeseries.get_timeseries_range(
        data={
            "start_time": end - timedelta(days=1),
            "end_time": end,
            "selectors": [{"resource": str(KRNAssetDataStream(asset, stream))}],
            "agg": agg,
            "time_bucket": "1h",
            "fill": "none",
        }
    )
    return [float(p.payload) async for p in series if isinstance(p.payload, (int, float))]


async def fetch_daily_mean(asset: str, stream: str, end: datetime) -> float | None:
    """Sample-weighted mean of `stream` for `asset` over the 24 h before `end` (None when no data).

    Sum of the hourly sums over the sum of the hourly counts: a mean of the hourly means would weigh an
    hour with one sample the same as an hour with thousands (gaps, report by exception, outages).
    """
    sums, counts = await _hourly(asset, stream, end, "sum"), await _hourly(asset, stream, end, "count")
    total = sum(counts)
    return sum(sums) / total if total else None


# The schedule is fixed at import time: change `cron` / `timezone` here, not in the configuration.
@app.schedule(cron="0 8 * * *", timezone="UTC", name="daily_report")
async def daily_report() -> None:
    stream = str(app.app_configuration.get("source_stream", "flow_rate"))
    now = app.clock.now()
    for asset in list(app.assets):
        try:  # one asset's API error (a missing stream, a transient 500) must not cost the others their report
            mean = await fetch_daily_mean(asset, stream, now)
        except Exception:
            logger.error("report failed", asset=asset, stream=stream, exc_info=True)
            continue
        if mean is None:
            logger.warning("no data for report", asset=asset, stream=stream)
            await app.publish(
                String(resource=KRNAssetDataStream(asset, "daily_report"), payload="no data", timestamp=now)
            )
            continue
        logger.info("daily report", asset=asset, mean=mean)
        # The outputs describe the window that ended now, so they carry its end as their timestamp.
        await app.publish(Number(resource=KRNAssetDataStream(asset, "daily_mean_flow"), payload=mean, timestamp=now))
        await app.publish(
            String(
                resource=KRNAssetDataStream(asset, "daily_report"), payload=f"mean {stream}: {mean:.2f}", timestamp=now
            )
        )


if __name__ == "__main__":
    app.run()
