#!/bin/sh
# Writes the list of Prometheus scrape targets, then runs the command given as its arguments
# (Prometheus itself). The prometheus container starts through this script.
#
# One target for each process that serves /metrics, with the labels `service` (the compose
# service) and `worker` (1-based):
#
#   - django_app runs DJANGO_SGI_WORKERS web servers, each on a port of its own from
#     DJANGO_PORT + 1 up (src/django_app/entrypoint.sh), so each is a target: a scrape of the
#     shared DJANGO_PORT would reach a different server every time. It is scraped at DJANGO_HOST,
#     not at its service name: Django answers 400 to a Host header with an underscore in it,
#     which is why compose gives django_app aliases;
#   - a service with one process is one target, on its monitoring port;
#   - chat and realtime run several worker processes, and each takes one port from the service's
#     monitoring port up, so each is a target;
#   - chat, realtime and the auditor are listed only while their feature is on: a service that is
#     switched off must not show as a container that does not answer;
#   - a third-party container is one target: its exporter, or the container itself when it
#     reports by itself. The exporters of chatdb and opensearch follow chat and the auditor.
#
# A second list holds the SQL exporters once more, for their own page /sql_exporter_metrics:
# their main page shows the database alone, and that page the exporter's own process (the
# sql_exporter job of prometheus.yml). It follows chat like the first.
#
# POSIX sh only: the Prometheus image has BusyBox, no bash and no Python.
set -eu

targets_file=${PROMETHEUS_TARGETS_FILE:-/tmp/prometheus-targets/epicstaff.json}
# Not next to the first list: the epicstaff job reads every file of that directory.
sql_exporter_targets_file=${PROMETHEUS_SQL_EXPORTER_TARGETS_FILE:-/tmp/prometheus-sql-exporter-targets/sql-exporters.json}

# >>> env_bool
# Strict boolean environment flag, accepting exactly the values Env.bool accepts
# (src/shared/envtools.py). Copied verbatim into every script that needs it;
# .github/scripts/check_env_conventions.py fails CI if the copies or the values drift.
# Usage: if env_bool NAME [DEFAULT]; then ...; fi
# Returns 0 for true and 1 for false. DEFAULT applies only when NAME is unset.
# An unset NAME without DEFAULT, or any other value, exits the script with 64.
env_bool() {
  eval "env_bool_is_set=\${$1+set}"
  if [ -n "$env_bool_is_set" ]; then
    eval "env_bool_value=\${$1}"
  elif [ $# -ge 2 ]; then
    env_bool_value=$2
  else
    echo "ERROR: environment variable $1 is not set." >&2
    exit 64
  fi
  case "$(printf '%s' "$env_bool_value" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' | tr '[:upper:]' '[:lower:]')" in
    1|on|t|true|y|yes) return 0 ;;
    0|f|false|n|no|off) return 1 ;;
  esac
  echo "ERROR: environment variable $1='$env_bool_value' is not a boolean. Use one of 1, on, t, true, y, yes for true or 0, f, false, n, no, off for false (case-insensitive)." >&2
  exit 64
}
# <<< env_bool

# The rule src/django_app/entrypoint.sh applies to DJANGO_SGI_WORKERS. A wrong value stops the
# container here: with a wrong list Prometheus would run and silently watch the wrong ports.
require_whole_number() {
  eval "whole_number_value=\${$1-}"
  case "$whole_number_value" in
    '' | *[!0-9]* | 0*)
      echo "ERROR: $1='$whole_number_value' is not a whole number of 1 or more." >&2
      exit 64
      ;;
  esac
}

entries=
sql_exporter_entries='  {"targets": ["crewdb_exporter:9399"]}'
# add_target SERVICE HOST PORT WORKER
add_target() {
  entry=$(printf '  {"targets": ["%s:%s"], "labels": {"service": "%s", "worker": "%s"}}' \
    "$2" "$3" "$1" "$4")
  if [ -n "$entries" ]; then
    entries="$entries,
$entry"
  else
    entries=$entry
  fi
}

# add_workers SERVICE HOST FIRST_PORT WORKER_COUNT: one target for each worker, from FIRST_PORT up.
add_workers() {
  worker=1
  while [ "$worker" -le "$4" ]; do
    add_target "$1" "$2" "$(($3 + worker - 1))" "$worker"
    worker=$((worker + 1))
  done
}

# add_service SERVICE PORT_VARIABLE: a service with one process, at its compose service name.
add_service() {
  require_whole_number "$2"
  eval "service_port=\${$2}"
  add_target "$1" "$1" "$service_port" 1
}

if [ -z "${DJANGO_HOST-}" ]; then
  echo "ERROR: environment variable DJANGO_HOST is not set or empty." >&2
  exit 64
fi
require_whole_number DJANGO_PORT
require_whole_number DJANGO_SGI_WORKERS
add_workers django_app "$DJANGO_HOST" "$((DJANGO_PORT + 1))" "$DJANGO_SGI_WORKERS"

add_service django_jobs DJANGO_JOBS_MONITORING_PORT
add_service crew CREW_MONITORING_PORT
add_service agent AGENT_MONITORING_PORT
add_service manager MANAGER_MONITORING_PORT
add_service knowledge_new KNOWLEDGE_MONITORING_PORT
add_service sandbox_new SANDBOX_MONITORING_PORT
add_service webhook WEBHOOK_MONITORING_PORT

# The third-party containers. The service label is the container that is watched, the host is
# what answers for it: its exporter (on the exporter's own port), or the container itself. The
# gateway answers at its name on monitoring-network alone. The file storage is not here: it
# sends its metrics to Prometheus.
add_target crewdb crewdb_exporter 9399 1
add_target redis redis_exporter 9121 1
add_target epicstaff-nginx nginx-metrics 9113 1
add_target frontend frontend 9113 1

if env_bool CHAT_ENABLED; then
  require_whole_number CHAT_MONITORING_PORT
  require_whole_number CHAT_WORKERS
  add_workers chat chat "$CHAT_MONITORING_PORT" "$CHAT_WORKERS"
  add_target chatdb chatdb_exporter 9399 1
  sql_exporter_entries="$sql_exporter_entries,
  {\"targets\": [\"chatdb_exporter:9399\"]}"
fi

if env_bool REALTIME_ENABLED; then
  require_whole_number REALTIME_MONITORING_PORT
  require_whole_number REALTIME_SGI_WORKERS
  add_workers realtime realtime "$REALTIME_MONITORING_PORT" "$REALTIME_SGI_WORKERS"
fi

# The auditor runs while either audit trail is on (src/auditor/entrypoint.sh).
session_audit=false
user_audit=false
if env_bool SESSION_AUDIT_TRAIL_ENABLED; then session_audit=true; fi
if env_bool USER_AUDIT_TRAIL_ENABLED; then user_audit=true; fi
if [ "$session_audit" = true ] || [ "$user_audit" = true ]; then
  add_service auditor AUDITOR_MONITORING_PORT
  add_target opensearch opensearch_exporter 9114 1
fi

# write_list <file> <entries>: written whole, then moved, as Prometheus re-reads the file
# whenever it changes.
write_list() {
  mkdir -p "$(dirname "$1")"
  printf '[\n%s\n]\n' "$2" > "$1.tmp"
  mv "$1.tmp" "$1"
}

write_list "$targets_file" "$entries"
write_list "$sql_exporter_targets_file" "$sql_exporter_entries"

exec "$@"
