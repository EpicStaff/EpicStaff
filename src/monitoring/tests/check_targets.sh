#!/usr/bin/env bash
# Runs src/monitoring/prometheus/render-targets.sh the way the prometheus container does at
# start-up and checks the target list it writes:
#
#   - one target for each django_app web server, at DJANGO_HOST on its own port from
#     DJANGO_PORT + 1 up, with the compose service name and a 1-based worker number as labels.
#     The host is not the service name: Django answers 400 to a Host header with an
#     underscore in it, so django_app is reached by an alias;
#   - one target for each service that always runs, on its monitoring port;
#   - one target for each third-party container that always runs: the exporter of crewdb and
#     of redis, and the two nginx containers, which report by themselves (the gateway at its
#     name on the monitoring network);
#   - chat and realtime only when their feature is on, one target for each worker process,
#     and the auditor only when either audit trail is on: a service that is switched off
#     must not show as a container that does not answer. The exporter of chatdb comes with
#     chat, the exporter of opensearch with the auditor;
#   - a worker count or a port that is not a whole number of 1 or more, or a feature flag
#     that is not a boolean, stops the script with status 64 before it writes anything, so
#     Prometheus never starts with a wrong list.
#
# Usage: bash src/monitoring/tests/check_targets.sh
set -euo pipefail

script="$(cd "$(dirname "${BASH_SOURCE[0]}")/../prometheus" && pwd)/render-targets.sh"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
failed=0

ok() { echo "ok - $1"; }
fail() {
  echo "FAIL - $1" >&2
  failed=1
}

# render <name> <VAR=value>...: runs the script with only the given variables set.
render() {
  local name=$1
  shift
  env -i PATH="$PATH" PROMETHEUS_TARGETS_FILE="$work/$name.json" \
    PROMETHEUS_SQL_EXPORTER_TARGETS_FILE="$work/$name-sql.json" "$@" sh "$script"
}

# addresses <file>: the addresses of a list without labels, one a line.
addresses() {
  python3 -c '
import json, sys
for entry in json.load(open(sys.argv[1])):
    print(*entry["targets"])
' "$1"
}

# targets <file>: one "host:port service worker" line for each target, in file order.
targets() {
  python3 -c '
import json, sys
for entry in json.load(open(sys.argv[1])):
    labels = entry["labels"]
    print(*entry["targets"], labels["service"], labels["worker"])
' "$1"
}

# Every variable the script reads, as compose passes them, with chat, voice and audit off.
base=(
  DJANGO_HOST=django DJANGO_PORT=8000 DJANGO_SGI_WORKERS=1
  DJANGO_JOBS_MONITORING_PORT=9101 CREW_MONITORING_PORT=9102 AGENT_MONITORING_PORT=9103
  MANAGER_MONITORING_PORT=9104 KNOWLEDGE_MONITORING_PORT=9105 SANDBOX_MONITORING_PORT=9106
  WEBHOOK_MONITORING_PORT=9107 AUDITOR_MONITORING_PORT=9108
  CHAT_ENABLED=false CHAT_WORKERS=1 CHAT_MONITORING_PORT=9110
  REALTIME_ENABLED=false REALTIME_SGI_WORKERS=1 REALTIME_MONITORING_PORT=9130
  SESSION_AUDIT_TRAIL_ENABLED=false USER_AUDIT_TRAIL_ENABLED=false
)

# expect <name> <description> <expected lines> <VAR=value>...: the variables come after the base
# ones, so they override them.
expect() {
  local name=$1 description=$2 expected=$3
  shift 3
  render "$name" "${base[@]}" "$@"
  if [ "$(targets "$work/$name.json")" = "$expected" ]; then
    ok "$description"
  else
    fail "$description: got"$'\n'"$(targets "$work/$name.json")"
  fi
}

always=$'django_jobs:9101 django_jobs 1\ncrew:9102 crew 1\nagent:9103 agent 1\nmanager:9104 manager 1
knowledge_new:9105 knowledge_new 1\nsandbox_new:9106 sandbox_new 1\nwebhook:9107 webhook 1
crewdb_exporter:9399 crewdb 1\nredis_exporter:9121 redis 1
nginx-metrics:9113 epicstaff-nginx 1\nfrontend:9113 frontend 1'

expect minimal "with chat, voice and audit off: django_app, the seven services and the four third-party containers that always run" \
  $'django:8001 django_app 1\n'"$always"

expect three "three django_app web servers give three targets on ports 8001 to 8003" \
  $'django:8001 django_app 1\ndjango:8002 django_app 2\ndjango:8003 django_app 3\n'"$always" \
  DJANGO_SGI_WORKERS=3

expect host "the host of django_app follows DJANGO_HOST and its ports follow DJANGO_PORT" \
  $'djangoapp:9001 django_app 1\n'"$always" \
  DJANGO_HOST=djangoapp DJANGO_PORT=9000

expect chat "chat on with two workers: one target for each, from CHAT_MONITORING_PORT up" \
  $'django:8001 django_app 1\n'"$always"$'\nchat:9110 chat 1\nchat:9111 chat 2\nchatdb_exporter:9399 chatdb 1' \
  CHAT_ENABLED=true CHAT_WORKERS=2

expect realtime "voice on with two workers: one target for each, from REALTIME_MONITORING_PORT up" \
  $'django:8001 django_app 1\n'"$always"$'\nrealtime:9130 realtime 1\nrealtime:9131 realtime 2' \
  REALTIME_ENABLED=true REALTIME_SGI_WORKERS=2

for flag in SESSION_AUDIT_TRAIL_ENABLED USER_AUDIT_TRAIL_ENABLED; do
  expect "auditor-$flag" "$flag on alone: the auditor and the exporter of opensearch are targets" \
    $'django:8001 django_app 1\n'"$always"$'\nauditor:9108 auditor 1\nopensearch_exporter:9114 opensearch 1' \
    "$flag=true"
done

if [ "$(addresses "$work/minimal-sql.json")" = "crewdb_exporter:9399" ]; then
  ok "with chat off the SQL exporter list holds crewdb_exporter alone"
else
  fail "SQL exporter list with chat off: got $(addresses "$work/minimal-sql.json")"
fi

if [ "$(addresses "$work/chat-sql.json")" = $'crewdb_exporter:9399\nchatdb_exporter:9399' ]; then
  ok "with chat on the SQL exporter list holds chatdb_exporter too"
else
  fail "SQL exporter list with chat on: got $(addresses "$work/chat-sql.json")"
fi

refuses() {
  local name=$1 status=0
  shift
  render "$name" "${base[@]}" "$@" 2>/dev/null || status=$?
  if [ "$status" = 64 ] && [ ! -e "$work/$name.json" ]; then
    ok "refused with status 64 and nothing written: $*"
  else
    fail "expected status 64 and no file for: $* (status $status)"
  fi
}

refuses zero DJANGO_SGI_WORKERS=0
refuses word DJANGO_SGI_WORKERS=two
refuses empty DJANGO_SGI_WORKERS=
refuses bad-port DJANGO_PORT=http
refuses no-host DJANGO_HOST=
refuses service-port CREW_MONITORING_PORT=
refuses chat-workers CHAT_ENABLED=true CHAT_WORKERS=0
refuses voice-workers REALTIME_ENABLED=true REALTIME_SGI_WORKERS=many
refuses flag CHAT_ENABLED=maybe

# A variable that is not set at all, not just empty.
status=0
env -i PATH="$PATH" PROMETHEUS_TARGETS_FILE="$work/unset.json" \
  PROMETHEUS_SQL_EXPORTER_TARGETS_FILE="$work/unset-sql.json" DJANGO_HOST=django DJANGO_PORT=8000 \
  sh "$script" 2>/dev/null || status=$?
if [ "$status" = 64 ] && [ ! -e "$work/unset.json" ]; then
  ok "refused with status 64 and nothing written: DJANGO_SGI_WORKERS not set"
else
  fail "expected status 64 and no file without DJANGO_SGI_WORKERS (status $status)"
fi

if [ "$(env -i PATH="$PATH" PROMETHEUS_TARGETS_FILE="$work/exec.json" \
  PROMETHEUS_SQL_EXPORTER_TARGETS_FILE="$work/exec-sql.json" "${base[@]}" \
  sh "$script" echo started)" = "started" ]; then
  ok "the script runs the command it is given after writing the list"
else
  fail "the script did not run the command it was given"
fi

if [ "$failed" = 0 ]; then
  echo "All target checks passed."
else
  exit 1
fi
