#!/bin/sh
# Entrypoint of the storage container (src/docker-compose.yaml). RustFS has no /metrics to
# scrape: it sends its metrics to an address. While COMPOSE_PROFILES holds the monitoring
# profile, this points it at the receiver of the prometheus container; without it, RustFS
# sends nothing and nothing fails in its log. Then it hands over to the image's own entrypoint.
set -eu

# The profiles as compose reads them: names split by commas, spaces around a name allowed.
case ",$(printf '%s' "${COMPOSE_PROFILES:-}" | tr -d ' ')," in
  *,monitoring,*) export RUSTFS_OBS_METRIC_ENDPOINT=http://prometheus:9090/api/v1/otlp/v1/metrics ;;
esac

exec /entrypoint.sh "$@"
