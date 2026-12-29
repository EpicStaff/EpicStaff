#!/usr/bin/env bash
# Checks src/monitoring/prometheus/render-static-rules.sh: the rules it writes hold the memory
# and the CPU cores of the machine as the kernel files give them and the memory limit of redis
# as REDIS_MEMORY gives it, the command it is given runs, and a value it cannot read stops the
# start instead of leaving a wrong number on the dashboards.
#
# Usage: bash src/monitoring/tests/check_static_rules.sh
set -euo pipefail

script="$(cd "$(dirname "${BASH_SOURCE[0]}")/../prometheus" && pwd)/render-static-rules.sh"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
failed=0

ok() { echo "ok - $1"; }
fail() {
  echo "FAIL - $1" >&2
  failed=1
}

# render <REDIS_MEMORY> <command>...: runs the script on the fake kernel files, then the command.
render() {
  local redis_memory=$1
  shift
  env -i PATH="$PATH" PROMETHEUS_STATIC_RULES_FILE="$work/static.yml" \
    MACHINE_MEMINFO_FILE="$work/meminfo" MACHINE_CPUINFO_FILE="$work/cpuinfo" \
    REDIS_MEMORY="$redis_memory" sh "$script" "$@"
}

# render_cpus <CREWDB_CPUS> <REDIS_CPUS> <OPENSEARCH_CPUS>: runs the script with these CPU limits.
render_cpus() {
  env -i PATH="$PATH" PROMETHEUS_STATIC_RULES_FILE="$work/static.yml" \
    MACHINE_MEMINFO_FILE="$work/meminfo" MACHINE_CPUINFO_FILE="$work/cpuinfo" \
    REDIS_MEMORY=512m CREWDB_CPUS="$1" REDIS_CPUS="$2" OPENSEARCH_CPUS="$3" sh "$script" true
}

# rules: each rule as "name expression", one after the other on a line.
rules() {
  awk '$2 == "record:" { name = $3 } $1 == "expr:" { sub(/^ *expr: /, ""); printf "%s %s | ", name, $0 }' \
    "$work/static.yml"
}

printf 'MemTotal:       32745256 kB\nMemFree:         1000000 kB\nSwapTotal:       8388604 kB\n' > "$work/meminfo"
printf 'processor\t: 0\nmodel name\t: test\n\nprocessor\t: 1\nmodel name\t: test\n\nprocessor\t: 2\n\nprocessor\t: 3\n' > "$work/cpuinfo"

output=$(render 512m echo started)
expected='epicstaff:machine_memory_bytes vector(33531142144) | epicstaff:machine_cpu_cores vector(4) | epicstaff:configured_memory_limit_bytes label_replace(vector(536870912), "service", "redis", "", "") | '
if [ "$(rules)" = "$expected" ]; then
  ok "MemTotal in kB becomes bytes, four processor lines become 4 cores, 512m becomes 536870912 bytes"
else
  fail "unexpected rules: $(rules)"
fi
if [ "$output" = started ]; then
  ok "the script runs the command it is given after writing the rules"
else
  fail "the command did not run (output: $output)"
fi

# redis_limit <REDIS_MEMORY> <bytes>: the limit of redis written for the value.
redis_limit() {
  render "$1" true
  if grep -q "label_replace(vector($2), \"service\", \"redis\"" "$work/static.yml"; then
    ok "REDIS_MEMORY=$1 is $2 bytes"
  else
    fail "REDIS_MEMORY=$1: expected $2 bytes, got $(grep configured -A1 "$work/static.yml" | tail -1)"
  fi
}

redis_limit 2g 2147483648
redis_limit 3584M 3758096384
redis_limit 1.5g 1610612736
redis_limit 512mb 536870912
redis_limit 256MiB 268435456
redis_limit 1073741824 1073741824
# Above 2 GiB: some awk print a negative number with %d.
redis_limit 16g 17179869184

# refuses <REDIS_MEMORY> <description>: the script must stop with 64 and write no rules.
refuses() {
  rm -f "$work/static.yml"
  status=0
  render "$1" true 2> /dev/null || status=$?
  if [ "$status" = 64 ] && [ ! -e "$work/static.yml" ]; then
    ok "$2"
  else
    fail "expected status 64 and no rules: $2 (status $status)"
  fi
}

refuses "" "an empty REDIS_MEMORY stops the start"
refuses "lots" "a REDIS_MEMORY that is not a size stops the start"
refuses "512x" "a REDIS_MEMORY with an unknown unit stops the start"

render_cpus 2 0.5 0
expected='epicstaff:configured_cpu_limit_cores label_replace(vector(2), "service", "crewdb", "", "") or label_replace(vector(0.5), "service", "redis", "", "") | '
if [ "$(rules | sed 's/.*configured_memory_limit_bytes[^|]*| //')" = "$expected" ]; then
  ok "CPU limits become a rule for each limited container, 0 is no limit"
else
  fail "unexpected CPU limit rule: $(rules)"
fi

render_cpus 0 0 0.0
if grep -q configured_cpu_limit_cores "$work/static.yml"; then
  fail "no CPU limit at all must write no CPU limit rule"
else
  ok "no CPU limit at all writes no CPU limit rule"
fi

rm -f "$work/static.yml"
status=0
render_cpus 2 lots 0 2> /dev/null || status=$?
if [ "$status" = 64 ] && [ ! -e "$work/static.yml" ]; then
  ok "a CPU limit that is not a number stops the start"
else
  fail "expected status 64 and no rules for REDIS_CPUS=lots (status $status)"
fi

printf 'MemFree:         1000000 kB\n' > "$work/meminfo"
refuses 512m "a meminfo file without MemTotal stops the start"

printf 'MemTotal:       32745256 kB\n' > "$work/meminfo"
printf 'model name\t: test\n' > "$work/cpuinfo"
refuses 512m "a cpuinfo file without a processor line stops the start"

if [ "$failed" = 0 ]; then
  echo "All static rule checks passed."
else
  exit 1
fi
