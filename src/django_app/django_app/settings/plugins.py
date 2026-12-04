from pathlib import Path

from django_app.settings import env

PLUGINS_ENABLED = env.bool("PLUGINS_ENABLED")
# Each plugin is served at this template's host for its identifier, such as {id}-app.example.com
# (plugins.configuration.host_template). The plugins.E002 start-up check reports a bad one, so a
# disabled platform never fails on it.
PLUGINS_HOST_TEMPLATE = env.str("PLUGINS_HOST_TEMPLATE")
# `<name>:<minisign public key>` entries; `none` lists no key. Malformed entries are reported
# by the plugins.E004 system check rather than here, so a disabled platform never fails on them.
PLUGINS_TRUSTED_SIGNING_KEYS = env.list("PLUGINS_TRUSTED_SIGNING_KEYS") or []
PLUGINS_MAX_PACKAGE_MB = env.int("PLUGINS_MAX_PACKAGE_MB")
# Days a suspended plugin keeps its data in an organization. Read as text: the plugins.E011
# start-up check reports a value outside 1-3650, so a disabled platform never fails on one
# (plugins.configuration.grace_period reads it as a number).
PLUGINS_GRACE_PERIOD_DAYS = env.str("PLUGINS_GRACE_PERIOD_DAYS")
# Minutes from the end of a market source's sync to its next one. Read as text: the plugins.E015
# start-up check reports a value outside 5-1440, so a disabled platform never fails on one
# (plugins.configuration.market_sync_interval reads it as a number).
PLUGINS_MARKET_SYNC_INTERVAL_MINUTES = env.str("PLUGINS_MARKET_SYNC_INTERVAL_MINUTES")
# Lets a SuperAdmin mark a market source as on the internal network. Only from the environment.
PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = env.bool("PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED")
# Comma-separated CIDRs every address of an internal-network market must fall inside; required
# with the switch on. Read as text: the plugins.E016 start-up check reports a bad or missing list,
# and fetches leave a bad entry out (plugins.configuration.market_internal_networks).
PLUGINS_MARKET_INTERNAL_NETWORKS = env.str("PLUGINS_MARKET_INTERNAL_NETWORKS")
PLUGINS_STORAGE_BUCKET = env.str("PLUGINS_STORAGE_BUCKET")
# The plugin_spa volume: written here, served read-only by nginx from the same path.
PLUGINS_SPA_ROOT = Path("/srv/plugin-spa")
# Shared secret nginx sends with every gateway check; `none` (the default) is never accepted.
PLUGINS_GATEWAY_SECRET = env.str("PLUGINS_GATEWAY_SECRET")
# The single plugin node: `seed_plugin_node` registers it under this name with this key
# (only its sha256 is stored) and this `<start>-<end>` range of Unix user ids.
PLUGINS_NODE_NAME = env.str("PLUGINS_NODE_NAME")
PLUGINS_NODE_KEY = env.str("PLUGINS_NODE_KEY")
PLUGINS_NODE_UID_RANGE = env.str("PLUGINS_NODE_UID_RANGE")
# EpicStaff's API as plugin processes reach it; written into every runtime file.
PLUGINS_INTERNAL_API_URL = env.str("PLUGINS_INTERNAL_API_URL")
# Platform maximums for what a plugin backend may ask for. Read as text: the plugins.E009
# start-up check reports a value that is not a positive integer, so a disabled platform
# never fails on one (plugins.configuration.limits reads them as numbers).
PLUGINS_MAX_PROCESS_MEMORY_MB = env.str("PLUGINS_MAX_PROCESS_MEMORY_MB")
PLUGINS_MAX_DB_CONNECTIONS = env.str("PLUGINS_MAX_DB_CONNECTIONS")
PLUGINS_MAX_STATEMENT_TIMEOUT_SECONDS = env.str("PLUGINS_MAX_STATEMENT_TIMEOUT_SECONDS")
PLUGINS_MAX_REQUESTS_PER_MINUTE = env.str("PLUGINS_MAX_REQUESTS_PER_MINUTE")
PLUGINS_MAX_PUBLIC_REQUESTS_PER_MINUTE = env.str("PLUGINS_MAX_PUBLIC_REQUESTS_PER_MINUTE")
PLUGINS_MAX_REQUEST_BODY_MB = env.str("PLUGINS_MAX_REQUEST_BODY_MB")
# Plugin development mode: a SuperAdmin may serve an installed plugin's backend and page from
# this machine's ports. Only for a deployment on the developer's own machine: the
# plugins.E012 start-up check refuses it anywhere else. Read when used, never cached.
PLUGINS_DEV_MODE = env.bool("PLUGINS_DEV_MODE")
# Set to true only by docker-compose.plugins-dev.yaml, which publishes EpicStaff's ports on
# 127.0.0.1 alone. It is outside env.yaml on purpose: it says which compose files started the
# stack, so only those files may set it. An entry in env.yaml would put it in every .env, where
# a value true would claim the loopback binding without the file that makes it; absent means
# false. Under compose (RUN_IN_DOCKER), the plugins.E012 start-up check refuses development mode
# without it. A Django process on the host, such as manage.py run against src/.env, is not
# checked for it: the PLUGINS_DEV_MODE it reads there belongs to the compose stack.
PLUGINS_DEV_LOOPBACK_ONLY = env.bool("PLUGINS_DEV_LOOPBACK_ONLY", False)
# Port on 127.0.0.1 where a development backend reaches EpicStaff's API. Read as text: the
# plugins.E013 start-up check reports a bad value while development mode is on, so nothing
# else ever fails on one.
PLUGINS_DEV_API_PORT = env.str("PLUGINS_DEV_API_PORT")
