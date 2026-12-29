"""Write the Grafana dashboards of EpicStaff: the dashboard of each service into
src/monitoring/grafana/dashboards/Services, and the EpicStaff overview next to that folder.

Run from the repo root: ``python3 src/monitoring/grafana/build_service_dashboards.py``. Every
service dashboard starts with the same block: the Service row (status, CPU, memory, worker
processes), then the HTTP and Messaging rows for a service that has them. The rows of its own
work come after it. The overview and the service dashboards share their panels, colours and
units, written once, here. Edit this file, run it, and commit the JSON files it writes;
``--check`` fails when they are out of date (CI runs it).
"""

import json
import sys
from collections.abc import Callable
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent / "dashboards" / "Services"
DATASOURCE = {"type": "prometheus", "uid": "epicstaff-prometheus"}
GREEN, ORANGE, RED = "#2fb344", "#f59f00", "#e03131"
SHARE = {
    "mode": "absolute",
    "steps": [
        {"color": GREEN, "value": None},
        {"color": ORANGE, "value": 0.7},
        {"color": RED, "value": 0.9},
    ],
}
NEUTRAL = {"mode": "absolute", "steps": [{"color": "text", "value": None}]}
TILE_HEIGHT = 4
CHART_HEIGHT = 8
# An instant query that finds no series gives no number at all: -1 stands for "not there".
NOT_SET = [{"type": "value", "options": {"-1": {"text": "none", "index": 0}}}]
# A quantile of no events is NaN.
NO_VALUE = [
    {"type": "special", "options": {"match": "null+nan", "result": {"text": "-", "index": 0}}}
]
# epicstaff:container_status.
STATE = [
    {
        "type": "value",
        "options": {
            "2": {"text": "Up", "color": GREEN, "index": 0},
            "1": {"text": "Unhealthy", "color": ORANGE, "index": 1},
            "0": {"text": "Down", "color": RED, "index": 2},
            "-1": {"text": "Off", "color": "text", "index": 3},
        },
    }
]
WORKER = "Worker {{worker}}"
PYTHON = "and on (instance) python_info"


def target(expr, legend="", ref_id="A", instant=False):
    return {
        "refId": ref_id,
        "datasource": DATASOURCE,
        "expr": expr,
        "legendFormat": legend,
        "range": not instant,
        "instant": instant,
    }


def by_ref(ref_id, properties):
    return {"matcher": {"id": "byFrameRefID", "options": ref_id}, "properties": properties}


def by_name(name, properties):
    return {"matcher": {"id": "byName", "options": name}, "properties": properties}


def fixed_colour(colour):
    return {"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}


def tile(
    title, description, targets, column, line, width, defaults=None, overrides=None, mappings=None
):
    """Numbers without a graph; several numbers stand side by side, each with its name."""
    panel = {
        "type": "stat",
        "title": title,
        "datasource": DATASOURCE,
        "gridPos": {"x": column, "y": line, "w": width, "h": TILE_HEIGHT},
        "targets": targets,
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "thresholds": NEUTRAL,
                "mappings": mappings or [],
                **(defaults or {}),
            },
            "overrides": overrides or [],
        },
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "value_and_name" if len(targets) > 1 else "value",
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "center",
            "orientation": "vertical",
            "text": {"valueSize": 20, "titleSize": 12},
        },
    }
    if description:
        panel["description"] = description
    return panel


def chart(title, description, targets, column, line, unit, overrides=None, defaults=None, width=12):
    """Lines over time; the legend gives the value now and the highest one.

    The legend stands on the right of a half-width chart and under a narrower one.
    """
    custom = {
        "drawStyle": "line",
        "lineWidth": 2,
        "lineInterpolation": "linear",
        "fillOpacity": 0,
        "showPoints": "never",
        "spanNulls": True,
        "axisBorderShow": False,
    }
    if unit in ("short", "reqps"):
        # A count or a rate that stays at 0 would otherwise get an axis up to 100.
        custom["axisSoftMax"] = 1
    if unit == "s":
        custom_mappings = NO_VALUE
    else:
        custom_mappings = []
    return {
        "type": "timeseries",
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "gridPos": {"x": column, "y": line, "w": width, "h": CHART_HEIGHT},
        "targets": targets,
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "min": 0,
                "mappings": custom_mappings,
                "color": {"mode": "palette-classic"},
                "custom": custom,
                **(defaults or {}),
            },
            "overrides": overrides or [],
        },
        "options": {
            "legend": {
                "displayMode": "table",
                "placement": "right" if width >= 12 else "bottom",
                "showLegend": True,
                "calcs": ["lastNotNull", "max"],
                "sortBy": "Name",
                "sortDesc": False,
            },
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
    }


def row(title, line):
    return {
        "type": "row",
        "title": title,
        "collapsed": False,
        "panels": [],
        "gridPos": {"x": 0, "y": line, "w": 24, "h": 1},
    }


def text_number(ref_id, unit, decimals=0, mappings=None, thresholds=None):
    """The properties of one number of a tile that is not coloured by the tile's thresholds."""
    properties = [{"id": "unit", "value": unit}, {"id": "decimals", "value": decimals}]
    if mappings:
        properties.append({"id": "mappings", "value": mappings})
    if thresholds:
        properties.append({"id": "thresholds", "value": thresholds})
    else:
        properties.append(fixed_colour("text"))
    return by_ref(ref_id, properties)


def alert_from(orange=None, red=None):
    """Thresholds of a count: plain text, then orange and red from the given values."""
    steps = [{"color": "text", "value": None}]
    if orange is not None:
        steps.append({"color": ORANGE, "value": orange})
    if red is not None:
        steps.append({"color": RED, "value": red})
    return {"mode": "absolute", "steps": steps}


def add_limit_line(panel, expr):
    """Draw a limit as a dashed line: no row in the legend, and the axis follows the series.

    The line shows up when the series come close to it.
    """
    panel["targets"].append(target(expr, "limit", "limit"))
    panel["fieldConfig"]["defaults"]["thresholds"] = {
        "mode": "absolute",
        "steps": [{"color": "transparent", "value": None}, {"color": RED, "value": None}],
    }
    panel["fieldConfig"]["defaults"]["custom"]["thresholdsStyle"] = {"mode": "dashed"}
    panel["transformations"] = [
        {
            "id": "configFromData",
            "options": {
                "configRefId": "limit",
                "mappings": [{"fieldName": "limit", "handlerKey": "threshold1"}],
            },
        }
    ]
    return panel


def by_worker(expr, selector, fill="0"):
    """A value by worker that shows `fill` for a worker with no series yet: a metric with labels
    has none until its first event. A quantile of nothing is NaN, shown as -."""
    return f'{expr} or (sum by (worker) (up{{job="epicstaff", {selector}}}) * {fill})'


def quantile_now(quantile, metric, selector):
    """The quantile of the last 5 minutes, of every worker together."""
    return f"histogram_quantile({quantile}, sum by (le) (rate({metric}{{{selector}}}[5m]))) or vector(NaN)"


def quantile_of_range(quantile, metric, selector):
    """The quantile of the time range chosen at the top right: for events too rare for 5 minutes."""
    return (
        f"histogram_quantile({quantile}, sum by (le) (increase({metric}{{{selector}}}[$__range])))"
        " or vector(NaN)"
    )


def service_rows(selector, line, processes=True, title="Service"):
    """The block every service has: its state, CPU, memory and worker processes.

    A container whose processes Prometheus does not scrape (a third-party one, the sandbox
    worker) has no Workers tile, and its charts show the container instead of its workers.
    """
    panels = [row(title, line)]
    line += 1
    container = f"{{{selector}}}"
    scrape = f'{{job="epicstaff", {selector}}}'
    panels += [
        tile(
            "Status",
            "State: Up when the container answers and its health check passes. Unhealthy when "
            "the health check fails. Down when the container does not answer. Off when its "
            "feature is off. Uptime: the time since the last start. Restarts: restarts in the "
            "time range at the top right.",
            [
                target(
                    f"max(epicstaff:container_status{container}) or vector(-1)", "State", "A", True
                ),
                target(
                    f"min(epicstaff:container_uptime_seconds{container})",
                    "Uptime",
                    "B",
                    True,
                ),
                target(
                    f"max(resets(epicstaff:container_uptime_seconds{container}[$__range])) or vector(0)",
                    "Restarts",
                    "C",
                    True,
                ),
            ],
            0,
            line,
            7,
            overrides=[
                by_ref("A", [{"id": "mappings", "value": STATE}]),
                text_number("B", "s", 1),
                text_number("C", "none", thresholds=alert_from(orange=1, red=3)),
            ],
        ),
        tile(
            "CPU",
            "Load: the CPU in use as a percentage of the limit. Without a limit, it is a "
            "percentage of all cores of the machine. Used: the cores in use now. Limit: the "
            "CPU limit of the container.",
            [
                target(
                    f"max(epicstaff:container_cpu_cores{container}) / max(epicstaff:container_cpu_ceiling_cores{container})",
                    "Load",
                    "A",
                    True,
                ),
                target(f"max(epicstaff:container_cpu_cores{container})", "Used", "B", True),
                target(
                    f"max(epicstaff:container_cpu_limit_cores{container}) or vector(-1)",
                    "Limit",
                    "C",
                    True,
                ),
            ],
            7,
            line,
            6,
            {"unit": "percentunit", "decimals": 1, "thresholds": SHARE},
            [
                text_number("B", "suffix: cores", 2),
                text_number("C", "suffix: cores", 2, NOT_SET),
            ],
        ),
        tile(
            "Memory",
            "Load: the memory in use as a percentage of the limit. File cache is included. "
            "Used: the memory in use now. Limit: the memory limit of the container.",
            [
                target(
                    f"max(epicstaff:container_memory_bytes{container}) / max(epicstaff:container_memory_limit_bytes{container})",
                    "Load",
                    "A",
                    True,
                ),
                target(f"max(epicstaff:container_memory_bytes{container})", "Used", "B", True),
                target(
                    f"max(epicstaff:container_memory_limit_bytes{container}) or vector(-1)",
                    "Limit",
                    "C",
                    True,
                ),
            ],
            13,
            line,
            6,
            {"unit": "percentunit", "decimals": 0, "thresholds": SHARE},
            [text_number("B", "bytes"), text_number("C", "bytes", mappings=NOT_SET)],
        ),
    ]
    if processes:
        panels.append(
            tile(
                "Workers",
                "Up: worker processes that answer. Down: worker processes that do not answer.",
                [
                    target(f"count(up{scrape} == 1) or vector(0)", "Up", "A", True),
                    target(f"count(up{scrape} == 0) or vector(0)", "Down", "B", True),
                ],
                19,
                line,
                4,
                {"decimals": 0},
                [text_number("B", "none", thresholds=alert_from(red=1))],
            )
        )
    line += TILE_HEIGHT
    if not processes:
        return panels + container_charts(container, line), line + CHART_HEIGHT
    panels += [
        chart(
            "CPU by worker",
            "The CPU of each worker process. 100% is one core. A Python process uses one core "
            "at a time.",
            [
                target(
                    f"sum by (worker) (rate(process_cpu_seconds_total{scrape}[2m]) {PYTHON})",
                    WORKER,
                )
            ],
            0,
            line,
            "percentunit",
        ),
        add_limit_line(
            chart(
                "Memory by worker",
                "The memory of each worker process. The dashed line is the memory limit of the"
                " container. It shows when the memory is near the limit.",
                [
                    target(
                        f"sum by (worker) (process_resident_memory_bytes{scrape} {PYTHON})",
                        WORKER,
                    )
                ],
                12,
                line,
                "bytes",
            ),
            f"max(epicstaff:container_memory_limit_bytes{container})",
        ),
    ]
    return panels, line + CHART_HEIGHT


def container_charts(container, line):
    """CPU and memory of the whole container over time; the memory with its limit as a dashed line.

    The CPU has no limit line: most containers have no CPU limit, and a line drawn from no value
    would sit at 0. The CPU tile gives the limit.
    """
    return [
        chart(
            "CPU",
            "The CPU of the container. 100% is one core. The CPU tile shows the limit.",
            [target(f"max(epicstaff:container_cpu_cores{container})", "Container")],
            0,
            line,
            "percentunit",
        ),
        add_limit_line(
            chart(
                "Memory",
                "The memory of the container, with file cache. The dashed line is the memory "
                "limit. It shows when the memory is near the limit.",
                [target(f"max(epicstaff:container_memory_bytes{container})", "Container")],
                12,
                line,
                "bytes",
            ),
            f"max(epicstaff:container_memory_limit_bytes{container})",
        ),
    ]


def http_rows(selector, line, request_slots=False):
    """A service with an HTTP server: its requests now, and by worker over time.

    Grafana moves a panel up into any free space above it, so the tiles of a row reach past
    the start of the last chart under them: without the request slots, the Requests tile is
    wider.
    """
    metric = f"{{{selector}}}"
    errors = f'{{{selector}, status_code=~"5.."}}'
    duration = "epicstaff_http_request_duration_seconds_bucket"
    panels = [row("HTTP", line)]
    line += 1
    panels.append(
        tile(
            "Requests",
            "In progress: requests without a response yet. Rate: requests per second. 5xx: "
            "requests with a server error, as a percentage. p50 and p95: 50% and 95% of "
            "requests got a response in less time. All values are for the last 5 minutes and "
            "all workers. The time stops when the response starts.",
            [
                target(
                    f"sum(epicstaff_http_requests_in_progress{metric}) or vector(0)",
                    "In progress",
                    "A",
                    True,
                ),
                target(
                    f"sum(rate(epicstaff_http_requests_total{metric}[5m])) or vector(0)",
                    "Rate",
                    "B",
                    True,
                ),
                target(
                    f"(sum(rate(epicstaff_http_requests_total{errors}[5m])) or vector(0))"
                    f" / (sum(rate(epicstaff_http_requests_total{metric}[5m])) > 0) or vector(0)",
                    "5xx",
                    "C",
                    True,
                ),
                target(quantile_now(0.5, duration, selector), "p50", "D", True),
                target(quantile_now(0.95, duration, selector), "p95", "E", True),
            ],
            0,
            line,
            12 if request_slots else 18,
            {"decimals": 0},
            [
                text_number("B", "reqps", 2),
                text_number("C", "percentunit", 1, thresholds=alert_from(orange=0.001, red=0.05)),
                text_number("D", "s", 1, NO_VALUE),
                text_number("E", "s", 1, NO_VALUE),
            ],
        )
    )
    if request_slots:
        panels.append(
            tile(
                "Request slots",
                "Each worker runs one request in each slot at the same time. Other requests "
                "wait for a slot. After the timeout, the worker refuses a request with 503. In"
                " use and Limit: slots of all workers. Waiting: requests that wait now. "
                "Refused: refused requests in the time range at the top right.",
                [
                    target(
                        f"sum(epicstaff_django_request_slots_in_use{metric}) or vector(0)",
                        "In use",
                        "A",
                        True,
                    ),
                    target(f"sum(epicstaff_django_request_slots{metric})", "Limit", "B", True),
                    target(
                        f"sum(epicstaff_django_request_slots_waiting{metric}) or vector(0)",
                        "Waiting",
                        "C",
                        True,
                    ),
                    target(
                        f"sum(increase(epicstaff_django_requests_refused_total{metric}[$__range])) or vector(0)",
                        "Refused",
                        "D",
                        True,
                    ),
                ],
                12,
                line,
                8,
                {"decimals": 0},
                [
                    text_number("B", "none", mappings=NOT_SET),
                    text_number("C", "none", thresholds=alert_from(orange=1)),
                    text_number("D", "none", thresholds=alert_from(red=1)),
                ],
            )
        )
    line += TILE_HEIGHT
    panels += [
        chart(
            "Requests by worker",
            "Requests per second for each worker process. 5xx: requests of all workers with a "
            "server error.",
            [
                target(
                    by_worker(
                        f"sum by (worker) (rate(epicstaff_http_requests_total{metric}[5m]))",
                        selector,
                    ),
                    WORKER,
                ),
                target(
                    f"sum(rate(epicstaff_http_requests_total{errors}[5m])) or vector(0)", "5xx", "B"
                ),
            ],
            0,
            line,
            "reqps",
            [by_name("5xx", [fixed_colour(RED)])],
            width=8,
        ),
        chart(
            "In progress by worker",
            "Requests that each worker process works on now. Lines that are near each other "
            "show an equal load.",
            [
                target(
                    by_worker(
                        f"sum by (worker) (epicstaff_http_requests_in_progress{metric})", selector
                    ),
                    WORKER,
                )
            ],
            8,
            line,
            "short",
            defaults={"decimals": 0},
            width=8,
        ),
        chart(
            "Response time p95 by worker",
            "95% of the requests of each worker process in the last 5 minutes got a response "
            "in less time. The maximum value is 10 s.",
            [
                target(
                    by_worker(
                        f"histogram_quantile(0.95, sum by (worker, le) (rate({duration}{metric}[5m])))",
                        selector,
                        "NaN",
                    ),
                    WORKER,
                )
            ],
            16,
            line,
            "s",
            width=8,
        ),
    ]
    return panels, line + CHART_HEIGHT


def column_width(header, properties):
    """A value column wide enough for its whole header and the sort arrow any column gets when
    it is clicked, and for a size in bytes ("94.4 MiB"); the label column takes the rest."""
    in_bytes = {"id": "unit", "value": "bytes"} in properties
    header_width = 8 * len(header) + 52
    return {"id": "custom.width", "value": max(88 if in_bytes else 72, header_width)}


def table(
    title,
    description,
    labels,
    columns,
    column,
    line,
    width,
    height,
    sort_by=None,
    sort_desc=True,
    label_properties=None,
):
    """Values of now side by side, one table row for each value of the labels.

    Args:
        labels: (label, column header) pairs: the label values that name a row.
        columns: (column header, instant query, field properties) triples, one for each value.
        label_properties: Field properties of a label column, by its header (a link).
    """
    refs = [chr(ord("A") + index) for index in range(len(columns))]
    names = [label for label, _ in labels] + [f"Value #{ref}" for ref in refs]
    headers = [header for _, header in labels] + [header for header, _, _ in columns]
    return {
        "type": "table",
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "gridPos": {"x": column, "y": line, "w": width, "h": height},
        "targets": [
            {**target(expr, ref_id=ref, instant=True), "format": "table"}
            for ref, (_, expr, _) in zip(refs, columns, strict=True)
        ],
        "transformations": [
            {"id": "merge", "options": {}},
            {"id": "filterFieldsByName", "options": {"include": {"names": names}}},
            {
                "id": "organize",
                "options": {
                    "indexByName": {name: index for index, name in enumerate(names)},
                    "renameByName": dict(zip(names, headers, strict=True)),
                },
            },
        ],
        "fieldConfig": {
            "defaults": {"decimals": 0, "custom": {"align": "left"}},
            "overrides": [
                *(by_name(header, props) for header, props in (label_properties or {}).items()),
                *(
                    by_name(
                        header,
                        [column_width(header, props or []), *(props or [])],
                    )
                    for header, _, props in columns
                ),
            ],
        },
        "options": {
            "showHeader": True,
            "cellHeight": "sm",
            "sortBy": [{"displayName": sort_by, "desc": sort_desc}] if sort_by else [],
        },
    }


def messaging_rows(selector, line, queue_table=False):
    """A service that reads queues: the messages that wait for it and how fast it takes them."""
    unread = f"epicstaff:messaging_unread{{{selector}}}"
    read_per_minute = f"rate(epicstaff:messaging_read_total{{{selector}}}[5m]) * 60"
    panels = [row("Messaging", line)]
    line += 1
    panels.append(
        tile(
            "Messages",
            "Unread: messages in the queues of the service that it did not take yet. A number "
            "that increases shows that the service is too slow. Read: messages taken per "
            "minute, last 5 minutes.",
            [
                target(f"sum({unread}) or vector(0)", "Unread", "A", True),
                target(f"sum({read_per_minute}) or vector(0)", "Read", "B", True),
            ],
            0,
            line,
            6,
            {"decimals": 0},
            [text_number("B", "suffix: /min", 1)],
        )
    )
    height = TILE_HEIGHT
    if queue_table:
        height = CHART_HEIGHT + 1
        panels.append(
            table(
                "Queues",
                "Each queue of the service and its reader. Unread: messages in the queue now. "
                "Read: messages taken per minute, last 5 minutes. A dash shows that the reader"
                " did not take a message yet. Click a column header to sort.",
                [("queue", "Queue"), ("reader", "Reader")],
                [
                    ("Unread", unread, None),
                    (
                        "Read",
                        read_per_minute,
                        [
                            {"id": "unit", "value": "suffix: /min"},
                            {"id": "decimals", "value": 1},
                            {"id": "mappings", "value": NO_VALUE},
                        ],
                    ),
                ],
                6,
                line,
                18,
                height,
                sort_by="Unread",
            )
        )
    return panels, line + height


def django_jobs_messaging_rows(selector, line):
    return messaging_rows(selector, line, queue_table=True)


def sandbox_worker_rows(selector, line):
    """sandbox_new: the block of its worker container, which runs the code."""
    return service_rows('service="sandbox_worker"', line, processes=False, title="Worker")


def django_http_rows(selector, line):
    return http_rows(selector, line, request_slots=True)


def connection_rows(selector, line):
    """django_app: its database pool and the streams it holds open to clients."""
    metric = f"{{{selector}}}"
    panels = [row("Connections", line)]
    line += 1
    pool = chart(
        "DB pool by worker",
        "Database pool connections that each worker process uses. Waiting: requests of all "
        "workers that wait for a connection. The dashed line is the pool maximum. It shows "
        "when a worker is near it. A worker without requests has no pool yet.",
        [
            target(
                by_worker(
                    f'sum by (worker) (epicstaff_django_db_pool_connections{{{selector}, state="in_use"}})',
                    selector,
                ),
                WORKER,
            ),
            target(
                f"sum(epicstaff_django_db_pool_requests_waiting{metric}) or vector(0)",
                "Waiting",
                "B",
            ),
        ],
        0,
        line,
        "short",
        [by_name("Waiting", [fixed_colour(RED)])],
        {"decimals": 0},
    )
    panels += [
        add_limit_line(pool, f"max(epicstaff_django_db_pool_max_connections{metric})"),
        chart(
            "Open streams by worker",
            "Streams (SSE) that each worker process keeps open to clients now.",
            [
                target(
                    by_worker(f"sum by (worker) (epicstaff_open_streams{metric})", selector), WORKER
                )
            ],
            12,
            line,
            "short",
            defaults={"decimals": 0},
        ),
    ]
    return panels, line + CHART_HEIGHT


def run_rows(
    selector, line, *, title, noun, in_progress, finished, label, endings, duration, kinds=None
):
    """A service whose work is runs that take a while: how many run now, how the runs of the
    time range ended, how long they took, and the same by worker over time.

    Args:
        title: The row's title, and the name of the runs in it (Sessions, Indexing).
        noun: The runs in a sentence ("sessions", "index runs").
        in_progress, finished, duration: The gauge, the counter (without _total) and the
            histogram of the runs.
        label: The label of `finished` that tells how a run ended.
        endings: (name, regex of label values, colour or None, what it means) for each tile.
        kinds: An optional (label, column header) to list the runs by, in a table beside the
            tiles.
    """
    metric = f"{{{selector}}}"
    bucket = f"{duration}_bucket"
    failed = [regex for _, regex, colour, _ in endings if colour == RED]

    def ended(values, window="$__range"):
        return f'sum(increase({finished}_total{{{selector}, {label}=~"{values}"}}[{window}])) or vector(0)'

    overrides = []
    targets = [target(f"sum({in_progress}{metric}) or vector(0)", "Running", "A", True)]
    for index, (name, values, colour, _) in enumerate(endings, start=1):
        ref = chr(ord("A") + index)
        targets.append(target(ended(values), name, ref, True))
        if colour:
            overrides.append(
                text_number(
                    ref, "none", thresholds=alert_from(**{"red" if colour == RED else "orange": 1})
                )
            )
    meanings = " ".join(f"{name}: {meaning}." for name, _, _, meaning in endings)
    panels = [row(title, line)]
    line += 1
    panels += [
        tile(
            title,
            f"Running: {noun} that run now. The other values are {noun} that ended in the time "
            f"range at the top right. {meanings}",
            targets,
            0,
            line,
            12,
            {"decimals": 0},
            overrides,
        ),
        tile(
            "Duration",
            f"50% (p50) and 95% (p95) of the {noun} that ended in the time range at the top right "
            "took less time.",
            [
                target(quantile_of_range(0.5, bucket, selector), "p50", "A", True),
                target(quantile_of_range(0.95, bucket, selector), "p95", "B", True),
            ],
            12,
            line,
            5,
            {"unit": "s", "decimals": 1, "mappings": NO_VALUE},
        ),
    ]
    if kinds:
        kind_label, kind_header = kinds
        panels.append(
            table(
                f"By {kind_header.lower()}",
                f"The same values for each {kind_header.lower()}. Running: runs now. Ended: runs "
                "that ended in the time range at the top right.",
                [(kind_label, kind_header)],
                [
                    ("Running", f"sum by ({kind_label}) ({in_progress}{metric})", None),
                    (
                        "Ended",
                        f"sum by ({kind_label}) (increase({finished}_total{metric}[$__range]))",
                        None,
                    ),
                ],
                17,
                line,
                7,
                TILE_HEIGHT,
            )
        )
    line += TILE_HEIGHT
    panels += [
        chart(
            f"{title} by worker",
            f"The {noun} that each worker process runs now. Failed: {noun} of all workers that "
            "failed in the last minute.",
            [
                target(by_worker(f"sum by (worker) ({in_progress}{metric})", selector), WORKER),
                target(ended("|".join(failed), "1m"), "Failed", "B"),
            ],
            0,
            line,
            "short",
            [by_name("Failed", [fixed_colour(RED)])],
            {"decimals": 0},
        ),
        chart(
            "Duration p95 by worker",
            f"95% of the {noun} of each worker process in the last 5 minutes took less time. A "
            f"gap shows that no {noun} ended.",
            [
                target(
                    by_worker(
                        f"histogram_quantile(0.95, sum by (worker, le) (rate({bucket}{metric}[5m])))",
                        selector,
                        "NaN",
                    ),
                    WORKER,
                )
            ],
            12,
            line,
            "s",
        ),
    ]
    return panels, line + CHART_HEIGHT


def session_rows(selector, line):
    """crew: the flow sessions it runs."""
    return run_rows(
        selector,
        line,
        title="Sessions",
        noun="sessions",
        in_progress="epicstaff_sessions_in_progress",
        finished="epicstaff_sessions_finished",
        label="status",
        endings=[
            ("Ended", "end", None, "ran to the end"),
            ("Failed", "error", RED, "stopped because of an error"),
            ("Stopped", "stop|cancelled", None, "a user stopped or cancelled it"),
            ("Expired", "expired", ORANGE, "ran for more than its time limit"),
        ],
        duration="epicstaff_session_duration_seconds",
    )


def indexing_rows(selector, line):
    """knowledge_new: the index runs of its RAG strategies."""
    return run_rows(
        selector,
        line,
        title="Indexing",
        noun="index runs",
        in_progress="epicstaff_knowledge_indexing_in_progress",
        finished="epicstaff_knowledge_indexing_finished",
        label="outcome",
        endings=[
            ("Ok", "ok", None, "made the index"),
            ("Failed", "error", RED, "stopped because of an error"),
            ("Cancelled", "cancelled", None, "the run was cancelled"),
        ],
        duration="epicstaff_knowledge_indexing_duration_seconds",
        kinds=("strategy", "Strategy"),
    )


def llm_rows(selector, line):
    """agent: the calls it makes to LLM providers."""
    metric = f"{{{selector}}}"
    calls = f"sum by (provider) (increase(epicstaff_llm_calls_total{metric}[$__range]))"
    errors = f'sum by (provider) (increase(epicstaff_llm_calls_total{{{selector}, outcome="error"}}[$__range]))'
    attempts = f"sum by (provider) (increase(epicstaff_llm_call_attempts_total{metric}[$__range]))"
    bucket = "epicstaff_llm_call_duration_seconds_bucket"

    def provider_quantile(quantile):
        return f"histogram_quantile({quantile}, sum by (provider, le) (increase({bucket}{metric}[$__range])))"

    seconds = [
        {"id": "unit", "value": "s"},
        {"id": "decimals", "value": 1},
        {"id": "mappings", "value": NO_VALUE},
    ]
    panels = [row("LLM", line)]
    line += 1
    panels.append(
        table(
            "LLM by provider",
            "LLM calls of each provider in the time range at the top right. Errors: calls that"
            " failed after all retries, as a percentage. Retries: extra requests, as a "
            "percentage of calls. p50 and p95: 50% and 95% of calls got the start of the "
            "answer in less time. Retries and their wait time are included.",
            [("provider", "Provider")],
            [
                ("Calls", calls, None),
                (
                    "Errors",
                    f"({errors} or {calls} * 0) / ({calls} > 0)",
                    [
                        {"id": "unit", "value": "percentunit"},
                        {"id": "decimals", "value": 1},
                        {"id": "thresholds", "value": alert_from(orange=0.001, red=0.05)},
                        {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                    ],
                ),
                (
                    "Retries",
                    f"({attempts} - {calls}) / ({calls} > 0)",
                    [{"id": "unit", "value": "percentunit"}, {"id": "decimals", "value": 1}],
                ),
                ("p50", provider_quantile(0.5), seconds),
                ("p95", provider_quantile(0.95), seconds),
            ],
            0,
            line,
            14,
            TILE_HEIGHT + 2,
            sort_by="Calls",
        )
    )
    line += TILE_HEIGHT + 2
    panels += [
        chart(
            "LLM calls by worker",
            "LLM calls that each worker process completes per minute. Failed: calls of all "
            "workers that failed after all retries.",
            [
                target(
                    by_worker(
                        f"sum by (worker) (rate(epicstaff_llm_calls_total{metric}[5m])) * 60",
                        selector,
                    ),
                    WORKER,
                ),
                target(
                    f'sum(rate(epicstaff_llm_calls_total{{{selector}, outcome="error"}}[5m])) * 60 or vector(0)',
                    "Failed",
                    "B",
                ),
            ],
            0,
            line,
            "short",
            [by_name("Failed", [fixed_colour(RED)])],
        ),
        chart(
            "LLM call duration p95 by worker",
            "95% of the LLM calls of each worker process in the last 5 minutes got the start "
            "of the answer in less time.",
            [
                target(
                    by_worker(
                        f"histogram_quantile(0.95, sum by (worker, le) (rate({bucket}{metric}[5m])))",
                        selector,
                        "NaN",
                    ),
                    WORKER,
                )
            ],
            12,
            line,
            "s",
        ),
    ]
    return panels, line + CHART_HEIGHT


def execution_rows(selector, line):
    """sandbox_new: the executions of user code it queues and its worker runs."""
    metric = f"{{{selector}}}"
    wait = "epicstaff_sandbox_queue_wait_seconds_bucket"
    run = "epicstaff_sandbox_execution_duration_seconds_bucket"

    def ended(outcome):
        return f'sum(increase(epicstaff_sandbox_executions_finished_total{{{selector}, outcome="{outcome}"}}[$__range])) or vector(0)'

    panels = [row("Executions", line)]
    line += 1
    panels += [
        tile(
            "Executions",
            "Queued: executions that wait for a worker slot. Venv: executions that wait for "
            "their virtual environment. Running: executions that the worker runs now. Slots: "
            "run slots that the worker guarantees. The worker can run more when it has "
            "resources.",
            [
                target(
                    f"sum(epicstaff_sandbox_executions_queued{metric}) or vector(0)",
                    "Queued",
                    "A",
                    True,
                ),
                target(
                    f"sum(epicstaff_sandbox_executions_held{metric}) or vector(0)",
                    "Venv",
                    "B",
                    True,
                ),
                target(
                    f"sum(epicstaff_sandbox_executions_running{metric}) or vector(0)",
                    "Running",
                    "C",
                    True,
                ),
                target(
                    f"max(epicstaff_sandbox_worker_guaranteed_slots{metric}) or vector(-1)",
                    "Slots",
                    "D",
                    True,
                ),
            ],
            0,
            line,
            8,
            {"decimals": 0},
            [text_number("D", "none", mappings=NOT_SET)],
        ),
        tile(
            "Finished",
            "Executions that ended in the time range at the top right. Ok: the code ran to the"
            " end. Error: the code failed. Timed out: the code ran for more than its time "
            "limit. Failed: the sandbox stopped it (venv, lost worker, queue timeout). "
            "Refused: submissions that got 503 because the sandbox was full.",
            [
                target(ended("ok"), "Ok", "A", True),
                target(ended("error"), "Error", "B", True),
                target(ended("timed_out"), "Timed out", "C", True),
                target(ended("failed"), "Failed", "D", True),
                target(
                    f"sum(increase(epicstaff_sandbox_refusals_total{metric}[$__range])) or vector(0)",
                    "Refused",
                    "E",
                    True,
                ),
            ],
            8,
            line,
            9,
            {"decimals": 0},
            [
                text_number("C", "none", thresholds=alert_from(orange=1)),
                text_number("D", "none", thresholds=alert_from(red=1)),
                text_number("E", "none", thresholds=alert_from(orange=1)),
            ],
        ),
        tile(
            "Duration",
            "Wait: the time that an execution waited in the queue. Run: the time from the "
            "start on the worker to the result. 50% (p50) and 95% (p95) of executions in the "
            "time range at the top right took less time.",
            [
                target(quantile_of_range(0.5, wait, selector), "Wait p50", "A", True),
                target(quantile_of_range(0.95, wait, selector), "Wait p95", "B", True),
                target(quantile_of_range(0.5, run, selector), "Run p50", "C", True),
                target(quantile_of_range(0.95, run, selector), "Run p95", "D", True),
            ],
            17,
            line,
            7,
            {"unit": "s", "decimals": 1, "mappings": NO_VALUE},
        ),
    ]
    line += TILE_HEIGHT
    panels += [
        chart(
            "Executions by worker",
            "Executions that wait in the queue and that run now, for each worker process of "
            "the manager.",
            [
                target(
                    by_worker(
                        f"sum by (worker) (epicstaff_sandbox_executions_running{metric})", selector
                    ),
                    "Running {{worker}}",
                ),
                target(
                    by_worker(
                        f"sum by (worker) (epicstaff_sandbox_executions_queued{metric})", selector
                    ),
                    "Queued {{worker}}",
                    "B",
                ),
            ],
            0,
            line,
            "short",
            defaults={"decimals": 0},
        ),
        chart(
            "Queue wait p95 by worker",
            "95% of the executions that each manager worker process gave out in the last 5 "
            "minutes waited less time in the queue.",
            [
                target(
                    by_worker(
                        f"histogram_quantile(0.95, sum by (worker, le) (rate({wait}{metric}[5m])))",
                        selector,
                        "NaN",
                    ),
                    WORKER,
                )
            ],
            12,
            line,
            "s",
        ),
    ]
    return panels, line + CHART_HEIGHT


def stream_rows(selector, line):
    """chat, realtime: the streams they hold open to clients."""
    metric = f"{{{selector}}}"
    panels = [row("Streams", line)]
    line += 1
    panels.append(
        tile(
            "Streams",
            "Streams (SSE or WebSocket) that are open to clients now, for all workers.",
            [target(f"sum(epicstaff_open_streams{metric}) or vector(0)", "Open", "A", True)],
            0,
            line,
            4,
            {"decimals": 0},
        )
    )
    line += TILE_HEIGHT
    panels.append(
        chart(
            "Open streams by worker",
            "Streams that each worker process keeps open to clients now.",
            [
                target(
                    by_worker(f"sum by (worker) (epicstaff_open_streams{metric})", selector), WORKER
                )
            ],
            0,
            line,
            "short",
            defaults={"decimals": 0},
        )
    )
    return panels, line + CHART_HEIGHT


def number_row(title, description, values, line, width):
    """A third-party container's own figures: one row with one tile of numbers."""
    targets = []
    overrides = []
    for index, (name, expr, properties) in enumerate(values):
        ref = chr(ord("A") + index)
        targets.append(target(expr, name, ref, True))
        if properties:
            overrides.append(by_ref(ref, properties))
    return [
        row(title, line),
        tile(title, description, targets, 0, line + 1, width, {"decimals": 0}, overrides),
    ], line + 1 + TILE_HEIGHT


def unit(name, decimals=0, thresholds=None, mappings=None):
    """Field properties of one number; decimals None lets Grafana choose them for the value."""
    properties = [{"id": "unit", "value": name}, {"id": "decimals", "value": decimals}]
    if thresholds:
        properties.append({"id": "thresholds", "value": thresholds})
    if mappings:
        properties.append({"id": "mappings", "value": mappings})
    return properties


def database_rows(selector, line):
    """crewdb, chatdb: the PostgreSQL server."""
    metric = f"{{{selector}}}"
    return number_row(
        "Database",
        "Connections: open connections to the server, for all databases. Max: max_connections."
        " The server refuses more connections. Used: Connections as a percentage of Max. Size:"
        " the disk space of the database. Transactions: per second, last 5 minutes. Rollbacks:"
        " rolled back transactions, as a percentage. Locks waiting: lock requests that wait "
        "for a different session.",
        [
            ("Connections", f"max(pg_connections{metric})", None),
            ("Max", f"max(pg_max_connections{metric})", None),
            (
                "Used",
                f"max(pg_connections{metric}) / max(pg_max_connections{metric})",
                unit("percentunit", 0, SHARE),
            ),
            ("Size", f"max(pg_database_size_bytes{metric})", unit("bytes", None)),
            (
                "Transactions",
                f"sum(rate(pg_transactions_total{metric}[5m]))",
                unit("suffix: /s", 1),
            ),
            (
                "Rollbacks",
                f'sum(rate(pg_transactions_total{{{selector}, outcome="rolled_back"}}[5m])) / (sum(rate(pg_transactions_total{metric}[5m])) > 0) or vector(0)',
                unit("percentunit", 1),
            ),
            (
                "Locks waiting",
                f"max(pg_locks_waiting{metric})",
                unit("none", 0, alert_from(orange=1)),
            ),
        ],
        line,
        22,
    )


def redis_rows(selector, line):
    """redis: the Redis server."""
    metric = f"{{{selector}}}"
    return number_row(
        "Redis",
        "Clients: connections now. Commands: commands per second, last 5 minutes. Hits: key "
        "reads that found the key, as a percentage. Keys: keys in all databases. Maxmemory: "
        "memory in use as a percentage of maxmemory. Above maxmemory, Redis removes keys. "
        "Evicted: keys that Redis removed in the time range at the top right.",
        [
            ("Clients", f"max(redis_connected_clients{metric})", None),
            (
                "Commands",
                f"sum(rate(redis_commands_processed_total{metric}[5m]))",
                unit("suffix: /s", 1),
            ),
            (
                "Hits",
                f"sum(rate(redis_keyspace_hits_total{metric}[5m])) / (sum(rate(redis_keyspace_hits_total{metric}[5m])) + sum(rate(redis_keyspace_misses_total{metric}[5m])) > 0)",
                unit("percentunit", 1, mappings=NO_VALUE),
            ),
            ("Keys", f"sum(redis_db_keys{metric})", None),
            (
                "Maxmemory",
                f"max(redis_memory_used_bytes{metric}) / max(redis_memory_max_bytes{metric} > 0)",
                unit("percentunit", 0, SHARE, NO_VALUE),
            ),
            (
                "Evicted",
                f"sum(increase(redis_evicted_keys_total{metric}[$__range])) or vector(0)",
                unit("none", 0, alert_from(orange=1)),
            ),
        ],
        line,
        18,
    )


# elasticsearch_cluster_health_status as one number: 2 green, 1 yellow, 0 red.
CLUSTER_STATUS = [
    {
        "type": "value",
        "options": {
            "2": {"text": "Green", "color": GREEN, "index": 0},
            "1": {"text": "Yellow", "color": ORANGE, "index": 1},
            "0": {"text": "Red", "color": RED, "index": 2},
        },
    }
]


def opensearch_rows(selector, line):
    """opensearch: the OpenSearch cluster of the audit trail."""
    metric = f"{{{selector}}}"
    return number_row(
        "OpenSearch",
        "Status: the health of the cluster. Yellow is usual on one node, because replica "
        "shards have no second node. Unassigned: shards without a node. Heap: the JVM heap in "
        "use, as a percentage. Disk free: free space on the data disk. Documents and Store: "
        "the contents of the indices.",
        [
            (
                "Status",
                f'max(elasticsearch_cluster_health_status{{{selector}, color="green"}}) * 2 + max(elasticsearch_cluster_health_status{{{selector}, color="yellow"}})',
                [{"id": "mappings", "value": CLUSTER_STATUS}],
            ),
            ("Unassigned", f"max(elasticsearch_cluster_health_unassigned_shards{metric})", None),
            (
                "Heap",
                f'sum(elasticsearch_jvm_memory_used_bytes{{{selector}, area="heap"}}) / sum(elasticsearch_jvm_memory_max_bytes{{{selector}, area="heap"}})',
                unit("percentunit", 0, SHARE),
            ),
            (
                "Disk free",
                f"min(elasticsearch_filesystem_data_available_bytes{metric})",
                unit("bytes", None),
            ),
            ("Documents", f"sum(elasticsearch_indices_docs{metric})", unit("short", None)),
            ("Store", f"sum(elasticsearch_indices_store_size_bytes{metric})", unit("bytes", None)),
        ],
        line,
        20,
    )


def storage_rows(selector, line):
    """storage: RustFS, the object store. It sends its metrics itself, without a service label."""
    return number_row(
        "Storage",
        "Stored and Objects: the contents of the buckets. Buckets: the number of buckets. Disk"
        " free: free space on the RustFS disk. Requests: S3 requests per second, last 5 "
        "minutes.",
        [
            ("Stored", "sum(rustfs_bucket_usage_usage_bytes)", unit("bytes", None)),
            ("Objects", "sum(rustfs_bucket_usage_objects_total)", unit("short", None)),
            ("Buckets", "max(rustfs_cluster_buckets_total)", None),
            ("Disk free", "max(rustfs_cluster_capacity_free_bytes)", unit("bytes", None)),
            ("Requests", "sum(rate(rustfs_api_requests_total[5m])) or vector(0)", unit("reqps", 2)),
        ],
        line,
        16,
    )


Rows = Callable[[str, int], tuple[list[dict], int]]
# Compose service -> (dashboard title, the rows after the Service row: HTTP, then its own work).
SERVICES: dict[str, tuple[str, list[Rows]]] = {
    "django_app": ("Django App", [django_http_rows, connection_rows]),
    "django_jobs": ("Django Jobs", [django_jobs_messaging_rows]),
    "crew": ("Crew", [session_rows]),
    "agent": ("Agent", [messaging_rows, llm_rows]),
    "sandbox_new": ("Sandbox", [http_rows, execution_rows, sandbox_worker_rows]),
    "knowledge_new": ("Knowledge", [http_rows, indexing_rows]),
    "chat": ("Chat", [http_rows, stream_rows]),
    "realtime": ("Realtime", [http_rows, stream_rows]),
    "manager": ("Manager", []),
    "webhook": ("Webhook", [http_rows]),
    "auditor": ("Auditor", [http_rows]),
    "crewdb": ("Crew DB", [database_rows]),
    "chatdb": ("Chat DB", [database_rows]),
    "redis": ("Redis", [redis_rows]),
    "opensearch": ("OpenSearch", [opensearch_rows]),
    "epicstaff-nginx": ("Nginx", []),
    "frontend": ("Frontend", []),
    "storage": ("Storage", [storage_rows]),
}
# Shown as the whole container, without worker processes. The third-party containers:
# Prometheus scrapes their exporter or nothing, not their processes. django_jobs: its background
# commands are forked children with no port, and only its monitoring child is scraped, so its
# process metrics would show that child alone.
CONTAINER_ONLY = {
    "django_jobs",
    "crewdb",
    "chatdb",
    "redis",
    "opensearch",
    "epicstaff-nginx",
    "frontend",
    "storage",
}


# Containers whose dashboard is not named after them alone.
BADGE_CONTAINERS = {"sandbox_new": "sandbox_new + sandbox_worker"}
BADGE_HEIGHT = 2


def name_badge(service, title):
    """A strip with the dashboard's name and its container over the first row: some
    dashboards look alike, and the name is otherwise only in the page path."""
    containers = BADGE_CONTAINERS.get(service, service)
    return {
        "type": "text",
        "title": "",
        "description": "The name of the service and of its compose container.",
        "gridPos": {"x": 0, "y": 0, "w": 24, "h": BADGE_HEIGHT},
        "options": {"mode": "markdown", "content": f"### {title} &nbsp; `{containers}`"},
    }


def dashboard(service: str, title: str, own_rows: list[Rows]) -> dict:
    selector = f'service="{service}"'
    panels, line = service_rows(selector, BADGE_HEIGHT, processes=service not in CONTAINER_ONLY)
    panels.insert(0, name_badge(service, title))
    for rows in own_rows:
        more, line = rows(selector, line)
        panels += more
    for panel_id, panel in enumerate(panels, start=1):
        panel["id"] = panel_id
    return {
        "uid": f"epicstaff-{service}",
        "title": title,
        "tags": ["epicstaff", "epicstaff-service"],
        "timezone": "browser",
        "schemaVersion": 41,
        "editable": False,
        "graphTooltip": 1,
        "refresh": "30s",
        "time": {"from": "now-1h", "to": "now"},
        "links": [
            {
                "type": "link",
                "title": "EpicStaff overview",
                "url": "/d/epicstaff-overview",
                "icon": "dashboard",
                "keepTime": True,
                "targetBlank": False,
                "asDropdown": False,
                "includeVars": False,
                "tags": [],
            },
            # The other services, in a menu: every service dashboard carries the tag.
            {
                "type": "dashboards",
                "title": "Services",
                "tags": ["epicstaff-service"],
                "asDropdown": True,
                "includeVars": False,
                "keepTime": True,
                "targetBlank": False,
                "icon": "external link",
            },
        ],
        "templating": {"list": []},
        "panels": panels,
    }


OVERVIEW = OUTPUT.parent / "overview.json"
# A click on a service in a table opens its dashboard.
TO_DASHBOARD = [
    {"id": "links", "value": [{"title": "Service dashboard", "url": "/d/epicstaff-${__value.raw}"}]}
]
UP_DOWN = [
    {
        "type": "value",
        "options": {
            "1": {"text": "up", "color": GREEN, "index": 0},
            "0": {"text": "down", "color": RED, "index": 1},
        },
    }
]
COLOUR_TEXT = {"id": "custom.cellOptions", "value": {"type": "color-text"}}


def machine_row(line):
    """The machine and the stack on it, as numbers of now."""
    committed = (
        "(sum(epicstaff:container_memory_limit_bytes) + sum(epicstaff:monitoring_container_memory_limit_bytes))"
        " / scalar(epicstaff:machine_memory_bytes)"
    )
    up = "(count(epicstaff:container_up == {0}) or vector(0)) + (count(epicstaff:monitoring_container_up == {0}) or vector(0))"
    panels = [row("Machine", line)]
    line += 1
    panels += [
        tile(
            "Machine",
            "The CPU cores and the memory of the machine. Prometheus reads them from the "
            "kernel when it starts. On the CPU chart, 100% is one core.",
            [
                target("epicstaff:machine_cpu_cores", "Cores", "A", True),
                target("epicstaff:machine_memory_bytes", "Memory", "B", True),
            ],
            0,
            line,
            4,
            {"decimals": 0},
            [text_number("B", "bytes", 1)],
        ),
        tile(
            "Containers",
            "Up: product and monitoring containers that answer. Down: containers that do not "
            "answer. Containers of disabled features are not counted.",
            [target(up.format(1), "Up", "A", True), target(up.format(0), "Down", "B", True)],
            4,
            line,
            4,
            {"decimals": 0},
            [text_number("B", "none", thresholds=alert_from(red=1))],
        ),
        tile(
            "Memory",
            "Available: memory that the machine can give to new work. Kernel cache that the "
            "kernel can release is included. Other programs on the machine are included too. "
            "Committed: the memory limits of all containers, as a percentage of machine "
            "memory. Above 100%, the containers can ask for more memory than the machine has.",
            [
                target("epicstaff:machine_memory_available_bytes", "Available", "A", True),
                target(committed, "Committed", "B", True),
            ],
            8,
            line,
            5,
            {"unit": "bytes", "decimals": 1},
            [
                text_number(
                    "B",
                    "percentunit",
                    0,
                    thresholds={
                        "mode": "absolute",
                        "steps": [
                            {"color": GREEN, "value": None},
                            {"color": ORANGE, "value": 0.8},
                            {"color": RED, "value": 1},
                        ],
                    },
                )
            ],
        ),
        tile(
            "Disk",
            "The disk that Docker uses for data: databases, files, search index and metrics. "
            "Free: free space. Used: space in use, as a percentage. When the disk is full, the"
            " databases cannot write.",
            [
                target("epicstaff:machine_disk_free_bytes", "Free", "A", True),
                target(
                    "1 - epicstaff:machine_disk_free_bytes / epicstaff:machine_disk_size_bytes",
                    "Used",
                    "B",
                    True,
                ),
            ],
            13,
            line,
            5,
            {"unit": "bytes", "decimals": 1},
            [text_number("B", "percentunit", 0, thresholds=SHARE)],
        ),
        tile(
            "Prometheus",
            "Storage: the disk space of the metrics (blocks and write-ahead log). Series: the "
            "series in the memory of Prometheus. More series use more memory.",
            [
                target(
                    'sum(prometheus_tsdb_storage_blocks_bytes{service="prometheus"}) + sum(prometheus_tsdb_wal_storage_size_bytes{service="prometheus"})',
                    "Storage",
                    "A",
                    True,
                ),
                target(
                    'sum(prometheus_tsdb_head_series{service="prometheus"})', "Series", "B", True
                ),
            ],
            18,
            line,
            5,
            {"unit": "bytes", "decimals": 1},
            [text_number("B", "short", None)],
        ),
    ]
    return panels, line + TILE_HEIGHT


def usage_row(line):
    panels = [row("Usage", line)]
    line += 1
    panels += [
        chart(
            "CPU",
            "CPU of all containers (Full) and of its two parts. 100% is one core. More than "
            "one busy core gives more than 100%. EpicStaff: product containers. Monitoring: "
            "Prometheus, Grafana and the exporters, without the SQL exporters. Max: the "
            "highest value in the time range at the top right.",
            [
                target(
                    "sum(epicstaff:container_cpu_cores) + epicstaff:monitoring_cpu_cores", "Full"
                ),
                target("sum(epicstaff:container_cpu_cores)", "EpicStaff", "B"),
                target("epicstaff:monitoring_cpu_cores", "Monitoring", "C"),
            ],
            0,
            line,
            "percentunit",
        ),
        chart(
            "Memory",
            "Memory of all containers (Full) and of its two parts. EpicStaff: product "
            "containers, with file cache. Monitoring: Prometheus, Grafana and the exporters, "
            "without the SQL exporters. For them, it is the memory of the main process, which "
            "is less than Docker shows. Max: the highest value in the time range at the top "
            "right.",
            [
                target(
                    "sum(epicstaff:container_memory_bytes) + epicstaff:monitoring_memory_bytes",
                    "Full",
                ),
                target("sum(epicstaff:container_memory_bytes)", "EpicStaff", "B"),
                target("epicstaff:monitoring_memory_bytes", "Monitoring", "C"),
            ],
            12,
            line,
            "bytes",
        ),
    ]
    return panels, line + CHART_HEIGHT


def activity_row(line):
    panels = [row("Activity", line)]
    line += 1
    panels += [
        chart(
            "HTTP",
            "Requests per second for all services. 5xx: requests with a server error.",
            [
                target("sum(rate(epicstaff_http_requests_total[5m])) or vector(0)", "Requests"),
                target(
                    'sum(rate(epicstaff_http_requests_total{status_code=~"5.."}[5m])) or vector(0)',
                    "5xx",
                    "B",
                ),
            ],
            0,
            line,
            "reqps",
            [by_name("5xx", [fixed_colour(RED)])],
        ),
        chart(
            "Messaging",
            "Messages in all queues between the services. Read: messages that the readers took"
            " per minute. Unread: messages that wait for a reader now. An Unread line that "
            "increases shows a reader that is too slow.",
            [
                target("sum(increase(epicstaff:messaging_read_total[1m])) or vector(0)", "Read"),
                target("sum(epicstaff:messaging_unread) or vector(0)", "Unread", "B"),
            ],
            12,
            line,
            "short",
            defaults={"decimals": 0},
        ),
    ]
    line += CHART_HEIGHT
    panels += [
        chart(
            "Flows",
            "Running: flow sessions that run now. Failed: sessions that ended with an error in"
            " the last minute.",
            [
                target("sum(epicstaff_sessions_in_progress) or vector(0)", "Running"),
                target(
                    'sum(increase(epicstaff_sessions_finished_total{status="error"}[1m])) or vector(0)',
                    "Failed",
                    "B",
                ),
            ],
            0,
            line,
            "short",
            [by_name("Failed", [fixed_colour(RED)])],
            {"decimals": 0},
        ),
        chart(
            "Code executions",
            "User code runs in the sandbox. Queued: runs that wait for a virtual environment "
            "or for a free worker slot. Running: runs that a worker does now.",
            [
                target(
                    "sum(epicstaff_sandbox_executions_queued) + sum(epicstaff_sandbox_executions_held) or vector(0)",
                    "Queued",
                ),
                target("sum(epicstaff_sandbox_executions_running) or vector(0)", "Running", "B"),
            ],
            12,
            line,
            "short",
            defaults={"decimals": 0},
        ),
    ]
    return panels, line + CHART_HEIGHT


def databases_row(line):
    """The PostgreSQL servers, and the database pools the services keep to them."""
    rate = "sum by (service) (rate(pg_transactions_total[5m]))"
    panels = [row("Databases", line)]
    line += 1
    panels += [
        table(
            "Databases",
            "Each PostgreSQL server. Connections: open connections for all clients. Max: "
            "max_connections. The server refuses more connections. Used: Connections as a "
            "percentage of Max. Size: the disk space of the database. Transactions: per "
            "second, last 5 minutes. Rollbacks: rolled back transactions, as a percentage. "
            "Locks waiting: lock requests that wait for a different session. Click a database "
            "to open its dashboard.",
            [("service", "Database")],
            [
                ("Connections", "max by (service) (pg_connections)", None),
                ("Max", "max by (service) (pg_max_connections)", None),
                (
                    "Used",
                    "max by (service) (pg_connections) / max by (service) (pg_max_connections)",
                    [*unit("percentunit", 0, SHARE), COLOUR_TEXT],
                ),
                ("Size", "max by (service) (pg_database_size_bytes)", unit("bytes", None)),
                ("Transactions", rate, unit("suffix: /s", 1)),
                (
                    "Rollbacks",
                    f'sum by (service) (rate(pg_transactions_total{{outcome="rolled_back"}}[5m])) / ({rate} > 0)',
                    unit("percentunit", 1, mappings=NO_VALUE),
                ),
                (
                    "Locks waiting",
                    "max by (service) (pg_locks_waiting)",
                    [*unit("none", 0, alert_from(orange=1)), COLOUR_TEXT],
                ),
            ],
            0,
            line,
            16,
            5,
            label_properties={"Database": TO_DASHBOARD},
        ),
        table(
            "DB pools",
            "The database pool of each service, for all its worker processes. In use: "
            "connections that serve requests now. Max: the pool maximum. Waiting: requests "
            "that wait for a connection. A full pool with free database connections makes the "
            "service slow. Only django_app has a pool now.",
            [("service", "Service")],
            [
                (
                    "In use",
                    'sum by (service) (epicstaff_django_db_pool_connections{state="in_use"})',
                    None,
                ),
                ("Max", "sum by (service) (epicstaff_django_db_pool_max_connections)", None),
                (
                    "Waiting",
                    "sum by (service) (epicstaff_django_db_pool_requests_waiting)",
                    [*unit("none", 0, alert_from(orange=1)), COLOUR_TEXT],
                ),
            ],
            16,
            line,
            8,
            5,
            label_properties={"Service": TO_DASHBOARD},
        ),
    ]
    return panels, line + 5


def containers_table(title, description, rules, column, width, height, line):
    """One container in each row: its state, memory, CPU and restarts."""
    restarts = f"max by (service) (resets(epicstaff:{rules}container_uptime_seconds[$__range]))"

    def kept(expr):
        # A container whose value is missing keeps its row, with NaN shown as -.
        return f"{expr} or max by (service) (epicstaff:{rules}container_up) * NaN"

    dash = [{"id": "mappings", "value": NO_VALUE}]
    return table(
        title,
        description,
        [("service", "Service")],
        [
            (
                "State",
                f"max by (service) (epicstaff:{rules}container_up)",
                [{"id": "mappings", "value": UP_DOWN}, COLOUR_TEXT],
            ),
            (
                "CPU",
                kept(f"max by (service) (epicstaff:{rules}container_cpu_cores)"),
                [*unit("percentunit", 1), *dash],
            ),
            (
                "Memory",
                f"max by (service) (epicstaff:{rules}container_memory_bytes) / on (service) max by (service) (epicstaff:{rules}container_memory_limit_bytes)",
                [*unit("percentunit", 0, SHARE), COLOUR_TEXT],
            ),
            (
                "Used",
                kept(f"max by (service) (epicstaff:{rules}container_memory_bytes)"),
                [*unit("bytes", None), *dash],
            ),
            (
                "Limit",
                kept(f"max by (service) (epicstaff:{rules}container_memory_limit_bytes)"),
                [*unit("bytes", None), *dash],
            ),
            (
                "Restarts",
                kept(restarts),
                [*unit("none", 0, alert_from(orange=1, red=3)), COLOUR_TEXT, *dash],
            ),
            (
                "Last restart",
                (
                    f"max by (service) (epicstaff:{rules}container_start_time_seconds) * 1000"
                    f" and on (service) ({restarts} > 0)"
                    f" or max by (service) (epicstaff:{rules}container_start_time_seconds) * 0 + -1"
                    f" or max by (service) (epicstaff:{rules}container_up) * NaN"
                ),
                [
                    {"id": "unit", "value": "time:DD.MM HH:mm"},
                    {
                        "id": "mappings",
                        "value": [
                            {"type": "value", "options": {"-1": {"text": "-", "index": 0}}},
                            *NO_VALUE,
                        ],
                    },
                ],
            ),
        ],
        column,
        line,
        width,
        height,
        sort_by="Service",
        sort_desc=False,
    )


def containers_row(line):
    panels = [row("Containers", line)]
    line += 1
    common = (
        "State: up when the container answers. CPU: 100% is one core. Memory: memory in use as "
        "a percentage of the container limit. Used and Limit: the same values in bytes. "
        "Restarts: restarts in the time range at the top right. Last restart: the time of the "
        "last restart in that range. The first start is not a restart. Click a column header "
        "to sort."
    )
    panels += [
        containers_table(
            "EpicStaff",
            "Product containers. " + common + " Click a service to open its dashboard.",
            "",
            0,
            24,
            21,
            line,
        ),
        # Under the first one, full width too: their columns, each wide enough for its header,
        # leave no room for the service names in half a row.
        containers_table(
            "Monitoring",
            "Prometheus, Grafana and the metrics exporters. CPU and memory are for the main "
            "process. These values are less than Docker shows. Limit is the mem_limit from the "
            "compose file. " + common,
            "monitoring_",
            0,
            24,
            10,
            line + 21,
        ),
    ]
    panels[1]["fieldConfig"]["overrides"].insert(0, by_name("Service", TO_DASHBOARD))
    return panels, line + 21 + 10


def overview() -> dict:
    """The home dashboard: the machine, the usage and the activity of the whole stack."""
    panels = []
    line = 0
    for rows in (machine_row, usage_row, activity_row, databases_row, containers_row):
        more, line = rows(line)
        panels += more
    for panel_id, panel in enumerate(panels, start=1):
        panel["id"] = panel_id
    return {
        "uid": "epicstaff-overview",
        "title": "EpicStaff overview",
        "tags": ["epicstaff"],
        "timezone": "browser",
        "schemaVersion": 41,
        "editable": False,
        "graphTooltip": 1,
        "refresh": "30s",
        "time": {"from": "now-1h", "to": "now"},
        "links": [
            {
                "type": "dashboards",
                "title": "Services",
                "tags": ["epicstaff-service"],
                "asDropdown": True,
                "includeVars": False,
                "keepTime": True,
                "targetBlank": False,
                "icon": "external link",
            }
        ],
        "templating": {"list": []},
        "panels": panels,
    }


def rendered() -> dict[Path, str]:
    dashboards = {
        OUTPUT / f"{service}.json": dashboard(service, title, rows)
        for service, (title, rows) in SERVICES.items()
    }
    dashboards[OVERVIEW] = overview()
    return {
        path: json.dumps(content, indent=2, ensure_ascii=False) + "\n"
        for path, content in dashboards.items()
    }


def main() -> int:
    files = rendered()
    if "--check" in sys.argv[1:]:
        stale = [
            path
            for path, text in files.items()
            if not path.is_file() or path.read_text(encoding="utf-8") != text
        ]
        unknown = sorted(set(OUTPUT.glob("*.json")) - set(files))
        for path in stale:
            print(
                f"FAIL - {path.name} is out of date: run python3 src/monitoring/grafana/build_service_dashboards.py"
            )
        for path in unknown:
            print(
                f"FAIL - {path.name} is not written by this script: add the service to SERVICES or remove the file"
            )
        if stale or unknown:
            return 1
        print(f"ok - {len(files)} dashboards are up to date")
        return 0
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
        print("written", path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
