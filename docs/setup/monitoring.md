# Monitoring (Prometheus and Grafana)

Monitoring is off by default. When it is on, these containers run too:

- `prometheus` collects the metrics every 15 seconds and keeps them for `PROMETHEUS_RETENTION`
  (15 days by default). It publishes no port.
- `grafana` shows them. It publishes `GRAFANA_PORT` (3000 by default).
- `crewdb_exporter` and `redis_exporter` read the state of the main database and of Redis for
  Prometheus. `chatdb_exporter` does it for the Conversations database, and `opensearch_exporter`
  for the search index of the audit trails. They publish no port.
- `node_exporter` reads the memory available on the machine and the free space of the disk
  Docker keeps its data on. It publishes no port.

## Turn it on

In the setup wizard, answer yes to **Monitoring**:

```bash
python scripts/envtool.py --setup --dev   # local
python scripts/envtool.py --setup         # production
```

With an existing `src/.env`, choose to change features. When monitoring goes on, the wizard
shows the Grafana user and password: press Enter to keep each, or type another. The user is
`admin` by default. The password is `grafana_password` locally and a generated one in
production. At the end the wizard prints the Grafana address and the sign-in.

Or by hand: add `monitoring` to `COMPOSE_PROFILES` in `src/.env`. That one profile turns all
of monitoring on:

```
COMPOSE_PROFILES=<what is already there>,monitoring
```

Grafana also needs `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD` (8 or more letters,
digits and `. _ @ + = ! % ^ * , : -`). A `src/.env` older than these settings lacks them: run
`python scripts/envtool.py --update` (`--dev` for development defaults) to append them.

With the profile, compose starts Prometheus, Grafana and every exporter, and RustFS sends its
metrics. The exporters of `chatdb` and OpenSearch run even while chat or the auditor is off;
Prometheus then does not scrape them. Remove `monitoring` from `COMPOSE_PROFILES` to turn
monitoring off.

Then start the stack:

```bash
cd src
docker compose -f docker-compose.yaml --env-file ./.env up -d
```

## Open Grafana

Open `http://<host>:<GRAFANA_PORT>` and sign in with `GRAFANA_ADMIN_USER` and
`GRAFANA_ADMIN_PASSWORD` from `src/.env`. Grafana reads them only on its first start, when the
`grafana_data` volume is new: a later change in `src/.env` does not change the sign-in. To change
the password of a Grafana that already ran, change it in Grafana itself, or run:

```bash
cd src
docker compose exec grafana grafana cli admin reset-admin-password <password>
```

Grafana is not behind `epicstaff-nginx`, so its port has no TLS: the password travels in clear
text. Open the port only to a trusted network or a VPN, or put your own TLS proxy in front of
it. It is a separate port on purpose: Grafana signs users in with a cookie, and on the EpicStaff
host only Django may read or set a cookie.

## The EpicStaff overview dashboard

Grafana opens on **EpicStaff overview**: the whole installation on one page, in two parts: the
EpicStaff containers and the monitoring containers (Prometheus, Grafana and the metrics
exporters). Each service has a dashboard of its own for the details.

The dashboard has five rows: Machine, Usage, Activity, Databases and Containers. It is written
by `src/monitoring/grafana/build_service_dashboards.py`, with the same panels, colours and units
as the service dashboards.

**Machine** has five tiles:

| Tile | What it shows |
|---|---|
| Machine | The CPU cores (16 cores are 1600% on the CPU chart) and the memory of the machine, read from the kernel (`/proc/cpuinfo`, `/proc/meminfo`) when Prometheus starts, by `src/monitoring/prometheus/render-static-rules.sh`. |
| Containers | Containers of the product and of the monitoring that answer (Up) and that do not (Down). A container whose feature is off is not counted. |
| Memory | Available: the memory the machine can still give to new work (`MemAvailable`), other programs of the machine included. Committed: the memory limits of every container together, as a share of the machine's memory; above 100% the containers can together ask for more than the machine has. |
| Disk | Free space and the share in use of the disk Docker keeps its data on: the databases, the files, the search index and the metrics. |
| Prometheus | The disk space the metrics take and the series Prometheus holds in memory. |

Available memory and the disk come from `node_exporter`, a monitoring container that reads no
directory of the host: `/proc/meminfo` shows the machine also inside a container, and the empty
volume `docker_disk` it mounts lies on the disk Docker keeps its data on. Where Docker runs in a
virtual machine (Docker Desktop), both are those of the virtual machine.

**Usage** has two charts side by side, **CPU** and **Memory**. Each has three lines: Full (all
containers), EpicStaff and Monitoring. The legend shows the value now and the highest value in
the chosen time range. On the CPU chart 100% is one CPU core fully busy.

**Activity** has four charts about the work of the system, two in a row, each a total of the whole
installation; the details are on the dashboard of the service:

| Chart | What it shows |
|---|---|
| HTTP | Requests all services answer in a second, together, and the ones of them that ended with a server error (5xx). |
| Messaging | Messages in the queues between the services, all queues together: the ones the readers were given in a minute (read) and the ones that wait for their reader now (unread). |
| Flows | Flow sessions that run now, and sessions that ended with an error in a minute. |
| Code executions | Runs of user code in the sandbox: the ones that wait to start, while their virtual environment is built or for a free worker slot (queued), and the ones a worker runs now (running). |

The Messaging chart reads the rules `epicstaff:messaging_read_total` and
`epicstaff:messaging_unread` (`src/monitoring/prometheus/rules/messaging.yml`), not Redis
itself: when the message broker is replaced, the rules change and the dashboard stays. It
watches the streams with a fixed name, listed in `src/monitoring/redis_exporter/streams.lua`.
If you change `AGENT_REQUEST_STREAM`, change the name there too.

**Databases** has two tables. **Databases**: each PostgreSQL server (`crewdb`, `chatdb`) with
its connections, `max_connections` and the share in use, the size of the database,
transactions per second, the share rolled back and the lock requests that wait. **DB pools**:
the database pool each service keeps (only `django_app` so far): connections in use, the most
its pools open, and the requests that wait for a connection. A full pool while the database has
connections to spare makes the service slow, not the database. Click a row to open its
dashboard.

**Containers** has two full-width tables, **EpicStaff** over **Monitoring**, one row for each
container, sorted by name: State, CPU, Memory (the share of the container's limit), Used, Limit,
Restarts and Last restart. A click on a column header sorts by that column.

Restarts counts the restarts in the time range chosen at the top right, and Last restart is the
day and time of the last of them. The first start of a container is not a restart: a container
that has not restarted in the range shows `-`. A restart is a drop of the container's uptime
(`epicstaff:container_uptime_seconds`), so a range longer than the metrics Prometheus keeps
(`PROMETHEUS_RETENTION`) counts only what it keeps.

Memory is the share of the container's memory limit in use: green below 70%, orange from 70%,
red from 90%. It includes the file cache the kernel keeps for the container, so `storage` and
the databases can stay close to their limit while their processes use less. The limit of
`redis` is `REDIS_MEMORY` from `.env`: Redis does not report the limit of its container, and a
change reaches the dashboard when the containers are recreated.

The EpicStaff table has a row for each EpicStaff service (`django_app`, `django_jobs`, `crew`,
`agent`, `manager`, `knowledge_new`, `sandbox_new`, `sandbox_worker`, `webhook`, and `chat`,
`realtime` and `auditor` while their feature is on) and for each third-party container
(`crewdb`, `redis`, `epicstaff-nginx`, `frontend`, `storage`, `chatdb` while Conversations is
on, `opensearch` while an audit trail is on). A service that is switched off has no row. Click
a service to open its dashboard.

The monitoring part is lower than what Docker shows: Prometheus, Grafana and the exporters
report the memory and the CPU of their main process, not of their container. Their limits are
not measured: they repeat the `mem_limit` of the compose file.

## The service dashboards

Every container of the product has a dashboard of its own, in the Grafana folder **Services**:
the EpicStaff services and the third-party containers (Crew DB, Chat DB, Redis, OpenSearch,
Nginx, Frontend, Storage). The sandbox worker is on the **Sandbox** dashboard, under its
manager. Open one from the **Services** menu at the top of any of them, or click a service in
the EpicStaff table of the overview.

Every service dashboard starts with a strip that names it and its compose container, then the
same **Service** row:

| Part | What it shows |
|---|---|
| Status | State: `Up` while the container answers and the service reports itself healthy, `Unhealthy` while it answers but its own check fails, `Down` while it does not answer, `Off` while it does not run in this installation. Uptime: how long the container has run. Restarts: restarts in the time range chosen at the top right. |
| CPU | Load: the share of the CPU the container may use; Used: cores in use; Limit: the CPU limit in cores, `none` without one. |
| Memory | Load: the share of the memory limit in use; Used: memory in use; Limit: the memory limit. |
| Workers | Worker processes that answer (Up) and that do not (Down). EpicStaff services only, except `django_jobs`. |
| CPU by worker, Memory by worker | One line for each worker process. CPU is a share of one core. The memory chart draws the limit of the container as a dashed line, seen when the memory comes close to it. A third-party container, the sandbox worker and `django_jobs` show the whole container instead (CPU, Memory): `django_jobs` runs its background commands as forked children with no port, and only its monitoring child is scraped. |

The health is what the service's own `/health` check says (`epicstaff_service_healthy`); a
container that reports none counts as healthy while it answers.

A service with an HTTP server (`django_app`, `chat`, `realtime`, `knowledge_new`, `sandbox_new`,
`webhook`, `auditor`) has an **HTTP** row: requests in progress, requests in a second, the share
of server errors (5xx), p50 and p95 of the response time of the last 5 minutes, and the same by
worker over time. The response time runs until the response starts. `django_app` adds its
request slots (in use, limit, waiting, refused). The sandbox's worker routes (`/worker/...`, its
long poll for a job) are not counted: the long poll would stand for the sandbox's response time.

A service that reads queues (`agent`, `django_jobs`) has a **Messaging** row: the messages that
wait for it (Unread) and the ones it takes in a minute (Read); `django_jobs` lists each queue.
The service of a queue comes from the name of its reader: `agent-...` or `django-...`
(`src/monitoring/prometheus/rules/messaging.yml`).

Then the rows of the service's own work:

| Dashboard | Row | What it shows |
|---|---|---|
| Django App | Connections | DB pool by worker: connections in use, the most a pool opens (dashed) and the requests that wait for one; Open streams by worker. |
| Crew | Sessions | Running sessions and the ones that ended in the chosen time range by how they ended: Ended, Failed, Stopped (stopped or cancelled by a user), Expired (ran past their time limit). Duration p50 and p95 of the chosen time range. Sessions by worker, Duration p95 by worker. |
| Agent | LLM | LLM by provider: calls, the share that failed, retries as a share of the calls, p50 and p95 of the time to the answer's start, all of the chosen time range. LLM calls by worker, LLM call duration p95 by worker. |
| Sandbox | Executions | Queued, waiting for their venv, running, and the run slots the worker guarantees; how the executions of the chosen time range ended (ok, error, timed out, failed by the sandbox) and how many were refused; p50 and p95 of the wait in the queue and of the run. Executions by worker, Queue wait p95 by worker. |
| Knowledge | Indexing | Index runs: running, and ended in the chosen time range by outcome (ok, failed, cancelled), with p50 and p95 of their duration and a table by RAG strategy. Indexing by worker, Duration p95 by worker. |
| Chat, Realtime | Streams | Streams open to clients now, and by worker over time. |
| Crew DB, Chat DB | Database | Connections, max_connections and the share in use, the size of the database, transactions per second, the share rolled back, lock requests that wait. |
| Redis | Redis | Clients, commands per second, the share of key reads that found their key, keys, the share of maxmemory in use, keys evicted in the chosen time range. |
| OpenSearch | OpenSearch | Cluster status (yellow is expected on a single node: the replicas have no second node), unassigned shards, the share of the JVM heap in use, free disk, documents and store size. |
| Storage | Storage | What the buckets hold (bytes, objects), buckets, free disk, S3 requests per second. |

Manager, Webhook, Auditor, Nginx and Frontend report nothing of their own work yet: their
dashboards have the shared rows only.

The CPU load is taken of the CPU limit of the container, or of every core of the machine when
the container has none (`*_CPUS=0`, the default). The EpicStaff services read their limit from
the kernel; for `crewdb`, `redis` and `opensearch` Prometheus takes `CREWDB_CPUS`, `REDIS_CPUS`
and `OPENSEARCH_CPUS` at start, as their exporters report the server, not the container.

The service dashboards are written by `src/monitoring/grafana/build_service_dashboards.py`:
the shared rows once for all of them, and a function for the rows of each service. To change
one, or to add a service, edit the script, run it and commit the JSON files it writes. CI fails
when the files and the script differ.

`django_app` runs `DJANGO_SGI_WORKERS` worker processes, `chat` runs `CHAT_WORKERS` and
`realtime` runs `REALTIME_SGI_WORKERS`. The other services run one.

The dashboards are files in `src/monitoring/grafana/dashboards`. A change made in the Grafana UI
is not kept: edit the file.

## What each container reports

Every EpicStaff process answers two routes:

- `GET /metrics`: the metrics, in the Prometheus text format.
- `GET /health`: `200 {"status": "ok"}` while the process serves requests. It checks no database,
  Redis or other service. The compose healthcheck calls it.

`epicstaff-nginx` proxies neither route: they are reachable only inside the compose networks.

Where each service answers them:

| Service | Port |
|---|---|
| `django_app` | each web server on its own port, `DJANGO_PORT + 1` and up |
| `django_jobs` | `DJANGO_JOBS_MONITORING_PORT` (9101) |
| `crew` | `CREW_MONITORING_PORT` (9102) |
| `agent` | `AGENT_MONITORING_PORT` (9103) |
| `manager` | `MANAGER_MONITORING_PORT` (9104) |
| `knowledge_new` | `KNOWLEDGE_MONITORING_PORT` (9105) |
| `sandbox_new` | `SANDBOX_MONITORING_PORT` (9106) |
| `webhook` | `WEBHOOK_MONITORING_PORT` (9107) |
| `auditor` | `AUDITOR_MONITORING_PORT` (9108) |
| `chat` | `CHAT_MONITORING_PORT` (9110) and up, one port for each worker process |
| `realtime` | `REALTIME_MONITORING_PORT` (9130) and up, one port for each worker process |

These ports are separate from the ports the services serve users on, which nginx or a tunnel
can reach. A service with several worker processes needs one port for each: keep that many
ports after its monitoring port free.

Three services differ:

- `webhook`: `/health` also answers 503 once the service has gone too long without a trigger
  configuration from Django. It then no longer follows Django: rotated secrets and deleted
  webhooks keep working, and new webhooks are unknown.
- `django_jobs`: one of its child processes answers for the whole container.
- `sandbox_worker`: it opens no port, because it runs user code. It sends the CPU and memory of
  its container to the sandbox manager with its heartbeat, and the manager reports them.

The old health routes are removed: `/chat/health`, `healthy/` of `knowledge_new`, `/health` on
the main port of `auditor`, `GET /` of `webhook` and the WebSocket `/ht` of `realtime`.

The CPU and memory of a container come from the files the Linux kernel shows the container
about itself (`/sys/fs/cgroup`). Nothing reads the Docker socket.

## What each third-party container reports

A third-party container has no EpicStaff code in it, so each reports in its own way:

| Container | How Prometheus gets its numbers |
|---|---|
| `crewdb`, `chatdb` | An exporter for each (`crewdb_exporter`, `chatdb_exporter`) asks PostgreSQL. |
| `redis` | `redis_exporter` asks Redis. |
| `opensearch` | `opensearch_exporter` asks OpenSearch. |
| `epicstaff-nginx`, `frontend` | nginx answers `/metrics` itself, on port 9113. |
| `storage` | RustFS has no `/metrics`: it sends its metrics to Prometheus every 30 seconds. |

Each exporter signs in with an account named `epicstaff_monitoring` that reads the state of its
server and none of its data:

- PostgreSQL (`MONITORING_DB_PASSWORD`): the role may call one function, which returns the CPU
  and memory of the container, and read the counters every role may read. It reads no table,
  no server file and no query of another session.
- Redis (`REDIS_MONITORING_PASSWORD`): the user may run `INFO` and `LATENCY`, and ask for the
  length of a stream and the state of its consumer groups. It reads no entry of a key and
  writes nothing.
- OpenSearch (`OPENSEARCH_MONITORING_PASSWORD`): the user reads the state of the node and of
  the cluster. It reads no index, so not the audit trail.

The accounts exist also while monitoring is off. `crewdb`, `redis` and `opensearch` create
theirs on every start.

`chatdb` creates its role only on a new data volume. If Conversations was on before
monitoring, create the role once:

```bash
cd src
docker compose -f docker-compose.yaml --env-file ./.env up -d chatdb
docker compose -f docker-compose.yaml --env-file ./.env exec chatdb \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /docker-entrypoint-initdb.d/010_monitoring_role.sql'
```

Until then the `chatdb` row shows `down`.

The metrics server of `epicstaff-nginx` listens only on the address nginx has on
`monitoring-network`. The published ports, the plugins network and the webhook network do not
reach it.

## `/ht/` is removed

The old health route `/ht/` no longer exists. A request to `https://<host>/ht/` now gets the
frontend page with status 200, whatever the state of the backend. If an external monitor checks
that address, point it at a route that reaches Django, for example
`https://<host>/api/auth/first-setup/`.

## Limits to know

- `monitoring-network` connects Prometheus to everything it scrapes. Docker limits no port
  inside a network, so every container on it reaches every port of the others. The databases,
  Redis, OpenSearch and the sandbox worker are not on it: an exporter stands between each of
  them and the network. The file storage is on it, to send its metrics.
- Prometheus accepts the metrics the file storage sends from every container on
  `monitoring-network`, without a password. A container there can write a series under any
  name, also one that belongs to another container.
- The sandbox manager is not on it either. Its intake takes code from whoever reaches its
  port, so it is on `sandbox-monitoring-network`, where the only other container is
  Prometheus.
- A service that could not take a free monitoring port logs one error and runs without
  `/metrics` and `/health`. Docker then shows its container as unhealthy.
- Docker Compose marks a container that fails its healthcheck as unhealthy. It does not restart
  it.

## For developers

```bash
bash src/monitoring/tests/check_targets.sh        # the Prometheus target list
python3 src/monitoring/grafana/build_service_dashboards.py --check  # the overview and service dashboards are up to date
python3 src/monitoring/tests/check_dashboards.py  # every series a dashboard reads exists
bash src/monitoring/tests/check_static_rules.sh   # the machine, the redis memory limit and the CPU limits, written at start
python3 src/monitoring/tests/check_monitoring_limits.py  # the limits of the monitoring containers
python3 src/monitoring/tests/check_streams.py     # the streams the Messaging panels watch
bash src/monitoring/tests/check_nginx_metrics.sh  # /metrics of the nginx containers (needs Docker)
bash src/crewdb/tests/check_roles.sh              # the rights of the crewdb roles (needs Docker)
```

`src/monitoring/prometheus/render-targets.sh` writes the target list when the `prometheus`
container starts, from the worker counts, the monitoring ports and the feature flags in
`src/.env`. `src/monitoring/prometheus/render-static-rules.sh` writes the machine and the
limits of `redis`, `crewdb` and `opensearch` (`REDIS_MEMORY`, `*_CPUS`) at the same time. After a
change of a worker count, a feature or one of these limits, recreate `prometheus` together with
the service.

A container that reports in a way of its own gets its table row from a branch of the
recording rules in `src/monitoring/prometheus/rules/containers.yml`, not from a dashboard change.

Each service has its own copy of the monitoring module (the server, the cgroup reader and the
metric names). The metric names are the contract with the dashboards and the recording rules:
a name changed in one service must change in all of them and in `src/monitoring`.
