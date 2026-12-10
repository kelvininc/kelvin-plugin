# Docker apps (Python)

The declaration, the Dockerfile and the platform rules are on [../docker-apps.md](../docker-apps.md); this file is the Python side of that page: reading the configuration in a container that has the Python SDK in its image.

## Configuration and parameters
In the container, with `kelvin-python-sdk` in the image, subclass `KelvinAppConfig` (pydantic-settings; environment variables override the YAML, `__` nests: `MQTT__HOST`), or call `load_kelvin_yaml_config()` for a plain dict. Both read the first file found among `/opt/kelvin/share/config.yaml` (its root is the configuration), `/opt/kelvin/share/app.yaml`, `./config.yaml`, `./app.yaml` (`app.docker.configuration`, else `defaults.configuration`); locally, the app's own `app.yaml` works. The `KELVIN_GW_MODE` variable is on the main page.

```python
from kelvin.config.appconfig import KelvinAppConfig


class AppConfig(KelvinAppConfig):
    host: str
    port: int = 1883


config = AppConfig()  # PORT=9999 in the environment overrides defaults.configuration.port
```
