# app.yaml: SmartApp manifest skeleton

## Intent
The whole `app.yaml` section by section (identity, IO, parameters, UI schemas, defaults, permissions) and the project files around it; and the two sections no other page owns: `defaults.deployment` (assets per workload, rollout, target cluster) and `defaults.system` (environment variables, volumes, metrics, resources, ports). For `type: importer`, `exporter` or `docker` see their pages: they take a different key set.

## app.yaml
The sections in the order the SDK model (`SmartAppConfig`) declares them; everything after the identity block is optional and defaults to empty. Keep only the sections the app uses and follow each one's page.

```yaml app.yaml
spec_version: 5.0.0
type: app                      # app | importer (importer-io.md) | exporter (exporter-io.md) | docker (docker-apps.md)

name: threshold-alert          # ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$
title: Threshold Alert
description: Flags an asset when a measurement crosses a limit.   # max 256 characters
version: 0.1.0                 # semver

flags:
  enable_runtime_update:       # what a running app receives without a redeploy
    configuration: false       # configuration.md
    parameters: true           # parameters.md
    resource_properties: true  # asset-properties.md

data_streams:                  # app-io.md
  inputs:
    - name: temperature
      data_type: number
  outputs:
    - name: temperature_alert
      data_type: boolean

control_changes:               # control-changes.md: setpoints the app writes (outputs) or receives (inputs)
  outputs:
    - name: choke_setpoint
      data_type: number

data_quality:                  # data-quality.md
  inputs:
    - name: kelvin_stale_detection
      data_type: number
      type: asset-datastream
      data_streams: [temperature]

parameters:                    # parameters.md: per-asset values
  - name: max_temperature
    data_type: number
  - name: closed_loop          # recommendations.md: the app's own switch for auto_accepted
    data_type: boolean

ui_schemas:                    # JSON schema files, paths relative to app.yaml
  configuration: ui_schemas/configuration.json   # configuration.md
  parameters: ui_schemas/parameters.json         # parameters.md
  custom_actions:                                # custom-actions.md, keyed by action type
    email: ui_schemas/email_action.json

defaults:
  configuration:               # configuration.md: app-level values (there is no other declaration)
    alert_prefix: ALERT
  parameters:                  # parameters.md: value applied where the operator sets nothing
    max_temperature: 80.0
    closed_loop: false
  deployment:                  # below: what a deploy uses when it sets nothing; only when the request asks
    deployment_type: staged+instant-apply
  system:                      # below: volumes, metrics, resources, ports; health-ha.md: health_check
    volumes:
      - name: app-state
        target: /data/state
        type: persistent
    metrics:
      port: 9090
    resources:
      requests: {cpu: 100m, memory: 128Mi}
      limits: {cpu: 300m, memory: 256Mi}

custom_actions:                # custom-actions.md
  outputs:
    - type: email

api_permissions:               # api-permissions.md: required for app.api and window pre_fill
  - kelvin.permission.storage.read

data_tags:                     # insights.md
  outputs:
    - anomaly_window

recommendations:               # recommendations.md
  outputs:
    - type: Temperature Alert
```
Not shown: `category` (optional string after `version`), `defaults.datastream_mapping`.

`defaults.deployment` holds the rules the platform applies when a deploy does not set its own: how many assets one workload serves, how a workload is rolled out, and where it runs. Default: declare none of it; add a key only when the request asks for that rule, and leave `target` out when the cluster is chosen at deploy.

| `defaults.deployment` key | Values | What the platform does |
|---|---|---|
| `max_resources` | integer, default `1` | the most assets one workload serves: `1` gives every asset its own workload, `20` packs them twenty per workload |
| `deployment_type` | `standard` · `staged+instant-apply` · `staged-only` | `standard` creates and starts the workload; `staged+instant-apply` downloads a new image before it stops the running workload (less downtime on an upgrade); `staged-only` downloads the images, and the workload starts when a user applies it |
| `target.type` | `cluster` (default) · `resource-cluster` | `cluster` deploys to `target.cluster`; `resource-cluster` deploys each asset to the cluster named in its `cluster` property, no `target.cluster` |
| `target.cluster` | `name` (required), `node_name` (optional) | the cluster, and the one node to pin the workload to |

`defaults.system` reaches the deployment manifest verbatim (the SDK keeps it as a plain dict). Default: declare none of it; add a key only when the app needs an environment variable, durable files, host files, app metrics, sized resources or a network port.

```yaml
defaults:
  deployment:
    max_resources: 20
    deployment_type: staged+instant-apply
    target:
      type: cluster
      cluster:
        name: edge-cluster-1
        node_name: edge-node-a
  system:
    environment_vars:
      - name: TZ                      # ^[A-Za-z_][A-Za-z0-9_]*$
        value: UTC                    # a string: quote "8080", "true"
    volumes:
      - name: app-state               # ^[a-z]([-a-z0-9]*[a-z0-9])?$, unique within the app
        target: /data/state           # mount path inside the container
        type: persistent
      - name: plant-logs
        target: /var/log/external
        type: host
        host:
          source: /opt/plant/logs     # directory on the edge host
      - name: app-config-file
        target: /etc/app/config.ini
        type: text
        text:
          data: |
            [settings]
            mode=production
          base64: false               # true when data is base64-encoded
          encoding: utf-8             # utf-8 | ascii | latin_1
      - name: mongo-keyfile
        target: /etc/mongo/keyfile
        type: secret                  # always mounted read-only
        secret:
          value: <% secrets.mongo-keyfile %>   # platform secret, resolved at deploy
          mode: "0400"                # optional octal file mode, quoted; default "0644"
    metrics:
      port: 9090                      # 1-65535, the port the code serves
      path: /metrics                  # optional, absolute, default /metrics
    resources:
      requests: {cpu: 100m, memory: 128Mi}
      limits: {cpu: 300m, memory: 256Mi}
    ports:
      - name: http
        type: service                 # host | service
        service:
          port: 8080                  # required, 1-65535
          container_port: 8080
          exposed: true               # reachable from outside the cluster; default false
          exposed_port: 30080         # 30001-32767
      - name: modbus
        type: host
        host:
          port: 502                   # required, 1-65535
          protocol: tcp               # tcp | udp, default tcp
```

| Volume `type` | Use for | Sub-block |
|---|---|---|
| `persistent` | durable app state, caches, models; survives restarts, lives until the workload is deleted | none |
| `host` | a specific directory on the edge host | `host.source` (host path) |
| `text` | a small inline config file mounted at `target` | `text.data`; optional `base64`, `encoding` |
| `secret` | a credential the software reads from a file (TLS key or certificate, keyfile), mounted read-only at `target` | `secret.value`; optional `mode` |

Every volume needs `name`, `target` and `type`, and every `type` except `persistent` needs the sub-block of the same name. Contents of a `text` volume, and a `secret.value` written literally, are stored in the manifest in plain text: for anything sensitive use a `secret` volume whose `value` is a `<% secrets.name %>` reference, which the manifest keeps as the placeholder and the platform resolves at deploy. `secret.mode` is a quoted 4-digit octal string (`"0400"`, `"0600"`; default `"0644"`), for software that refuses a credential file with loose permissions.

## ui_schemas
One file per `ui_schemas` entry, named by the section's page; every property matches a declared name. The `defaults.system` block above needs none.

## Code and tests
- Python: [python/app-yaml.md](python/app-yaml.md) (Code, Test, Rules)
- Java: [java/app-yaml.md](java/app-yaml.md) (Code, Test, Rules)
- C#: [csharp/app-yaml.md](csharp/app-yaml.md) (Code, Test, Rules)

## Configuration and parameters
`flags.enable_runtime_update` says what a running app receives without a redeploy: `parameters` and `resource_properties` default to `true`, `configuration` to `false`. Each section's page says how the code reads it ([parameters.md](parameters.md), [configuration.md](configuration.md), [asset-properties.md](asset-properties.md)). `defaults.system` is never updated at runtime: a change is a new version. `defaults.deployment` is read when a workload is deployed, and a value the deploy sets wins over it.

## Rules
- **Platform limit:** `name`, `title`, `description`, `type`, `version` are required; `name` matches the regex above, `description` is at most 256 characters, `version` is semver, `type` is `app | importer | exporter | docker`, and unknown top-level keys are rejected (`additionalProperties: false`). `kelvin app validate --offline` runs the SDK model, the cross-file checks and the JSON schema check against the copy bundled with the CLI; after every edit, `kelvin app validate --app-dir . --offline --json` must report `"errors": []`.
- **Platform limit (`defaults.system`, rejected by validate):** `environment_vars` that is not a list, or a `value` that is not a string (write `"8080"`, not `8080`); a volume without `name`, `target` or `type`; a volume `name` outside `^[a-z]([-a-z0-9]*[a-z0-9])?$` (`App_State`) or repeated (the SDK model: `duplicate volume name(s)`); volume `type` other than `persistent | host | text | secret`; `type: host`, `text` or `secret` without the sub-block of the same name; a `host` block without `source`, a `text` block without `data` or a `secret` block without `value` (or a non-string `value`); `secret.mode` not a quoted string matching `^0[0-7]{3}$` (unquoted `0400` is read as the integer 256, and `420`, `"420"`, `"0800"` fail too); `text.encoding` outside `utf-8 | ascii | latin_1`; `metrics` without `port`, `port` outside 1-65535 or not an integer, a `path` without a leading `/`; a `resources` value that is not a string (write `"1"`, not `1`); port `type` other than `host | service`, a port sub-block without `port`, `exposed_port` outside 30001-32767.
- **Platform limit (`defaults.deployment`, rejected by validate, every app type):** `max_resources` not an integer (`"20"`), `deployment_type` outside `standard | staged+instant-apply | staged-only`, `target.type` outside `cluster | resource-cluster`, a `target.cluster` without `name`. **Not checked, follow anyway:** `max_resources` of 1 or more; no unknown keys in the block; no `target.cluster` beside `type: resource-cluster`; the cluster and node exist.
- **Not checked by validate, follow anyway:** every `environment_vars` entry has a `name` and a `value`, and the `name` matches `^[A-Za-z_][A-Za-z0-9_]*$` (`MY-VAR` passes); a volume `target` is an absolute path; only the sub-block `type` names (a `secret:` block on a `persistent` volume, or `text:` beside `secret:`, passes); a `secret.value` is a `<% secrets.name %>` reference (a literal passes); no unknown keys in a sub-block (a `secret` volume is always read-only, there is no flag for it); CPU as `100m` or `0.5`, memory as `128Mi` or `1Gi`; `metrics.port` equals the port the code serves.
- Stream, parameter and other IO names follow `^[a-z0-9]([-_.a-z0-9]*[a-z0-9])?$`: lowercase, digits, `-`, `_`, `.` inside (`sensor.temperature` passes validate and the test harness); validate does not check the pattern. The app `name` is stricter: no `_` or `.`.
- Stream `data_type` is `number | string | boolean | object`; parameter `data_type` is `number | string | boolean`. A name cannot be in both `data_streams.inputs` and `data_streams.outputs`; a stream the app reads and writes is an input plus a `control_changes.outputs` entry with the same `data_type` and `unit`.
- In-memory state is lost on every restart and redeploy: state that must survive goes in the key-value store ([store.md](store.md)), in a file under a `persistent` volume's `target` (or in external storage), or is rebuilt from history with a window's pre-fill ([windows.md](windows.md)).
- App metrics are served on `metrics.port` in the Prometheus format; the platform scrapes them and shows the series in Grafana next to the workload's CPU and memory, with no sidecar. System metrics already say the workload is alive: declare app metrics for business signals (a sink rejecting writes, consumer lag, a model scoring out of range).

## See also
- [app-io.md](app-io.md) · [parameters.md](parameters.md) · [configuration.md](configuration.md) · [asset-properties.md](asset-properties.md) · [control-changes.md](control-changes.md) · [custom-actions.md](custom-actions.md) · [insights.md](insights.md) · [data-quality.md](data-quality.md) · [recommendations.md](recommendations.md) · [api-permissions.md](api-permissions.md) · [health-ha.md](health-ha.md) · [importer-io.md](importer-io.md) · [exporter-io.md](exporter-io.md) · [docker-apps.md](docker-apps.md)
- [store.md](store.md) state kept across restarts and redeploys · [windows.md](windows.md) pre-fill, the other way to rebuild state after a restart
