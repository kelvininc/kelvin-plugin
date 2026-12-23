# Key-value store (Python)

The page is [../store.md](../store.md) (declaration, what the operator sets, platform rules); this is its Python side.

## Code
```python
import os

from kelvin.application import KelvinApp
from kelvin.krn import KRNAssetDataStream
from kelvin.logs import logger
from kelvin.message import AssetDataMessage, Number
from kelvin.store import AsyncKelvinStore, StoreUnavailableError

app = KelvinApp()
store = AsyncKelvinStore()  # no arguments, no I/O; off the platform it is disabled and every call raises

# One key space for the whole cluster: start keys with what the data belongs to (KELVIN_APP_NAME: the app, across
# its workloads; KELVIN_WORKLOAD_NAME: one workload; plus the asset for an asset's). Here: per asset, any workload.
PREFIX = (os.environ.get("KELVIN_APP_NAME") or "meter-increments") + "."


@app.stream(inputs=["meter_total"])
async def publish_increment(msg: AssetDataMessage) -> None:
    """The increase since the previous reading. That reading lives in the store, so after a restart or a
    redeploy the first reading gives the increase over the downtime instead of starting over."""
    asset = msg.resource.asset
    key = f"{PREFIX}{asset}.last_total"  # an asset name with two dots in a row makes it invalid: ValueError
    total = float(msg.payload)
    try:
        previous = await store.get(key)  # None: never stored, or a stored null (whatever the default)
    except StoreUnavailableError as ex:  # the API is down after the client's retries, or there is no store
        logger.warning("store unavailable; reading skipped, the next one covers it", asset=asset, error=str(ex))
        return
    if isinstance(previous, (int, float)) and not isinstance(previous, bool) and total >= previous:
        increment = total - previous
        output = KRNAssetDataStream(asset, "meter_increment")
        if not await app.publish(Number(resource=output, payload=increment, timestamp=msg.timestamp)):
            logger.warning("increment not published; the next reading covers it", asset=asset, increment=increment)
            return  # disconnected: the stored reading stays, so nothing is lost
        logger.info("increment published", asset=asset, total=total, increment=increment)
    else:  # first reading, or one below the stored reading: a meter reset (a late, out-of-order reading looks the same)
        logger.info("baseline stored", asset=asset, total=total)
    try:
        await store.put(key, total)  # after the publish: the stored reading never runs ahead of the outputs
    except StoreUnavailableError as ex:  # if it did not land, each reading counts this increase again until a put does
        logger.warning("store unavailable; reading may not be stored", asset=asset, error=str(ex))


@app.on_disconnect  # one per app: a second replaces the first, so in an app that has one, add the aclose() to it
async def close_store() -> None:
    await store.aclose()  # at shutdown, on the app's loop: a pool left open when its loop closes cannot be closed


if __name__ == "__main__":
    app.run()
```

## Configuration and parameters
Nothing: `AsyncKelvinStore()` takes no arguments (the platform gives the deployment the address), and `timeout=`
(seconds per request, default 10) is its only knob.

## Test
```python
import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import main
import pytest
from main import PREFIX, app

from kelvin.krn import KRNAssetDataStream
from kelvin.message import Number
from kelvin.store import AsyncKelvinStore
from kelvin.testing import KelvinAppTest, ManifestBuilder

APP_YAML = Path(__file__).resolve().parents[1] / "app.yaml"
KEY = PREFIX + "meter-01.last_total"


class FakeStore:
    """The Store API in memory, as an httpx.MockTransport handler: get and put."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.puts: list[tuple[str, dict[str, Any]]] = []  # (key, body) of every put
        self.timeouts: list[bool] = []  # the next puts time out; True: after the write landed

    def __call__(self, request: httpx.Request) -> httpx.Response:
        key = unquote(request.url.raw_path.decode().removeprefix("/v1/keys/"))  # a "/" inside a key is %2F
        if request.method == "PUT":
            landed = self.timeouts.pop(0) if self.timeouts else None
            if landed is False:
                raise httpx.ReadTimeout("read timed out")
            body = json.loads(request.content)
            self.puts.append((key, body))
            self.data[key] = body["value"]
            if landed:
                raise httpx.ReadTimeout("read timed out")
            return httpx.Response(200, json={"key": key, "revision": len(self.puts)})
        if key not in self.data:
            return httpx.Response(404, json={"name": "err_store_key_not_found", "title": "Key not found"})
        return httpx.Response(200, json={"key": key, "value": self.data[key], "revision": len(self.puts)})


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    """main.store on the in-memory API; the client is enabled only with the address the platform injects."""
    fake = FakeStore()
    monkeypatch.setenv("KELVIN_STORE_API_ADDRESS", "127.0.0.1")
    monkeypatch.setenv("KELVIN_STORE_API_PORT", "9000")
    monkeypatch.setattr(main, "store", AsyncKelvinStore(transport=httpx.MockTransport(fake)))
    return fake


def _harness() -> KelvinAppTest:
    manifest = ManifestBuilder.from_app_yaml(APP_YAML).add_asset("meter-01").add_asset("meter-02").build()
    return KelvinAppTest(app, manifest=manifest)


async def _read(harness: KelvinAppTest, asset: str, total: float) -> None:
    await harness.publish(Number(resource=KRNAssetDataStream(asset, "meter_total"), payload=total))
    await harness.run_until_idle()


def _increments(harness: KelvinAppTest) -> list[tuple[str, float]]:
    return [
        (o.resource.asset, o.payload)
        for o in harness.outputs
        if isinstance(o.resource, KRNAssetDataStream) and o.resource.data_stream == "meter_increment"
    ]


def test_the_store_is_closed_at_shutdown() -> None:
    assert app.on_disconnect.__name__ == "close_store"


@pytest.mark.asyncio
async def test_the_first_reading_is_stored_as_the_baseline(api: FakeStore) -> None:
    async with _harness() as harness:
        await _read(harness, "meter-01", 100.0)
    assert _increments(harness) == []
    assert api.puts == [(KEY, {"value": 100.0})]


@pytest.mark.asyncio
async def test_a_restart_resumes_from_the_stored_reading(api: FakeStore) -> None:
    async with _harness() as harness:
        await _read(harness, "meter-01", 100.0)
    async with _harness() as restarted:  # a restart or a redeploy: nothing left in memory
        await _read(restarted, "meter-01", 112.5)
    assert _increments(restarted) == [("meter-01", 12.5)]
    assert api.data[KEY] == 112.5


@pytest.mark.asyncio
async def test_a_meter_reset_starts_a_new_baseline(api: FakeStore) -> None:
    async with _harness() as harness:
        for total in (100.0, 5.0, 7.0):
            await _read(harness, "meter-01", total)
    assert _increments(harness) == [("meter-01", 2.0)]


@pytest.mark.asyncio
async def test_each_asset_keeps_its_own_reading(api: FakeStore) -> None:
    async with _harness() as harness:
        for asset, total in (("meter-01", 100.0), ("meter-02", 50.0), ("meter-01", 110.0), ("meter-02", 55.0)):
            await _read(harness, asset, total)
    assert _increments(harness) == [("meter-01", 10.0), ("meter-02", 5.0)]
    assert sorted(api.data) == [KEY, PREFIX + "meter-02.last_total"]


@pytest.mark.asyncio
async def test_an_increment_not_published_goes_out_with_the_next(
    api: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def disconnected(message: Number) -> bool:
        return False  # what publish returns while the app is disconnected

    async with _harness() as harness:
        await _read(harness, "meter-01", 100.0)
        with monkeypatch.context() as patched:
            patched.setattr(app, "publish", disconnected)
            await _read(harness, "meter-01", 112.5)
        await _read(harness, "meter-01", 120.0)
    assert _increments(harness) == [("meter-01", 20.0)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("landed", "published"), [(True, [12.5, 7.5]), (False, [12.5, 20.0])])
async def test_a_put_that_times_out(api: FakeStore, landed: bool, published: list[float]) -> None:
    """Landed: nothing lost. Not landed: the next reading counts 100 to 112.5 again."""
    async with _harness() as harness:
        await _read(harness, "meter-01", 100.0)
        api.timeouts.append(landed)
        await _read(harness, "meter-01", 112.5)
        await _read(harness, "meter-01", 120.0)
    assert [value for _, value in _increments(harness)] == published


@pytest.mark.asyncio
async def test_without_the_store_the_app_still_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KELVIN_STORE_API_ADDRESS", raising=False)
    monkeypatch.delenv("KELVIN_STORE_API_PORT", raising=False)
    monkeypatch.setattr(main, "store", AsyncKelvinStore())  # as off the platform: disabled, every call raises
    assert not main.store.enabled
    async with _harness() as harness:
        for total in (100.0, 112.5):
            await _read(harness, "meter-01", total)
    assert _increments(harness) == []
```

## Rules
- **Not tied to `KelvinApp`.** `AsyncKelvinStore` (asyncio) and `KelvinStore` (blocking, thread-safe, `close()`)
  need no app object: an importer's loop, an exporter, a script or a docker app with the SDK installed use them
  the same way. In a SmartApp, `KelvinStore` goes in a plain `def` handler (it runs in a worker thread), never in
  an `async def` one (it blocks the loop).
- **Disabled off the platform.** Without the address the platform injects, construction logs `Shared store
  disabled: ...`, `enabled` is `False` and every operation raises `StoreUnavailableError`. Never wrap
  construction in `try`: catch the error per call.
- **The calls.** `put(key, value, ttl=None)`, `create(key, value, ttl=None)` (`KeyExistsError`) and
  `update(key, value, revision=..., ttl=None)` (`RevisionMismatchError`; `KeyNotFoundError` when missing or
  expired) return the new revision; `ttl` is an `int` of seconds. `get(key, default=None)` returns the default
  only for a missing or expired key: a stored `null` comes back as `None` whatever the default, and
  `get_entry(key)` tells them apart (`None`, or an `Entry` with the `revision` for `update`). `delete(key)` on a
  missing key is no error; `keys(prefix)` lists sorted names.
- **Store after the effect.** Put the new state after the publish it records went out: `app.publish` returns
  `False` while disconnected and a put that times out may have landed, so putting first loses an increase;
  putting after only counts one again, on every reading until a put lands.
- **Errors**, all `StoreError` subclasses carrying the API's `status`, `name`, `title`, `description`,
  `solution`: `KeyExistsError` and `RevisionMismatchError` (both `StoreConflictError`), `KeyNotFoundError`,
  `InvalidRequestError`, `ValueTooLargeError`, `TooManyKeysError`, `StoreFullError`, `StoreUnavailableError`
  (no address, a watch that ended, or a refused connection or 503 after three attempts in all; a read timeout
  raises at once). Catch the class the flow expects; never catch `StoreError` and go on as if the write landed.
  A bad key, prefix, `ttl` or `revision` raises `ValueError` before any request; a value `json.dumps` refuses
  raises `TypeError` (bytes, objects), NaN and infinity `ValueError`.
- **Watch.** `watch(prefix=None, include_current=False)` yields `WatchEvent(op, key, value, revision, updated)`
  (`WatchOp.PUT`, `DELETE`, `EXPIRED`; one `READY`, empty `key`, after the current values with
  `include_current=True`). It never returns: it raises `StoreUnavailableError` when the stream ends or is silent
  for 60 s, so loop in an `@app.task` (catch it inside the loop: an escaping error ends the task for good), sleep
  on `app.clock`, watch again with `include_current=True` and skip an event whose `revision` is not newer than
  the last one applied to its key (per key: the replay does not come in revision order). A key deleted or
  expired meanwhile sends nothing: note every key the replay sends, skipped or not, and at `READY` drop from a
  copy of the keys the ones not among them. A `break` leaves the stream open: stop with `await events.aclose()`
  or `contextlib.aclosing`.
- **Tests.** `transport=httpx.MockTransport(handler)` (httpx comes with the SDK) puts a client on an in-memory
  API: set the address variables (the fixture above) before building it, put it in `main.store` with
  `monkeypatch.setattr` and read `main.store`, never `from main import store`; two harness sessions on one fake
  are a restart. The module-scope client logs the disabled warning at import: harmless. `kelvin.store` is newer
  than `kelvin-python-sdk` 0.5.1: an older SDK fails at `from kelvin.store import ...`.
- **A fake for `create`, `update` and `watch`.** The fake above answers only `GET` and `PUT` on `/v1/keys/{key}`.
  One that routes more drops the query from `request.url.raw_path.decode()` (`.split("?", 1)[0]`), then splits the path
  on `/` and unquotes each part (`key, *action = ...`), so a key holding `%2F` stays one key. `create` is
  `POST /v1/keys/{key}/create` and must answer 201 `{"key", "revision"}` (409 raises `KeyExistsError`; a 200 is a
  malformed response, `StoreError`). `update` is
  `POST /v1/keys/{key}/update` with `revision` in the body: 200 `{"key", "revision"}`, 409
  (`RevisionMismatchError`) or 404 (`KeyNotFoundError`). `watch` is `GET /v1/watch` (`prefix` and
  `include_current=true|false` in the query), answered `httpx.Response(200, headers={"content-type":
  "text/event-stream"}, content=...)` with one `b'event: put\ndata: {"key": ..., "value": ..., "revision": ...}\n\n'`
  per key and, with `include_current`, `b'event: ready\ndata: {}\n\n'` after them; the end of the content is a
  dropped stream (`StoreUnavailableError`).
