# Data quality

## Intent
Score how trustworthy the data is: a data quality metric per asset (`type: asset`) or per data stream of an asset (`type: asset-datastream`). The app publishes its own metrics as outputs and can consume the platform's built-in metrics (`kelvin_*`) as inputs. Same block on importers and exporters; not on docker apps.

## app.yaml
```yaml
data_streams:
  inputs:
    - name: temperature
      data_type: number

parameters:
  - name: max_temperature
    data_type: number

data_quality:
  inputs:                                 # platform metrics the app consumes
    - name: kelvin_stale_detection        # built-in name, used verbatim
      data_type: number
      type: asset-datastream
      data_streams: [temperature]         # omit to consume it for every declared datastream
  outputs:                                # metrics the app publishes; never a kelvin_ name
    - name: temperature_confidence        # given names verbatim; invented names snake_case
      data_type: number
      type: asset-datastream              # KRNAssetDataStreamDataQuality(asset, stream, name)
      data_streams: [temperature]
    - name: asset_confidence
      data_type: number
      type: asset                         # KRNAssetDataQuality(asset, name); data_streams not allowed

ui_schemas:
  parameters: ui_schemas/parameters.json

defaults:
  parameters:
    max_temperature: 80.0
```

## ui_schemas
```json ui_schemas/parameters.json
{
  "type": "object",
  "properties": {
    "max_temperature": {"type": "number", "title": "Max Temperature", "description": "A sample between 0 and this value scores confidence 1, any other 0", "default": 80.0}
  },
  "required": ["max_temperature"]
}
```
No entry for the metrics themselves.

## Code and tests
- Python: [python/data-quality.md](python/data-quality.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`max_temperature` is a per-asset parameter (`defaults.parameters` where the operator sets nothing): a runtime edit (`flags.enable_runtime_update.parameters`, default `true`) scores the next sample with the new value. Metric names and types are fixed in `app.yaml`; importers and exporters keep their thresholds in `defaults.configuration` instead of `parameters` ([configuration.md](configuration.md)).

## Rules
- **Platform limit:** an output `name` starting with `kelvin_` is rejected (the prefix is reserved for the platform's algorithms), and so is `type: asset` with `data_streams`. `kelvin app validate` reports both, offline too (manifest conversion: "uses the reserved 'kelvin_' prefix", "declares data streams but has type 'asset'"; the bundled JSON schema flags the same fields); `kelvin app manifest` and upload fail with the same `ConfigError`. `type` omitted is inferred: `asset-datastream` when `data_streams` is set, else `asset`.
- A metric is published as a number on its quality KRN: `krn:dqasset:<name>:<asset>` (`type: asset`) or `krn:dqad:<name>:<asset>/<stream>` (`type: asset-datastream`).
- Importers and exporters declare the same `data_quality` block. An importer declares no streams, and validate does not check `data_quality` stream names against any declaration: use the platform data stream names the operator maps. An importer publishes its metrics from its own loop ([importer-io.md](importer-io.md)).
- Built-in input names: `kelvin_stale_detection`, `kelvin_outlier_detection`, `kelvin_out_of_range_detection`, `kelvin_timestamp_anomaly`, `kelvin_data_availability`, `kelvin_data_availability_rate`, `kelvin_data_availability_count`, `kelvin_score`; the schema itself only reserves the prefix. No platform metric needed: drop `data_quality.inputs` and the code that consumes them.

## See also
- [importer-io.md](importer-io.md) (importers) · [exporter-io.md](exporter-io.md) · [app-io.md](app-io.md) (the declared streams the metrics refer to) · [SKILL.md](SKILL.md#krn)
- [testing.md](testing.md) the harness
