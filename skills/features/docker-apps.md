# Docker apps

## Intent
Run a container that needs no platform data: Node-RED, Grafana, a database, a vendor's gateway. A docker app uses no SDK runtime: no app object, no assets, no data streams, no control changes, recommendations or insights, and no test harness. An app that reads or writes Kelvin data is `type: app`, `importer` or `exporter` even when it wraps a third-party library.

## app.yaml
```yaml
spec_version: 5.0.0
type: docker
name: node-red
title: Node-RED
description: Flow editor on the edge.
version: 0.1.0
flags:
  enable_runtime_update:
    configuration: true             # the only runtime-update flag a docker app has
ui_schemas:
  configuration: ui_schemas/configuration.json   # optional form for defaults.configuration
defaults:
  configuration: {}                 # read in the container (Configuration and parameters)
  system:
    ports:
      - name: http
        type: host                  # host | service
        host:
          port: 1880
    volumes:
      - name: data
        target: /data
        type: persistent            # survives restarts; deleted with the workload
    environment_vars:
      - name: TZ
        value: UTC
```

`defaults.system` is the same block every app type has (ports, volumes, environment, resources, health checks, metrics); [app-yaml.md](app-yaml.md) documents each key.

## ui_schemas
Only `ui_schemas.configuration`, the form for `defaults.configuration`, written as on any other type ([configuration.md](configuration.md)); omit both when the container takes no settings.

## Code and tests
There is no app code: the image is the app. The `Dockerfile` must build a real image:

```dockerfile
FROM nodered/node-red:4.0
```

`kelvin app create -t docker` writes a placeholder `Dockerfile` (a comment, no `FROM`) that `kelvin app validate` reports as an error until it is replaced. `kelvin app build` and `kelvin app upload` build and push it like any other app: the CLI only runs Docker, so the Dockerfile installs whatever the image needs.

No SDK test harness and no `kelvin app test simulator` (both refuse docker apps). Check the image itself: `docker build .` and `docker run` with the ports and volumes from `defaults.system`, then `kelvin app validate --app-dir .` for the `app.yaml` and the Dockerfile.

- Python: [python/docker-apps.md](python/docker-apps.md) (Configuration and parameters)

## Configuration and parameters
`defaults.configuration` is the only operator setting (no `parameters`): set at deploy, updated at runtime when `flags.enable_runtime_update.configuration` is `true`. In the container it is the YAML file `/opt/kelvin/share/config.yaml`, whose root is the configuration (the language file shows the SDK's loader, which also reads the app's own `app.yaml` locally). When the container reads it, declare `KELVIN_GW_MODE: SOCKETS` under `defaults.system.environment_vars` (`- name: KELVIN_GW_MODE`, `value: SOCKETS`).

## Rules
- **Platform limit:** a docker app accepts only the header, `flags.enable_runtime_update.configuration`, `ui_schemas.configuration`, `defaults.configuration`, `defaults.deployment`, `defaults.system` and `api_permissions`; any other section is rejected (check `sdk_models`).
- **Platform limit:** the `Dockerfile` exists and has a `FROM` line (check `docker`). No app code, dependency file or tests are required.
- A docker app receives no streams or assets: an app that uses the SDK runtime belongs to another type (validate does not read the code, so it does not warn).

## See also
- [app-yaml.md](app-yaml.md) `defaults.system` key by key · [configuration.md](configuration.md) the configuration form
- [exporter-io.md](exporter-io.md) / [importer-io.md](importer-io.md) when the container must exchange data with Kelvin
