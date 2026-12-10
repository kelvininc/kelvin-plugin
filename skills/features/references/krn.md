# KRN Reference (`kelvin.krn`)

## When to Use

Every class of the Python SDK's `kelvin.krn`: the `resource` of a message, a recommendation or an API record, and the
resource `kelvin.ha` elects on. The five kinds an app uses most, with their Java and C# forms, are in
[SKILL.md](../SKILL.md#krn); load this file for any other kind, or to parse, validate and compare KRNs.

## Format

A KRN is `krn:<namespace>:<namespace string>`. `str(krn)` and `krn.encode()` give that string, `krn.ns_id` and
`krn.ns_string` its two parts; each class also keeps its constructor arguments as attributes of the same names.

```python
from kelvin.krn import KRN, KRNAsset, KRNAssetDataStream

krn = KRNAssetDataStream("pump-001", "temperature")
assert str(krn) == "krn:ad:pump-001/temperature" and krn.asset == "pump-001"
assert KRN.from_string("krn:ad:pump-001/temperature") == krn  # equal by value
latest = {KRNAsset("pump-001"): 1.0}  # hashable: a dict key or a set member
```

## Classes

| Class | Namespace | String | Constructor |
| --- | --- | --- | --- |
| `KRNAsset` | `asset` | `krn:asset:<asset>` | `KRNAsset(asset)` |
| `KRNAssetDataStream` | `ad` | `krn:ad:<asset>/<data_stream>` | `KRNAssetDataStream(asset, data_stream)`; `.data` is `.data_stream` |
| `KRNAssetParameter` | `ap` | `krn:ap:<asset>/<parameter>` | `KRNAssetParameter(asset, parameter)` |
| `KRNAssetDataQuality` | `dqasset` | `krn:dqasset:<data_quality>:<asset>` | `KRNAssetDataQuality(asset, data_quality)`: the string puts the metric first |
| `KRNAssetDataStreamDataQuality` | `dqad` | `krn:dqad:<data_quality>:<asset>/<data_stream>` | `KRNAssetDataStreamDataQuality(asset, data_stream, data_quality)` |
| `KRNParameter` | `param` | `krn:param:<parameter>` | `KRNParameter(parameter)` |
| `KRNDatastream` | `datastream` | `krn:datastream:<datastream>` | `KRNDatastream(datastream)` |
| `KRNApp` | `app` | `krn:app:<app>` | `KRNApp(app)`; the default resource of `kelvin.ha` ([ha.md](ha.md)) |
| `KRNAppVersion` | `appversion` | `krn:appversion:<app>/<version>` | `KRNAppVersion(app, version)` |
| `KRNWorkload` | `wl` | `krn:wl:<node>/<workload>` | `KRNWorkload(node, workload)` |
| `KRNWorkloadAppVersion` | `wlappv` | `krn:wlappv:<node>/<workload>:<app>/<version>` | `KRNWorkloadAppVersion(node, workload, app, version)` |
| `KRNRecommendation` | `recommendation` | `krn:recommendation:<recommendation_id>` | `KRNRecommendation(recommendation_id)` |
| `KRNRecommendationWorkloadAppVersion` | `rwlappv` | `krn:rwlappv:<recommendation_id>:<node>/<workload>:<app>/<version>` | `KRNRecommendationWorkloadAppVersion(recommendation_id, node, workload, app, version)` |
| `KRNUser` | `user` | `krn:user:<user>` | `KRNUser(user)` |
| `KRNServiceAccount` | `srv-acc` | `krn:srv-acc:<service_account>` | `KRNServiceAccount(service_account)` |
| `KRNJob` | `job` | `krn:job:<job>/<job_run_id>` | `KRNJob(job, job_run_id)` |
| `KRNSchedule` | `schedule` | `krn:schedule:<schedule>` | `KRNSchedule(schedule)` |

`KRNAssetMetric(asset, metric)` (namespace `am`) is deprecated: it serializes as `krn:ad:<asset>/<metric>` and
equals the `KRNAssetDataStream` of the same names. Write `KRNAssetDataStream`.

## Parsing, validation, comparison

- `KRN.from_string(s)` returns the class registered for the namespace (`krn:asset:pump-001` gives a `KRNAsset`),
  and a plain `KRN` with `ns_id` and `ns_string` for a namespace no class registers. It raises `ValueError` on a
  string without three parts (`expected format 'krn:<nid>:<nss>'`), one that does not start with `krn`, and a
  known namespace whose string does not split (`krn:ad:pump-001`, no stream).
- `<Class>.validate(v)` takes an instance of that class or a string and returns the instance; on a subclass, a
  string of another kind raises `ValueError` (`KRNAssetDataStream.validate("krn:asset:pump-001")`), and
  `KRN.validate` accepts every kind. Pydantic calls it: a model field typed `KRNAssetDataStream` accepts the string,
  rejects another kind, and dumps back to the string.
- Two KRNs are equal when the namespace and the string are, so a parsed KRN equals the one built from its parts and
  hashes alike. Compare with a KRN, never with a string: `krn == "krn:asset:pump-001"` raises `AttributeError`.
