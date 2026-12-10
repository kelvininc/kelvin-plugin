# Asset properties: platform metadata

## Intent
A fact about the asset or its asset type that the platform stores (location, rated capacity, serial number): a property, read only. A limit the operator tunes per asset is a parameter ([parameters.md](parameters.md)); a fleet-wide setting is configuration ([configuration.md](configuration.md)).

## app.yaml
none: properties come from the asset registry and are never declared, defaulted or written by the app.

## ui_schemas
none

## Code and tests
- Python: [python/asset-properties.md](python/asset-properties.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/asset-properties.md](java/asset-properties.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/asset-properties.md](csharp/asset-properties.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
Nothing to declare: the operator edits the property on the platform (on the asset or its type) and the edit reaches the running app as a new runtime manifest (`flags.enable_runtime_update.resource_properties`, default `true`). Code that reads the property at decision time uses the new value from the next message; a property that is not set has no value, so log and skip rather than invent one.

## Rules
- **Platform limit:** a property exists only if the asset or its asset type defines it on the platform; `app.yaml` cannot declare or default one and `kelvin app validate` cannot check the name offline. The code handles a property that is not set.
- `flags.enable_runtime_update.resource_properties: false` tells the platform not to push property edits to the running app.

## See also
- [parameters.md](parameters.md) per-asset tunables · [configuration.md](configuration.md) app-wide values · [app-io.md](app-io.md) the stream handler
- [testing.md](testing.md) the harness
