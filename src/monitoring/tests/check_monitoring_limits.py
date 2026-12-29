"""Check the memory limits of the monitoring containers written in the Prometheus rules.

Run from the repo root: ``python3 src/monitoring/tests/check_monitoring_limits.py``. The
monitoring containers cannot read the limit of their own container, so the rule
``epicstaff:monitoring_container_memory_limit_bytes`` repeats the ``mem_limit`` of each of them
from src/docker-compose.yaml. Fails when the two differ or a service is in one and not in the
other: the EpicStaff overview dashboard would then show a wrong limit, with no error anywhere.
"""

import re
import sys
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = SOURCE_ROOT / "docker-compose.yaml"
RULES = SOURCE_ROOT / "monitoring" / "prometheus" / "rules" / "containers.yml"
MONITORING_SERVICE = re.compile(r"^(prometheus|grafana|[a-z]+_exporter)$")
SERVICE_LINE = re.compile(r"^  ([a-z_-]+):$")
LIMIT_LINE = re.compile(r"^    mem_limit: (\d+)m$")
RULE_LIMIT = re.compile(r'vector\((\d+) \* 1024 \* 1024\), "service", "([a-z_]+)"')


def compose_limits() -> dict[str, int]:
    limits = {}
    service = None
    for line in COMPOSE.read_text(encoding="utf-8").splitlines():
        if started := SERVICE_LINE.match(line):
            service = started.group(1)
        elif (limit := LIMIT_LINE.match(line)) and service and MONITORING_SERVICE.match(service):
            limits[service] = int(limit.group(1))
    return limits


def rule_limits() -> dict[str, int]:
    return {
        service: int(megabytes)
        for megabytes, service in RULE_LIMIT.findall(RULES.read_text(encoding="utf-8"))
    }


def main() -> int:
    in_compose = compose_limits()
    in_rules = rule_limits()
    if not in_compose:
        print("FAIL - no monitoring service with a mem_limit found in the compose file")
        return 1
    if in_compose != in_rules:
        print("FAIL - the limits in the rules differ from the compose file (MiB)")
        for service in sorted(in_compose.keys() | in_rules.keys()):
            print(f"  {service}: compose {in_compose.get(service)}, rules {in_rules.get(service)}")
        return 1
    print(f"ok - {len(in_rules)} monitoring containers have the limit of the compose file")
    return 0


if __name__ == "__main__":
    sys.exit(main())
