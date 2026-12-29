"""Check the Grafana dashboards in src/monitoring/grafana/dashboards without starting Grafana.

Run from the repo root: ``python3 src/monitoring/tests/check_dashboards.py``. Fails when

- a dashboard file is not valid JSON, or has no ``uid`` (links between dashboards use it);
- a panel query reads a data source other than the provisioned Prometheus one;
- a query names an ``epicstaff`` series that nothing produces: neither a recording rule in
  src/monitoring/prometheus/rules, nor a rule render-static-rules.sh writes at start, nor a metric
  the services report (``SERVICE_METRICS``).
  A misspelled name would otherwise show as an empty panel, with no error anywhere.
"""

import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path

MONITORING_ROOT = Path(__file__).resolve().parents[1]
DASHBOARDS = MONITORING_ROOT / "grafana" / "dashboards"
RULES = MONITORING_ROOT / "prometheus" / "rules"
# It writes its rules at start, in the same form as a rule file.
STATIC_RULES_SCRIPT = MONITORING_ROOT / "prometheus" / "render-static-rules.sh"
DATASOURCE_UID = "epicstaff-prometheus"

# Wire contract with the services: the names their monitoring modules report on /metrics.
SERVICE_METRICS = {
    "epicstaff_container_cpu_seconds_total",
    "epicstaff_container_memory_bytes",
    "epicstaff_container_memory_limit_bytes",
    "epicstaff_http_requests_total",
    "epicstaff_http_request_duration_seconds_bucket",
    "epicstaff_http_request_duration_seconds_count",
    "epicstaff_http_request_duration_seconds_sum",
    "epicstaff_http_requests_in_progress",
    "epicstaff_service_healthy",
    "epicstaff_django_request_slots",
    "epicstaff_django_request_slots_in_use",
    "epicstaff_django_request_slots_waiting",
    "epicstaff_django_requests_refused_total",
    "epicstaff_django_db_pool_connections",
    "epicstaff_django_db_pool_max_connections",
    "epicstaff_django_db_pool_requests_waiting",
    "epicstaff_sessions_in_progress",
    "epicstaff_sessions_finished_total",
    "epicstaff_session_duration_seconds_bucket",
    "epicstaff_open_streams",
    "epicstaff_llm_calls_total",
    "epicstaff_llm_call_attempts_total",
    "epicstaff_llm_call_duration_seconds_bucket",
    "epicstaff_sandbox_executions_queued",
    "epicstaff_sandbox_executions_running",
    "epicstaff_sandbox_worker_start_time_seconds",
    "epicstaff_sandbox_executions_held",
    "epicstaff_sandbox_queue_wait_seconds_bucket",
    "epicstaff_sandbox_refusals_total",
    "epicstaff_sandbox_executions_finished_total",
    "epicstaff_sandbox_execution_duration_seconds_bucket",
    "epicstaff_sandbox_worker_guaranteed_slots",
    "epicstaff_knowledge_indexing_in_progress",
    "epicstaff_knowledge_indexing_finished_total",
    "epicstaff_knowledge_indexing_duration_seconds_bucket",
}
SERIES_NAME = re.compile(r"\bepicstaff[a-zA-Z0-9_:]*")
QUOTED = re.compile(r'"[^"]*"')
RECORDED_NAME = re.compile(r"^\s*-\s*record:\s*(\S+)\s*$", re.MULTILINE)


def recorded_series() -> set[str]:
    return {
        name
        for rule_file in (*RULES.glob("*.yml"), STATIC_RULES_SCRIPT)
        for name in RECORDED_NAME.findall(rule_file.read_text(encoding="utf-8"))
    }


def panels_of(dashboard: dict) -> Iterator[dict]:
    for panel in dashboard.get("panels", []):
        yield panel
        # A collapsed row keeps its panels inside itself.
        yield from panel.get("panels", [])


def problems_of(dashboard_file: Path, known_series: set[str]) -> list[str]:
    try:
        dashboard = json.loads(dashboard_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return [f"not valid JSON: {error}"]
    problems = []
    if not dashboard.get("uid"):
        problems.append("no uid")
    for panel in panels_of(dashboard):
        title = panel.get("title", "<no title>")
        for target in panel.get("targets", []):
            uid = (target.get("datasource") or {}).get("uid")
            if uid != DATASOURCE_UID:
                problems.append(f"panel {title!r}: data source uid {uid!r}, not {DATASOURCE_UID!r}")
            # Without the quoted label values: a service name such as "epicstaff-nginx" is
            # not a series.
            for name in SERIES_NAME.findall(QUOTED.sub('""', target.get("expr", ""))):
                if name not in known_series:
                    problems.append(f"panel {title!r}: nothing produces the series {name}")
    return problems


def main() -> int:
    dashboard_files = sorted(DASHBOARDS.rglob("*.json"))
    if not dashboard_files:
        print(f"FAIL - no dashboard in {DASHBOARDS}", file=sys.stderr)
        return 1
    known_series = SERVICE_METRICS | recorded_series()
    failed = False
    for dashboard_file in dashboard_files:
        problems = problems_of(dashboard_file, known_series)
        for problem in problems:
            print(f"FAIL - {dashboard_file.name}: {problem}", file=sys.stderr)
        if not problems:
            print(f"ok - {dashboard_file.name}")
        failed = failed or bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
