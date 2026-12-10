# syntax=docker/dockerfile:1
FROM python:3.14-slim

# uv installs the dependencies of pyproject.toml, at the versions uv.lock pins when the app has one.
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /uvx /bin/
ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/opt/kelvin/venv \
    PATH="/opt/kelvin/venv/bin:$PATH"

WORKDIR /opt/kelvin/app

# Dependencies first: this layer is reused until pyproject.toml or uv.lock change,
# and the cache mount keeps downloaded wheels across builds.
# With uv.lock (run `uv lock` and commit it): exactly its pins, and --locked stops the build when
# pyproject.toml changed since. Without uv.lock: resolved from pyproject.toml now, which is fine to
# try an app but not reproducible.
COPY pyproject.toml uv.lock* ./
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ -f uv.lock ]; then \
        uv sync --locked --no-dev --no-install-project; \
    else \
        echo "WARNING: no uv.lock: dependencies resolved at build time, not reproducible." \
            "Run uv lock and commit uv.lock." >&2; \
        uv sync --no-dev --no-install-project; \
    fi

# Copy the remaining project files
COPY . /opt/kelvin/app

ENTRYPOINT ["python", "main.py"]
