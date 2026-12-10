# Runtime behaviour: what the SDK does that the code must account for (Python)

What every language shares (the credentials the platform injects) is on [../runtime-behaviour.md](../runtime-behaviour.md); this file is the Python SDK's behaviour, checked in the `kelvin.testing` harness or in the SDK source (`kelvin/application/client.py`, `kelvin/message/`). The rules every page relies on (start order, silent reconnect, what an exception ends, sync handlers, timestamps, queues) are in [SKILL.md](../SKILL.md#python-sdk).

## Lifecycle details
- An exception in `on_connect` is logged (`Error invoking callback`) and re-raised: `connect()` fails and `app.run()` exits. Catch what can fail in there.
- `@app.on_disconnect` runs only at shutdown, after the tasks are cancelled, never on a dropped connection ([health-ha.md](../health-ha.md) for readiness).
- `@app.timer(interval=0)` fails like a task that raised, after connect.
- An `async def` wrapped by a plain decorator looks sync to the SDK: it is called in the worker thread and the coroutine it returns is awaited on the loop.
- A sync handler publishes through the app's loop:
  ```python
  import asyncio

  from kelvin.krn import KRNAssetDataStream
  from kelvin.message import AssetDataMessage, Number


  @app.stream(inputs=["temperature"])
  def convert(msg: AssetDataMessage) -> None:  # blocking work is fine here, it is off the loop
      out = Number(resource=KRNAssetDataStream(msg.resource.asset, "temperature_f"), payload=float(msg.payload) * 1.8 + 32)
      asyncio.run_coroutine_threadsafe(app.publish(out), app.loop).result(timeout=10)
  ```

## Messages and serialization
- `Number`, `Boolean` and `String` validate the payload at construction: `NaN`, `None` or a wrong type is a pydantic `ValidationError` in the handler, before anything is sent.
- An `object` payload (`Message(type=KMessageTypeData(primitive="object", icd=...))`) is encoded at publish: `None` raises `ValueError`, a numpy integer or an arbitrary object raises `PydanticSerializationError`, and `NaN` inside it is sent as `null` without error. Convert numpy values with `.item()` and replace `NaN` before publishing. The test harness encodes every output the same way, so these fail in tests too.
- Builder expirations (`expiration_date=timedelta(...)`, `expiration_delta`) count from the wall clock like `Message.timestamp`: in tests assert the delta or the presence, never a date computed from virtual time.
- `app.publish` sends what it is given: nothing checks the datastream against the runtime manifest at run time, and the platform drops an undeclared output (a typo, or a stream only under `control_changes.inputs`). The test harness warns about it during development ([testing.md](testing.md)).

## Routing
- A message on a `control_changes.inputs` datastream goes to `@app.on_control_change` and also to any `@app.stream` that names the same datastream. Name control-change inputs in a stream handler only when it should see them.
- `@app.stream` resolves its asset list at connect: an asset added later by a runtime manifest gets no delivery until restart; `stream_filter(filters.input_equals(...))` does see it ([app-io.md](../app-io.md)).

## Symptom to cause

| What you see | Usual cause | Check |
| --- | --- | --- |
| No output at all | the asset is not in the manifest; the handler never registered; the input is not under `data_streams.inputs`; data arrived during `on_connect` | `unknown asset` in the log; `app.tasks`; the handler's input names against `data_streams.inputs` (validate does not read the code) |
| An output never shows on the platform | the stream the code publishes on is not declared as an output (a typo, or only under `control_changes.inputs`) | the name in the code against `data_streams.outputs` (nothing logs it); a test that makes the handler publish shows an `UndeclaredOutputWarning` |
| The app exits at start | `on_connect` raised | `Error invoking callback` in the log |
| `ValidationError` or `PydanticSerializationError` from `app.publish` | `NaN`/`None` in a primitive, numpy scalars or objects in an `object` payload | Messages and serialization above |
| A timer never fires | `interval <= 0`, or a sync handler blocking longer than the interval (`Timer is overlapping`) | [timers-schedules-tasks.md](../timers-schedules-tasks.md) |
| A setpoint command also reaches a stream handler | the datastream is in `control_changes.inputs` and in that `@app.stream` | Routing above |

