"""REST polling importer.

Shape: manual async loop -> poll one URL per mapped endpoint -> pick JSON fields -> publish to the
asset/datastream the operator mapped in the Kelvin UI. Routing is built from runtime configuration,
never hardcoded. Pure helpers (`extract_field`, `coerce`, `join_url`) are unit-tested without the platform.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any, Mapping

import httpx

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import KMessageTypeData, Message

app = KelvinApp()
PRIMITIVES = ("number", "string", "boolean")
DEFAULT_POLL_INTERVAL = 30.0  # seconds, when the configuration has no usable value
MIN_POLL_INTERVAL = 1.0  # seconds: a zero, negative or unreadable value must not become a busy loop on the endpoint
TRUE_WORDS = ("true", "1", "yes", "on")
FALSE_WORDS = ("false", "0", "no", "off")

# Streams already reported as unmapped: routes are rebuilt every poll, the warning is logged once.
_unmapped_reported: set[tuple[str, str]] = set()


@dataclass(frozen=True)
class Route:
    asset: str
    stream: str
    field: str
    primitive: str


def join_url(base_url: str, path: str) -> str:
    """Exactly one slash between the base and the path, whether or not the operator typed one."""
    return base_url.rstrip("/") + "/" + path.lstrip("/")


def extract_field(payload: Any, dotted: str) -> Any:
    """Walk `a.b.0.c` through dicts and lists. Returns None when the path is missing."""
    current: Any = payload
    for part in dotted.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            idx = int(part)
            current = current[idx] if idx < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def coerce(value: Any, primitive: str) -> Any:
    """The JSON value as the mapped primitive; ValueError when it cannot be read as one (never a silent default)."""
    if primitive == "number":
        return float(value)
    if primitive == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)  # 0 is False, anything else True
        word = str(value).strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
        raise ValueError(f"not a boolean: {value!r}")
    if primitive == "string":
        return str(value)
    raise ValueError(f"unknown primitive {primitive!r}; the io form allows {', '.join(PRIMITIVES)}")


def build_routes() -> dict[str, list[Route]]:
    """endpoint path -> routes, read from the deployed asset/datastream mapping."""
    routes: dict[str, list[Route]] = {}
    for asset_name, info in app.assets.items():
        for stream_name, ds in info.datastreams.items():
            cfg = ds.configuration or {}
            path, field = cfg.get("path"), cfg.get("field")
            if not path or not field:
                if (asset_name, stream_name) not in _unmapped_reported:
                    _unmapped_reported.add((asset_name, stream_name))
                    logger.warning("stream not mapped: path or field missing", asset=asset_name, stream=stream_name)
                continue
            routes.setdefault(str(path), []).append(
                Route(asset_name, stream_name, str(field), str(cfg.get("primitive", "number")))
            )
    return routes


async def poll_once(client: httpx.AsyncClient, base_url: str, routes: dict[str, list[Route]]) -> int:
    published = 0
    for path, targets in routes.items():
        try:
            response = await client.get(join_url(base_url, path))
            response.raise_for_status()
            body = response.json()
        except Exception as exc:  # HTTP error, timeout, bad JSON, a bad base_url (httpx.InvalidURL): skip this path
            logger.warning("poll failed", path=path, error=str(exc))
            continue
        for route in targets:
            raw = extract_field(body, route.field)
            if raw is None:
                logger.warning("field missing", path=path, field=route.field, asset=route.asset)
                continue
            try:
                # the message too: it rejects NaN/inf that float() reads from "NaN" (ValidationError is a ValueError)
                msg = Message(
                    type=KMessageTypeData(primitive=route.primitive),
                    resource=KRNAssetDataStream(route.asset, route.stream),
                    payload=coerce(raw, route.primitive),
                )
            except (TypeError, ValueError) as exc:
                logger.warning("cannot coerce", field=route.field, value=raw, primitive=route.primitive, error=str(exc))
                continue
            await app.publish(msg)
            published += 1
    return published


def poll_interval(config: Mapping[str, Any]) -> float:
    """Seconds between polls from the configuration: a number of at least MIN_POLL_INTERVAL, else the default, logged."""
    raw = config.get("poll_interval_seconds", DEFAULT_POLL_INTERVAL)
    try:
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(value)  # "nan" would pass the floor below and sleep 0, "inf" would sleep for good
    except (TypeError, ValueError):
        logger.warning(
            "poll_interval_seconds is not a number; using the default", value=raw, default=DEFAULT_POLL_INTERVAL
        )
        return DEFAULT_POLL_INTERVAL
    if value < MIN_POLL_INTERVAL:
        logger.warning("poll_interval_seconds below the minimum", value=value, minimum=MIN_POLL_INTERVAL)
        return MIN_POLL_INTERVAL
    return value


async def poll_cycle() -> None:
    """One poll of every mapped endpoint. A failure is logged, never raised: the loop in main() goes on."""
    config = app.app_configuration  # re-read each cycle so runtime updates apply
    try:
        base_url = str(config.get("base_url", "http://localhost:8080"))
        timeout = float(config.get("request_timeout_seconds", 10))
        async with httpx.AsyncClient(timeout=timeout) as client:
            count = await poll_once(client, base_url, build_routes())
        logger.info("poll cycle done", published=count)
    except Exception:  # publish, routing, a bad configuration value: this cycle only
        logger.error("poll cycle failed", exc_info=True)


async def main() -> None:
    await app.connect()
    while True:
        started = time.monotonic()
        await poll_cycle()
        interval = poll_interval(
            app.app_configuration
        )  # re-read each cycle: a runtime edit applies from the next sleep
        await asyncio.sleep(max(0.0, interval - (time.monotonic() - started)))  # the period, not period plus work


if __name__ == "__main__":
    asyncio.run(main())
