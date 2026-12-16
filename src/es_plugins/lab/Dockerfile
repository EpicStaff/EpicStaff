# The node lab's helper image: the packer, the stand-in node API (control) and the client
# (tools). Python 3.13 like the probe plugins, with the SDK built from src/plugin_sdk and the
# `epicstaff-store` command (src/store_cli) that packs the probes.
# Build context: src/. Lab only; the node itself runs the product image.
FROM python:3.13.16-slim-bookworm@sha256:a1165e272e578941b84abc79e4ab38a0305cd12803a5c4247979ac7655f4d641
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl jq \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.13.8 aiohttp==3.14.5
COPY ./plugin_sdk/pyproject.toml ./plugin_sdk/uv.lock /opt/plugin_sdk/
COPY ./plugin_sdk/epicstaff_plugin /opt/plugin_sdk/epicstaff_plugin
COPY ./store_cli/pyproject.toml ./store_cli/uv.lock /opt/store_cli/
COPY ./store_cli/epicstaff_store /opt/store_cli/epicstaff_store
# One command, so pip takes the store tool's epicstaff-plugin requirement from this checkout.
RUN pip install --no-cache-dir /opt/plugin_sdk /opt/store_cli
COPY ./es_plugins/lab /lab
WORKDIR /lab
