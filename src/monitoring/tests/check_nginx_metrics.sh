#!/usr/bin/env bash
# Starts the nginx image pinned in src/docker-compose.yaml with src/monitoring/nginx the way
# the epicstaff-nginx and frontend containers mount it, and checks, live:
#
#   - /metrics on port 9113 has the container's CPU time, memory and memory limit, the start
#     time of nginx and its four connection counts, each with a number;
#   - a container with no memory limit reports no limit, instead of a wrong one;
#   - the gateway listens on its address on the monitoring network alone: from another network
#     it is on, port 9113 refuses the connection, and port 80 does not serve the metrics;
#   - any other path on port 9113 is a 404.
#
# Needs Docker. The containers publish no ports and their networks have no way out; everything
# is named nginx-metrics-check-<pid> and removed on exit.
#
# Usage: bash src/monitoring/tests/check_nginx_metrics.sh
set -euo pipefail

# Git Bash on Windows would otherwise rewrite the container paths passed to docker.
export MSYS_NO_PATHCONV=1

monitoring_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
compose_file="$monitoring_dir/../docker-compose.yaml"
name="nginx-metrics-check-$$"
gateway="$name-gateway"
frontend="$name-frontend"
monitoring_network="$name-monitoring"
other_network="$name-other"

# The stack names its registry by THIRD_PARTY_IMAGE_REGISTRY; this check pulls the same image
# from Docker Hub.
image=$(awk '/^  epicstaff-nginx:$/ { in_service = 1; next }
             in_service && /^    image:/ { sub(/^\$\{THIRD_PARTY_IMAGE_REGISTRY:\?\}\/library\//, "", $2); print $2; exit }' \
  "$compose_file")
if [ -z "$image" ]; then
  echo "ERROR: no image found for the epicstaff-nginx service in $compose_file" >&2
  exit 2
fi

failures=0
pass() { echo "ok - $1"; }
fail() {
  echo "not ok - $1"
  failures=$((failures + 1))
}

cleanup() {
  docker rm -f "$gateway" "$frontend" > /dev/null 2>&1 || true
  docker network rm "$monitoring_network" "$other_network" > /dev/null 2>&1 || true
}
trap cleanup EXIT

# The command src/docker-compose.yaml gives both containers: the njs module is not loaded by
# the image's own configuration.
nginx_command=(nginx -g 'load_module modules/ngx_http_js_module.so; daemon off;')

# fetch NETWORK URL: the body, then "status <code>" on a line of its own; a connection that
# fails gives "status 000".
fetch() {
  docker run --rm --network "$1" "$image" curl -s --max-time 5 -w '\nstatus %{http_code}\n' "$2" || true
}

# expect_number LABEL METRICS NAME: NAME is a sample of METRICS with a number as its value.
expect_number() {
  if grep -Eq "^$3 [0-9]+(\.[0-9]+)?(e[+-]?[0-9]+)?$" <<< "$2"; then
    pass "$1"
  else
    fail "$1 (no numeric sample of $3)"
  fi
}

docker network create --internal "$monitoring_network" > /dev/null
docker network create --internal "$other_network" > /dev/null

# The gateway: on two networks, named nginx-metrics on the monitoring one only, with a memory limit.
docker create --name "$gateway" --memory 64m \
  --network "$monitoring_network" --network-alias nginx-metrics \
  -v "$monitoring_dir/nginx/metrics.js:/etc/nginx/njs/metrics.js:ro" \
  -v "$monitoring_dir/nginx/gateway-metrics.conf:/etc/nginx/conf.d/metrics.conf:ro" \
  "$image" "${nginx_command[@]}" > /dev/null
docker network connect "$other_network" "$gateway"
docker start "$gateway" > /dev/null

# The frontend: one network, no memory limit.
docker run -d --name "$frontend" --network "$monitoring_network" \
  -v "$monitoring_dir/nginx/metrics.js:/etc/nginx/njs/metrics.js:ro" \
  -v "$monitoring_dir/nginx/frontend-metrics.conf:/etc/nginx/conf.d/metrics.conf:ro" \
  "$image" "${nginx_command[@]}" > /dev/null

for attempt in $(seq 1 20); do
  if docker exec "$gateway" test -f /run/nginx.pid 2> /dev/null \
    && docker exec "$frontend" test -f /run/nginx.pid 2> /dev/null; then
    break
  fi
  sleep 0.5
done

echo "# gateway, from the monitoring network"
gateway_metrics=$(fetch "$monitoring_network" http://nginx-metrics:9113/metrics)
if grep -qx 'status 200' <<< "$gateway_metrics"; then
  pass "the gateway answers /metrics on port 9113"
else
  fail "the gateway answers /metrics on port 9113 ($(docker logs --tail 5 "$gateway" 2>&1))"
fi
for metric in epicstaff_container_cpu_seconds_total epicstaff_container_memory_bytes \
  process_start_time_seconds nginx_connections_active nginx_connections_reading \
  nginx_connections_writing nginx_connections_waiting; do
  expect_number "the gateway reports $metric" "$gateway_metrics" "$metric"
done
if grep -qx 'epicstaff_container_memory_limit_bytes 67108864' <<< "$gateway_metrics"; then
  pass "the gateway reports its memory limit of 64 MiB"
else
  fail "the gateway reports its memory limit of 64 MiB"
fi
# Started seconds ago: a start time years off means the wrong field or unit was read.
start_time=$(awk '$1 == "process_start_time_seconds" { printf "%d", $2 }' <<< "$gateway_metrics")
now=$(date +%s)
if [ -n "$start_time" ] && [ $((now - start_time)) -ge 0 ] && [ $((now - start_time)) -lt 300 ]; then
  pass "the start time of nginx is within the last five minutes"
else
  fail "the start time of nginx is within the last five minutes (got '$start_time', now $now)"
fi
if grep -qx 'status 404' <<< "$(fetch "$monitoring_network" http://nginx-metrics:9113/other)"; then
  pass "another path on port 9113 is a 404"
else
  fail "another path on port 9113 is a 404"
fi

echo "# gateway, from its other network"
other_address=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$other_network\").IPAddress}}" "$gateway")
if grep -qx 'status 000' <<< "$(fetch "$other_network" "http://$other_address:9113/metrics")"; then
  pass "port 9113 refuses a connection from another network"
else
  fail "port 9113 refuses a connection from another network"
fi
if grep -q 'epicstaff_container' <<< "$(fetch "$other_network" "http://$other_address:80/metrics")"; then
  fail "port 80 does not serve the metrics"
else
  pass "port 80 does not serve the metrics"
fi

echo "# frontend"
frontend_metrics=$(fetch "$monitoring_network" "http://$frontend:9113/metrics")
expect_number "the frontend reports epicstaff_container_memory_bytes" "$frontend_metrics" \
  epicstaff_container_memory_bytes
if grep -q '^epicstaff_container_memory_limit_bytes' <<< "$frontend_metrics"; then
  fail "a container with no memory limit reports no limit"
else
  pass "a container with no memory limit reports no limit"
fi

if [ "$failures" -gt 0 ]; then
  echo "FAILED: $failures check(s)"
  exit 1
fi
echo "PASSED"
