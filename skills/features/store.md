# Key-value store

## Intent
Keep small state outside the app's memory: it survives a restart or a redeploy of the workload, and other workloads on the same cluster can read and write it. A key-value service the platform runs beside the apps, like a small Redis; the SDK has its client. For a last reading, a cursor, a counter, a flag; not for bulk data or history, and not for what the operator sets ([parameters.md](parameters.md), [configuration.md](configuration.md)).

## app.yaml
Nothing for the store: no section and no `api_permissions`, the platform gives every deployment its address. The block declares the example's streams.

```yaml
data_streams:
  inputs:
    - name: meter_total            # a cumulative reading (a totalizer)
      data_type: number
  outputs:
    - name: meter_increment        # the increase since the previous reading
      data_type: number
```

## ui_schemas
None: the store has no operator form.

## Code and tests
- Python: [python/store.md](python/store.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/store.md](java/store.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/store.md](csharp/store.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
Nothing for the operator to set. Keys and values belong to the code; a value another workload writes is seen at the next read.

## Rules
- **Every app type.** The store is a platform service, not part of the app runtime: a SmartApp, an importer, an exporter or a docker app can use it.
- **Off the platform.** Locally and in unit tests there is no store: the client starts disabled and every call fails as unavailable, so the app keeps running without it; tests give the client an in-memory API.
- **Keys say what the data belongs to.** Every workload on the cluster reads and writes every key, with no authentication: a bare `last_total` collides with every other app's. To keep keys apart, start them with the names the platform injects, chosen by the data: the app name (`KELVIN_APP_NAME`) for the app's data across all its workloads, the workload name (`KELVIN_WORKLOAD_NAME`) for one workload's own data, plus the asset name for an asset's data that must outlive a move to another workload (`meter-increments.meter-01.last_total`). Data other apps must find takes a fixed name they agree on.
- **Keys and values.** A key is dot-separated tokens of letters, digits and `- _ = /`; a prefix is whole tokens ending with a dot (`meter-increments.`). An asset name (lowercase letters, digits, `.`, `_`, `-`) fits inside a key unless it holds two dots in a row (`meter..01`): that key is refused before any request. A value is any JSON value, returned as written, up to the NATS max payload (1 MB by default; larger is refused as too large), and the store as a whole has a size limit (full): small state only.
- **Expiry (TTL).** A write can carry an expiry, whole seconds from that write; a key without one never expires. Every write sets the expiry anew, and a write without one clears it. An expired key reads as missing.
- **Several writers on one key.** Put writes whether the key exists or not: the last writer wins, which is enough for a key one workload owns. When several workloads or replicas change one key, create writes only when the key is absent and fails with a conflict when it exists; update writes only when the key is still at the revision the caller read, fails with a conflict when another write landed in between (read again and retry) and as not found when the key is gone. Revisions are one counter for the whole store: opaque, never computed.
- **Watch.** A watch streams the changes under a prefix as they happen (written with the value, deleted, expired), first replaying the current values when asked. Delivery is at most once: what happens while the app is disconnected is not replayed, and quick writes to one key may arrive as the last one only. The stream ends when the API restarts or the connection drops: watch again with the replay and skip, per key, an event whose revision is not newer than the last one applied to that key: revisions count for the whole store, and the replay does not come in their order. A key deleted or expired meanwhile sends nothing, and the replay sends every key that exists under the prefix: code that keeps a copy of the keys notes each key the replay sends, skipped or not, and when the replay ends drops the keys it holds that were not among them. Each open watch holds one of the API's watch slots: close one the code stops reading.
- **Listing.** A key listing returns at most 10 000 keys; past that it fails (too many keys): narrow the prefix.
- **Failures.** What the API answers: invalid key, prefix or body (400), not found (404, on update), conflict (409, on create and update), too large (413), too many keys (422), unavailable (503: its backend was unreachable and nothing was applied, so the client retries it), full (507). A request that fails midway (a read timeout) may have landed: it is not retried.

## See also
- [parameters.md](parameters.md) · [configuration.md](configuration.md) what the operator sets, which the app does not store
- [testing.md](testing.md) the harness · [runtime-behaviour.md](runtime-behaviour.md) restarts and shutdown
