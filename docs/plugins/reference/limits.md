# Limits

A plugin backend asks for its resource limits in the manifest. The deployment caps what any
plugin may ask for, and a SuperAdmin can lower the limits of one plugin further. This page lists
the limits, how the one that applies is worked out, and which of them this version of EpicStaff
actually enforces. The limits EpicStaff sets on reading a plugin market are at the end ([Market
sources](#market-sources)).

## The limits

| Limit | Manifest bounds | Default when the manifest leaves it out | Platform maximum (operator setting) | Enforced in this version |
|---|---|---|---|---|
| `memory_mb` | 64–8192 | 256 | `PLUGINS_MAX_PROCESS_MEMORY_MB` (1024) | Yes, by the plugin node (see below) |
| `cpu_priority` | `normal` or `low` | `normal` | — | Yes: `normal` runs at nice 0, `low` at nice 10 |
| `db_connections` | 1–100 | 5 | `PLUGINS_MAX_DB_CONNECTIONS` (20) | Yes, for a plugin with a database: a hard limit on its connections (see below) |
| `statement_timeout_seconds` | 1–600 | 30 | `PLUGINS_MAX_STATEMENT_TIMEOUT_SECONDS` (60) | Yes, for a plugin with a database: a default the platform restores (see below) |
| `requests_per_minute` | 1–6000 | 120 | `PLUGINS_MAX_REQUESTS_PER_MINUTE` (600) | Yes, by EpicStaff's API, per organization (see below) |

`limits` and each of its fields are optional. A limit the manifest leaves out (or sets to `null`)
gets the default above, lowered to the platform maximum if that is smaller. A limit the manifest
names must be within the platform maximum when the package is uploaded.

Public paths have caps of their own, checked the same way: each path's `rate_limit_per_minute`
must be at most `PLUGINS_MAX_PUBLIC_REQUESTS_PER_MINUTE` (120), and its `max_body_kb` at most
`PLUGINS_MAX_REQUEST_BODY_MB` (20) × 1024. See [Public paths](../how-to/public-paths.md).

## When the maximums are checked

A package that asks for more than a platform maximum is refused at upload with
`400 invalid_plugin`, one problem per limit, for example
`manifest.limits.memory_mb: asks for 2048; this EpicStaff allows at most 1024`. The maximums are
checked again when the package is approved, as they are then: an operator who lowered one in
between gets the same error at approval.

## The limit that applies

The SuperAdmin sees four views of each limit on the plugin's **Limits** tab:

- **requested**: what the manifest asks for (or the defaults);
- **platform maximum**: the operator setting;
- **override**: a lower value the SuperAdmin set for this plugin, if any;
- **effective**: the lowest of the three. For `cpu_priority`, `low` when the manifest or the
  override says `low`.

An override can only lower a limit: it must be a positive whole number no higher than the lower
of the requested value and the platform maximum, and `cpu_priority` can only be overridden to
`low`. Removing the override returns the plugin to its requested value. If an operator lowers a
platform maximum below what a running plugin asked for, the effective limit drops with it.

Changing the effective `memory_mb` or `cpu_priority` restarts the plugin's process with the new
value. Changing the effective `db_connections` or `statement_timeout_seconds` of a plugin with a
database does too, once the plugin node has applied the new value to the database. For a plugin
without a database, the tab shows the two database limits as not applying.

## How the request rate is enforced

`requests_per_minute` caps the calls a plugin's backend makes to EpicStaff's API with the
service-account key of one organization (see the [service account API](service-account-api.md)).
Each organization the plugin is granted to counts separately, in a fixed one-minute window that
starts on the minute. Every endpoint counts, the upload stream and `/api/plugin-runtime/` too.
A call over the rate gets `429 throttled` with `Retry-After` set to the seconds left in the
minute; wait that long before calling again. The rate is the effective limit, so a SuperAdmin's
override applies at once. People's requests and API keys are never counted against a plugin.

## How the database limits are enforced

They apply only to a plugin with a database ([Plugin database](database.md)), to the role its
backend connects as.

- **`db_connections` is a hard limit.** It is the role's connection limit: the database server
  refuses a connection beyond it. Your backend reads the value from
  `EPICSTAFF_PLUGIN_DB_CONNECTIONS`; size your connection pool to it.
- **Open connections, logged in or not.** The plugin node also lets the backend have at most
  `PLUGINS_MAX_DB_CONNECTIONS` connections open to the database server at once, counted before
  they log in, so a plugin cannot fill the server's slots with connections that never
  authenticate. One over it is refused at once.
- **`statement_timeout_seconds` is a default.** It is the role's `statement_timeout`, so a
  statement that runs longer is cancelled. Your backend may change it for its own sessions (`SET
  statement_timeout`), and a migration may set a default on its database with `ALTER DATABASE …
  SET`. A change to the role's own setting, by the plugin or anyone else, is put back by the
  plugin node within about a minute; the Runtime tab then shows when, and the plugin's activity
  records it at most once an hour.
- **A transaction may stay open only so long.** All plugin databases share one server, and an
  open transaction keeps VACUUM in every other plugin's database from removing dead rows. So the
  plugin node ends the session of a transaction open longer than the node's limit (600 s by
  default, set by the operator), checking once a minute. It does so also when your backend changed
  its own `idle_in_transaction_session_timeout` or `transaction_timeout`. Keep transactions short,
  never leave one open while you wait for something else, and when a query fails with SQLSTATE
  `57P01` (`admin_shutdown`), open a new connection and retry the work.

## How memory is enforced

Every 2 seconds the plugin node adds up the memory the plugin's processes allocated, over **every
process running under the plugin's Unix user**: the server process and anything it starts,
including processes it detached. It counts each process's anonymous and shared pages
(`RssAnon + RssShmem`), not the interpreter and libraries each process maps from disk, so a
forked worker is not charged again for the code it shares with its parent. Copy-on-write pages
a worker has written to count in that worker. Files that live only in memory are not available:
`memfd_create` and `memfd_secret` answer `ENOSYS`, as on a kernel
without them, and a library then falls back to a file, which counts against the disk cap; and
`/dev/shm` is read-only, so plugins have no POSIX shared memory, which
`multiprocessing.shared_memory` and `multiprocessing`'s locks, queues and pools need. When the
sum is above the effective `memory_mb`,
the node kills every process of that user and starts the plugin again, waiting longer after each
restart (1 s, up to 5 minutes).

One kind of memory is outside this count: data that a process wrote to a UNIX socket or a pipe
and that nothing has read yet, and data waiting in a network connection. The kernel holds that
data, so no process shows it as its own, but it counts against the memory limit of the plugin
node as a whole. A backend that reads what it writes holds little of it. How much a plugin can
hold this way, and what that means for the node, is in
[Soft limits](../explanation/accepted-risks.md#soft-limits).

This is a soft cap. Between two measurements a process can allocate freely, so it can overshoot
the cap by about its allocation rate × 2 s before it is stopped. Size `memory_mb` for your normal
peak with headroom; a plugin restarted 10 times in a row without staying healthy for a minute
in between is marked failed and stays stopped until a SuperAdmin restarts it from the Runtime tab.

## Disk

The operator caps the disk every plugin backend's own files may use, the same for every plugin:
`ES_PLUGINS_DISK_MB_PER_PLUGIN` (2048 MiB by default) and `ES_PLUGINS_FILES_PER_PLUGIN` (100,000
files, directories and links). Every 30 seconds the plugin node measures the plugin's HOME, its
TMPDIR included, and the deleted files its processes still hold open. A plugin that keeps a deleted
file of its HOME only mapped (`mmap`), with no descriptor open on it, is stopped as one whose disk
use cannot be measured: the node cannot see that file's size, and one mapped page keeps all of it on
disk. Keep a file open for as long as it is mapped (Python's `mmap` does this by itself, unless you
pass `trackfd=False`), or delete it only after unmapping it. It measures at once, without waiting
for the 30 seconds, when the node's free disk space falls fast (by 256 MiB or 10,000 inodes since
the last measurement) or falls below the node's floor. A plugin above either cap is stopped and
marked failed at once, without restarts, and stays stopped until a SuperAdmin restarts it from the
Runtime tab after space was freed. Keep caches small and delete temporary files when done.

No single file can grow past `ES_PLUGINS_DISK_MB_PER_PLUGIN`: a write beyond it fails with `EFBIG`
("File too large"). The limit is on the file's size, not on what it takes on disk, so extending a
file past it with `ftruncate`, `fallocate` or a write at a far offset fails too, even for a sparse
file. Your Python process gets the error; a child it starts with `subprocess` is killed instead
(`SIGXFSZ`), since `subprocess` gives children that signal's default action. The cap on the whole
HOME is a soft cap, like the memory cap: between two measurements a plugin can write past it by
about 256 MiB, plus what it writes in the second before the node notices and during the measurement
itself. When other plugins free space at the same time, the fall the node sees is smaller, and a
plugin can write past its cap for up to the 30 seconds. A hard cap would need file system quotas,
which the plugin node does not use.

## Connections

Every plugin backend on a node shares the node's network, and with it its local ports. The plugin
node limits each backend, by its Unix user:

| Limit | Value | Over it |
|---|---|---|
| New TCP connections, to anywhere | 200 a second, after a burst of 200 | Refused at once (a TCP reset) |
| TCP connections the plugin opened, open at once, to anywhere (connections it accepted on its own port do not count) | 512 | Refused at once |
| Connections open to the database server | `PLUGINS_MAX_DB_CONNECTIONS` (20) | Refused at once |
| Connections open to the egress proxy | 64 | Refused at once |
| Network sockets held, TCP and UDP together (TCP connections it accepted on its own port do not count) | 1,280 | The plugin is stopped, within a second, until a SuperAdmin restarts it |
| A TCP socket in LISTEN on any port | Not allowed: `bind()` is refused, and a `listen()` without it is caught | The plugin is stopped, within a second, until a SuperAdmin restarts it |
| A TCP connection to a port of the node's range (20001–20999), its own included | Not allowed | Refused at once (a TCP reset) |
| A TCP connection on another port of the node's range | Not allowed: accepted from a copy of another plugin's listening socket | The plugin is stopped, within a second, until a SuperAdmin restarts it |

Closed connections stop counting at once. Reuse connections (an HTTP client with a connection
pool, a database pool) rather than opening one per request. The node's own connections are not
limited.

## The whole node

All plugin backends of a deployment share one node container. The operator caps it as a whole
with `ES_PLUGINS_CPUS` and `ES_PLUGINS_MEMORY`. Keep `ES_PLUGINS_MEMORY` above the sum of the
plugins' memory caps: otherwise the kernel, not the node, picks which process to kill, and plugin
processes are marked as its first choice.

## Market sources

What EpicStaff spends on a [market source](../operator/add-a-market-source.md). These are fixed,
the same for every source, except the sync interval.

| Limit | Value | Over it |
|---|---|---|
| Sync interval | `PLUGINS_MARKET_SYNC_INTERVAL_MINUTES`: 60 minutes by default, 5 to 1440. The schedule is checked every 5 minutes | With plugins on, EpicStaff refuses to start with a value outside 5–1440 |
| Checking the signed JSON files, in a separate process: CPU time | 30 seconds | The process is stopped; `market_over_limit` |
| The same check: memory | 1 GiB | The process is stopped; `market_over_limit` |
| The same check: time in all | 60 seconds | The process is stopped; `market_over_limit` |
| A sync that does not finish | 15 minutes | Recorded as failing with `market_sync_error`; the next scheduled sync runs |
| Images downloaded by one sync | 120 seconds, 500 files and 128 MiB, each image 20 seconds | The rest is downloaded by the next sync |
| Images stored for one source | 256 MiB | Images over it are not downloaded |

The check runs on every sync and when a source is added; a sync over a limit keeps the source's
last good listing, and adding a source over one saves nothing. Each file's size cap and the time
limits for downloading the files and packages are in [the market
protocol](market-protocol.md#layout) ([Fetching](market-protocol.md#fetching)).
