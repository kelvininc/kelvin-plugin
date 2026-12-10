"""Configuration-driven poller SmartApp.

Shape: one `@app.task` loop: re-read `app.app_configuration` -> GET the configured URL once per asset ->
publish the value to the asset's declared output -> sleep the configured interval on `app.clock`. A
runtime configuration edit applies at once: `on_app_configuration` wakes the loop, which re-reads the
configuration and polls, without a restart.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import Number

app = KelvinApp()
TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests inject httpx.MockTransport here


@dataclass(frozen=True)
class Settings:
    api_url: str
    interval: float  # seconds between two polls
    timeout: float  # seconds per request


_in_use: dict[str, Any] = {}  # the configuration the running cycle read: the "old" value on an update
# "wake": set by on_app_configuration so the loop stops sleeping and polls with the new values. Created by
# poll_loop, not at import: an asyncio.Event binds to the first event loop that waits on it (tests use one per test).
_signals: dict[str, asyncio.Event] = {}


def _settings(config: Mapping[str, Any]) -> Settings:
    """Typed values, with code defaults equal to defaults.configuration in app.yaml."""
    return Settings(
        api_url=str(config.get("api_url", "http://localhost:8080/readings")),
        interval=max(1.0, float(config.get("poll_interval_seconds", 300))),  # never a busy loop
        timeout=float(config.get("request_timeout_seconds", 10)),
    )


async def fetch_temperature(client: httpx.AsyncClient, url: str, site: str) -> float:
    """One GET per asset: the provider is asked for the site by the asset name."""
    response = await client.get(url, params={"site": site})
    response.raise_for_status()
    return float(response.json()["temperature"])


async def poll_once(settings: Settings) -> int:
    published = 0
    async with httpx.AsyncClient(transport=TRANSPORT, timeout=settings.timeout) as client:
        for site in list(app.assets):
            try:
                value = await fetch_temperature(client, settings.api_url, site)
                msg = Number(resource=KRNAssetDataStream(site, "ambient_temperature"), payload=value)
            except Exception as exc:  # HTTP error, timeout, bad JSON, a missing field, a bad api_url: skip the site
                logger.warning("poll failed", site=site, url=settings.api_url, error=str(exc))
                continue
            await app.publish(msg)
            published += 1
    return published


async def _sleep_or_wake(wake: asyncio.Event, seconds: float) -> None:
    """Sleep the interval on app.clock (virtual in tests), or return early when the configuration changed."""
    sleep = asyncio.ensure_future(app.clock.sleep(seconds))
    woken = asyncio.ensure_future(wake.wait())
    try:
        await asyncio.wait({sleep, woken}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        sleep.cancel()
        woken.cancel()


@app.task
async def poll_loop() -> None:
    wake = _signals["wake"] = asyncio.Event()
    settings = _settings({})  # the code defaults, kept if a cycle cannot read the configuration
    while True:
        wake.clear()  # a change from here on (during the poll too) cuts the sleep below short
        try:
            _in_use.clear()
            _in_use.update(app.app_configuration)  # re-read every cycle: a runtime edit applies from here
            settings = _settings(_in_use)
            count = await poll_once(settings)
            logger.info("poll cycle done", published=count, url=settings.api_url)
        except Exception:  # per cycle: an exception escaping the loop would end this task for good
            logger.error("poll cycle failed", exc_info=True)
        await _sleep_or_wake(wake, settings.interval)


@app.on_app_configuration
async def on_app_configuration(config: dict[str, Any]) -> None:
    # Fires only when the configuration changes after the first manifest, with the whole new dictionary.
    # Wake the loop to poll now. Log key names only: secrets arrive resolved.
    changed = sorted(k for k in {*_in_use, *config} if _in_use.get(k) != config.get(k))
    logger.info("configuration updated, polling now", changed=changed)
    wake = _signals.get("wake")
    if wake is not None:  # the loop is running: cut its sleep short
        wake.set()


if __name__ == "__main__":
    app.run()
