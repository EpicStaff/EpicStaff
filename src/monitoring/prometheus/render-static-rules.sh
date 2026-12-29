#!/bin/sh
# Writes, as Prometheus rules, the numbers no target reports and that stay the same while
# Prometheus runs, then runs the command given as its arguments. The prometheus container runs
# it at start, after render-targets.sh. The rules:
#
#   - epicstaff:machine_memory_bytes, epicstaff:machine_cpu_cores: what the machine has, read
#     from the kernel. /proc/meminfo and /proc/cpuinfo show the machine, not the container,
#     also under a memory or CPU limit. Where the container runtime shows a container its own
#     share in /proc (LXCFS, a sandboxed runtime), the numbers are that share.
#   - epicstaff:configured_memory_limit_bytes{service="redis"}: the memory limit of the redis
#     container, from REDIS_MEMORY, the value compose gives it as mem_limit. Redis reports the
#     numbers of its server, not of its container, so nothing else can tell it. A change of
#     REDIS_MEMORY reaches the dashboards when the containers are recreated with it.
#   - epicstaff:configured_cpu_limit_cores{service="crewdb"|"redis"|"opensearch"}: the CPU
#     limit compose gives these containers (CREWDB_CPUS, REDIS_CPUS, OPENSEARCH_CPUS, compose
#     cpus). Their exporters report the server, not the container. 0 or unset is no limit, and
#     such a container gets no series.
#
# POSIX sh only: the Prometheus image has BusyBox, no bash and no Python.
set -eu

rules_file=${PROMETHEUS_STATIC_RULES_FILE:-/tmp/prometheus-rules/static.yml}
meminfo_file=${MACHINE_MEMINFO_FILE:-/proc/meminfo}
cpuinfo_file=${MACHINE_CPUINFO_FILE:-/proc/cpuinfo}

# require_whole_number <what> <value>: exits with 64 unless the value is a whole number of 1 or more.
require_whole_number() {
  case "$2" in
    '' | *[!0-9]* | 0*)
      echo "ERROR: could not read $1 (got '$2')." >&2
      exit 64
      ;;
  esac
}

# compose_bytes <value>: prints a compose byte value (512m, 2g, 1.5g, 1073741824) in bytes, or
# nothing when it is not one. Units as compose reads them: b, k, m, g, t, p, powers of 1024, an
# optional i and b after them, in any case.
compose_bytes() {
  printf '%s\n' "$1" | awk '
    {
      value = tolower($0)
      if (value !~ /^[0-9]+(\.[0-9]+)? ?[kmgtp]?i?b?$/) exit
      number = value
      sub(/ ?[kmgtp]?i?b?$/, "", number)
      unit = substr(value, length(number) + 1)
      gsub(/[ ib]/, "", unit)
      # index() of an empty string is not 0 in every awk.
      power = unit == "" ? 0 : index("kmgtp", unit)
      bytes = number * 1024 ^ power
      # %d of BusyBox awk stops at 2 GiB; %.0f prints the whole number.
      if (bytes >= 1) printf "%.0f\n", bytes
    }'
}

# add_cpu_limit <service> <variable>: adds the CPU limit compose gives the service, from its
# variable, to cpu_limits. Exits with 64 unless the value is a number (fractions allowed).
cpu_limits=
add_cpu_limit() {
  eval "cpu_limit=\${$2-}"
  case "$cpu_limit" in
    '') return 0 ;;
    *[!0-9.]* | .* | *. | *.*.*)
      echo "ERROR: $2='$cpu_limit' is not a number of CPUs." >&2
      exit 64
      ;;
  esac
  # 0 (or 0.0) is how compose is told "no limit".
  if awk -v cpus="$cpu_limit" 'BEGIN { exit !(cpus + 0 > 0) }'; then
    branch="label_replace(vector($cpu_limit), \"service\", \"$1\", \"\", \"\")"
    cpu_limits=${cpu_limits:+$cpu_limits or }$branch
  fi
}

add_cpu_limit crewdb CREWDB_CPUS
add_cpu_limit redis REDIS_CPUS
add_cpu_limit opensearch OPENSEARCH_CPUS

# "MemTotal:       32745256 kB": the unit of this line is always kB.
memory_kb=$(awk '$1 == "MemTotal:" { print $2 }' "$meminfo_file")
require_whole_number "the memory of the machine from $meminfo_file" "$memory_kb"

# One "processor : N" line for each core. grep -c prints 0 and fails when there is none.
cpu_cores=$(grep -c '^processor[[:space:]]*:' "$cpuinfo_file" || true)
require_whole_number "the CPU cores of the machine from $cpuinfo_file" "$cpu_cores"

redis_memory_bytes=$(compose_bytes "${REDIS_MEMORY-}")
require_whole_number "the memory limit of redis from REDIS_MEMORY='${REDIS_MEMORY-}'" "$redis_memory_bytes"

mkdir -p "$(dirname "$rules_file")"
cat > "$rules_file" <<RULES
groups:
  - name: epicstaff_static
    rules:
      - record: epicstaff:machine_memory_bytes
        expr: vector($((memory_kb * 1024)))
      - record: epicstaff:machine_cpu_cores
        expr: vector($cpu_cores)
      - record: epicstaff:configured_memory_limit_bytes
        expr: label_replace(vector($redis_memory_bytes), "service", "redis", "", "")
RULES
if [ -n "$cpu_limits" ]; then
  cat >> "$rules_file" <<RULES
      - record: epicstaff:configured_cpu_limit_cores
        expr: $cpu_limits
RULES
fi

exec "$@"
