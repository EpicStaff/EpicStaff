Schedule Trigger Node Overview
==============================

The Schedule Trigger feature allows a graph to start its own execution on a
time-based schedule — either as a one-shot at a specific moment, or as a
recurring run (every N seconds/minutes/hours/days/weeks/months, optionally
restricted to specific weekdays, optionally capped by `end_date_time` or
`max_runs`). Each node carries its own IANA timezone; a node can also be
saved as a **draft** (no schedule yet) and activated later.

The system is split across two services:

- **Django** — persistence, HTTP/API, business guards, `current_runs`
  accounting, signal publishing.
- **Manager** (asyncio worker + APScheduler) — in-memory scheduler of jobs, consumes
  Redis updates, fires callbacks, publishes back to Django.

The two services communicate over a single Redis pub/sub channel whose
name is read from the `SCHEDULE_CHANNEL` env var (default:
`schedule_channel`). There is **no HTTP call** from Manager to Django.

Channel directionality (enforced by code, documented for sanity):

- **Django → Manager**: `node_update` (every `post_save`/`post_delete` echo).
- **Manager → Django**: `run_session` (job fired), `deactivate` (once-mode
  fired, APScheduler auto-removed the job because `end_date` was reached, or
  the schedule's end had already passed when Manager added the job — see §5.6)
  and `missed` (a once-mode run was missed because Manager was not running at
  its start time — see §5.5).

Each side ignores the actions intended for the other direction (Django skips
its own `node_update` echoes; Manager only listens to `node_update`).

1. Data Model
-------------

### ScheduleTriggerNode

Persisted in Django (`tables_scheduletriggernode`). One row per node.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint | PK. Part of the global node sequence. |
| `graph_id` | FK | Graph this node belongs to. `related_name="schedule_trigger_node_list"`. |
| `node_name` | varchar(255) | Free-form label; may repeat within a graph. |
| `node_number` | int, nullable | The node's `#N` badge in its graph. Assigned by the server from `Graph.node_number_seq`; read-only over the API. |
| `is_active` | bool, default **`False`** | Master on/off switch. Manager only registers jobs for active nodes. New nodes are inactive by default; activation requires a fully configured schedule (see §3). |
| `timezone` | varchar(64), default `"UTC"` | IANA tz name (e.g. `Europe/Kyiv`, `America/New_York`). Per-node — there is **no** server-wide timezone for schedules. All datetime columns are stored in UTC; this field is the rendering / wall-clock context for the API and APScheduler trigger building. |
| `run_mode` | choice, **nullable** | `once` or `repeat`. `null` on drafts. |
| `start_date_time` | datetime, **nullable** | First fire time (UTC). For `once`, the only fire time. `null` on drafts. |
| `every` | int, nullable | Interval number (used only for `repeat`). |
| `unit` | choice, nullable | `seconds` \| `minutes` \| `hours` \| `days` \| `weeks` \| `months`. |
| `weekdays` | JSON array, nullable | Subset of `["mon","tue","wed","thu","fri","sat","sun"]`. Relevant only for `unit in {days, weeks}`. |
| `end_type` | choice, **nullable** | `never` \| `on_date` \| `after_n_runs`. `null` on drafts. |
| `end_date_time` | datetime, nullable | Required when `end_type="on_date"`. Stored in UTC. |
| `max_runs` | int, nullable | Required when `end_type="after_n_runs"`. |
| `current_runs` | int | Read-only counter maintained by the service. Reset to 0 on reactivation or `max_runs` change. Excluded from `content_hash` so runtime increments don't invalidate client-held hashes. |
| `next_run_date_time` | datetime, nullable | Read-only. The next fire time (UTC), computed by Django with the same trigger builder Manager uses. `null` when the node is inactive or has no fire time left. Excluded from `content_hash`. |
| `missed_run_at` | datetime, nullable | Read-only. The start time of a once-mode run that was missed (§5.5); set together with `is_active=False`. Cleared on reactivation or any change to the schedule configuration, reset on import and copy, excluded from `content_hash`. |

The model exposes `RunMode`, `TimeUnit`, and `EndType` as `TextChoices`.

### Draft vs configured

A node is a **draft** when `is_active=False` and at least one of `run_mode`,
`start_date_time`, `end_type` is `null`. A draft is persisted and visible via
the API but is **never registered with APScheduler** — Manager skips inactive
nodes outright. To turn a draft into a live schedule, the client sends the
missing schedule fields together with `is_active=true`; the activation gate
(§3) refuses to flip `is_active=true` while the schedule is incomplete.

### Datetime semantics

The wire protocol uses **naive ISO 8601 strings interpreted in the node's
`timezone`** — i.e. wall-clock time. The DB stores all datetimes in UTC.
Translation:

- **Input** (`to_internal_value`): a naive ISO string → localized in the
  node's tz → converted to UTC for storage. An aware ISO string (with offset
  or `Z`) is respected as-is and converted to UTC.
- **Output** (`to_representation`): the stored UTC datetime → converted into
  the node's tz → rendered as a **naive** ISO string (no offset, no `Z`).
  The client gets back the same wall-clock time it sent.

This means changing `timezone` on a node changes how `start_date_time` and
`end_date_time` are *displayed*, but the underlying instants stay the same
unless the client also re-sends the datetime fields.

2. Public API Shape
-------------------

The HTTP serializer intentionally groups all schedule-related columns under a
single nested `schedule` block (with its own `timezone`, `start_date_time`,
`interval`, `end`), while the DB keeps the flat columns.
`ScheduleTriggerInputParser` (`tables/validators/schedule_trigger_validator.py`)
translates both directions for the serializer:

- **Input**: `to_internal_value` pops `schedule` and hands it to
  `ScheduleTriggerInputParser.parse_to_internal_value`, which validates it
  against `_ScheduleConfigInputSerializer`, then flattens `run_mode`,
  `timezone`, `start_date_time`, `every`, `unit`, `weekdays`, `end_type`,
  `end_date_time`, `max_runs` onto the validated data. The serializer's
  `create` / `update` pass it to `ScheduleTriggerService.create_node` /
  `update_node`. Per-key partial semantics: only keys actually present in the
  payload's `schedule` block are written; absent keys preserve existing flat
  columns (except that `run_mode: "once"` sent without `interval` or `end`
  resets those). `schedule: null` clears all flat columns and forces draft.
  Datetime parsing is delegated to
  `ScheduleTriggerValidator.parse_naive_to_utc`.
- **Output**: `ScheduleTriggerInputParser.render_to_representation` builds the
  nested block from the flat model columns, rendering datetimes via
  `ScheduleTriggerValidator.format_utc_to_local_naive_iso`.

See `docs/schedule_trigger_node/Schedule_Trigger_Node_Endpoints.md` for the
exact request/response JSON shape and per-endpoint rules.

3. Cross-field Validation
-------------------------

The serializer's `validate()` builds the post-write state with
`ScheduleTriggerValidator.compose_state` and checks it with
`ScheduleTriggerValidator.validate`: the activation gate and the
schedule-coherence rules.

### Activation gate

If the request results in `is_active=true`, the node must already have
`run_mode`, `start_date_time`, and `end_type` set (after merging incoming
`attrs` with the existing instance for partial updates). Otherwise the API
answers `400` with `Cannot activate: schedule is not fully configured.` on
`is_active`.

The gate looks at `initial_data["is_active"]` first to distinguish "the
client explicitly set `is_active=true`" from "the client didn't touch it" —
the latter falls through to the instance's current value (inactive for a
brand-new node).

### Schedule-coherence rules

Enforced before any DB write, on any payload that touches schedule fields
(including drafts, where most fields are simply `null`):

- `timezone` must be a valid IANA tz name (`zoneinfo.ZoneInfo` parseable);
  empty/null is allowed (defaults to `"UTC"`).
- `run_mode="once"` → `every`, `unit`, and `weekdays` must be empty
  (equivalently, `interval` is `null` in the API shape), and `end_type`
  must be `"never"`.
- `run_mode="repeat"` → `every >= 1` is mandatory and `unit` is required.
  `every` is capped per unit (`max_every_for_unit`, one year in that unit);
  an inactive node saved before the cap existed keeps its value until the
  interval changes or the node is activated.
- `end_type="never"` → `end_date_time` and `max_runs` must both be `null`.
- `end_type="on_date"` → `end_date_time` is mandatory and must be **later
  than** `start_date_time`.
- `end_type="after_n_runs"` → `max_runs >= 1` is mandatory.
- `weekdays` must be a subset of `{mon, tue, wed, thu, fri, sat, sun}` and
  is only allowed when `unit ∈ {days, weeks}`.

4. Service Layer
----------------

### 4.1 Django — `ScheduleTriggerNodeViewSet`

Standard `ModelViewSet` exposing full CRUD at `/api/schedule-trigger-nodes/`.
Filters: `graph`, `is_active`, `run_mode`. Uses
`ContentHashPreconditionMixin` (optimistic concurrency via `content_hash`)
and `GraphContentWriteViewSetMixin` (every write raises the flow's
`save_version`).
Every POST creates a new node; node names may repeat within a graph.

### 4.2 Django — `schedule_trigger_post_save_handler` / `schedule_trigger_post_delete_handler`

Django `post_save` / `post_delete` signal handlers on `ScheduleTriggerNode`.
They build a **flat wire-protocol payload**, `ScheduleTriggerNodePayload`
(`src/shared/models/graph_nodes.py`), and after the commit publish a message
to Redis `schedule_channel`:

```json
{"action": "node_update", "data": {"action": "create" | "update" | "delete", "node": {...}}}
```

A `delete` carries only the node's `id`. `is_active` is `false` for a node in
the recycle bin, whatever its own flag says. Flat payload keys (in order):

```
id, node_name, graph, is_active, timezone, run_mode, start_date_time,
every, unit, weekdays, end_type, end_date_time, max_runs, current_runs
```

Datetimes are emitted as ISO strings in **UTC**. `timezone` carries the IANA
name so Manager can
build APScheduler triggers in the right wall-clock context. The flat
projection is the inter-service contract with Manager — Manager validates the
message into the same `ScheduleTriggerNodePayload`; it does not parse the
nested HTTP JSON. The columns selected by
`ScheduleTriggerNodeRepository.get_all_active_schedule_nodes()` in Manager
must stay in sync with that model.

### 4.3 Manager — `ScheduleService`

Manager-side APScheduler service. On startup:

1. Subscribes to `schedule_channel`, so a node update published during the
   next step is buffered instead of lost.
2. `load_schedules_from_django()` — initial sync: reads all active nodes
   directly from the DB via `ScheduleTriggerNodeRepository`
   (`SELECT id, node_name, graph_id, is_active, timezone, run_mode,
   start_date_time, every, unit, weekdays, end_type, end_date_time,
   max_runs, current_runs FROM tables_scheduletriggernode WHERE is_active
   = true AND active = true`) and registers an APScheduler job for each.
   Retries indefinitely
   on DB error (repository returns `None`); an empty list is a valid
   terminal state.
3. `scheduler.start()` — starts `AsyncIOScheduler` with `MemoryJobStore`.
4. `_start_redis_listener()` — applies the node updates. After any error it
   re-subscribes and runs `reconcile_schedules_with_db()`, because pub/sub
   does not replay what was published meanwhile.
5. `_retry_pending_signals_until_acknowledged()` — republishes signals Django
   has not applied yet (see §5.5).

The scheduler has two global listeners: `_on_job_removed` for
`EVENT_JOB_REMOVED` (see 4.6) and `_on_job_missed` for `EVENT_JOB_MISSED`
(see 5.5).

### 4.4 Trigger building (`build_trigger`)

`build_trigger` lives in `src/shared/schedule/trigger_builder.py` and is used
by both sides: Manager registers jobs with it, Django computes
`next_run_date_time` with it. In Manager each node's tz is resolved via
`_resolve_tz(node.timezone)` (falls
back to the server tz on unknown name, with a log warning). The trigger is
built in that tz so a CronTrigger's "9am" means 9am of the node's wall
clock, and an IntervalTrigger's `start_date` is anchored at the node's
local time.

Two semantics, picked per `(unit, weekdays, every)`:

- **Pure interval** (`IntervalTrigger`, anchored at `start_date_time`):
  - `unit` ∈ `{seconds, minutes, hours}` — for any `every`.
  - `unit ∈ {days}` with `every > 1` and no `weekdays`.

  Example: "every 2 minutes from 19:01" fires at 19:01, 19:03, 19:05 …
  (true delta-from-start; it does **not** snap to the wall clock).

- **Calendar-aligned** (wall-clock H:M of `start_date_time`):
  - `unit == "days"` with `every == 1` (`CronTrigger`).
  - `unit == "days"` with `weekdays` set (`CronTrigger`; `every` is ignored).
  - `unit == "weeks"` (`EveryNWeeksTrigger`): every Nth week counted from the
    start's week, on `weekdays` (if none, the start date's weekday).
  - `unit == "months"` (`EveryNMonthsTrigger`): every Nth month counted from
    the start's month, on the start day, or on the month's last day when the
    month is shorter.

  The two last triggers are in `src/shared/schedule/anchored_triggers.py`.

  Example: "Mon at 9am" or "every day at 9am" fires at exactly that
  wall-clock time in the node's tz.

`run_mode == "once"` always uses `DateTrigger(run_date=start_date_time,
timezone=node_tz)`. `build_trigger` returns `None` on missing/invalid config;
Manager logs it and does not schedule the node.

### 4.5 Manager — `ScheduleTriggerNodeRepository`

Raw SQL access to `tables_scheduletriggernode` via SQLAlchemy async. Manager
runs under a restricted DB user (`manager_user`, SELECT only) — no
Django ORM is available on this side. The SELECT includes `timezone` so the
trigger builder always has it.

### 4.6 Manager — `self.schedule_nodes` and `self._manual_removals`

Two in-memory structures inside `ScheduleService`:

- `self.schedule_nodes: dict[int, str]` — `node_id → job_id` (where
  `job_id = f"schedule_{node_id}"`). Used to:
  - Find `job_id` by `node_id` in `remove_schedule`.
  - Find the tracked nodes a reconcile must remove or leave alone.
  - Reverse-lookup `job_id → node_id` in `_on_job_removed` when
    APScheduler auto-removes a job.

- `self._manual_removals: set[str]` — one-shot flag set. The
  `EVENT_JOB_REMOVED` listener fires on **every** job removal, also the ones
  Manager asked for. If we didn't flag those,
  `_on_job_removed` would publish `deactivate` for a node we just removed.
  `remove_schedule` adds the `job_id` right before removing the job, and
  `add_schedule` adds it up front for a once-mode job, which APScheduler
  removes itself when it fires; `_on_job_removed` pops it and exits without
  publishing. Replacing a job (`replace_existing=True`) updates it in place
  and fires no `EVENT_JOB_REMOVED`, so `add_schedule` drops any flag left for
  a repeat-mode job.

5. End-to-End Lifecycles
------------------------

### 5.1 Create / Update a schedule node

```
POST|PUT|PATCH /api/schedule-trigger-nodes/…
        │
        ▼
ScheduleTriggerNodeViewSet
        │
        ▼
ScheduleTriggerNodeSerializer (nested `schedule` → flat columns;
                               naive ISO in node tz → UTC)
        │
        ▼
Activation gate + ScheduleTriggerValidator (cross-field rules)
        │
        ▼
Model.save()   →   post_save signal
                         │
                         ▼
       ScheduleTriggerNodePayload       →  Redis `schedule_channel`
                                           {"action": "node_update",
                                            "data": {"action": "create"|"update",
                                                     "node": {...flat..., timezone}}}
        │
        ▼ (Manager side, _start_redis_listener)
Listener filters: only `node_update` is consumed (everything else dropped).
Branch on payload:
        │
        ├─ is_active = False  → remove_schedule(node_id)
        │                          (pops from self.schedule_nodes,
        │                           flags job_id in _manual_removals,
        │                           scheduler.remove_job; idempotent if
        │                           already gone)
        │
        └─ is_active = True   → add_schedule(node):
                                  • _resolve_tz(node.timezone)
                                  • build_trigger(node, node_tz) picks
                                    the trigger per §4.4
                                  • no fire time left → §5.6
                                  • self.schedule_nodes[node_id] = job_id
                                  • once-mode → add job_id to
                                    _manual_removals, otherwise drop it
                                  • scheduler.add_job(
                                        id=f"schedule_{node_id}",
                                        replace_existing=True,
                                        …)
```

### 5.2 A job fires (APScheduler callback)

```
APScheduler timer reaches run_date
        │
        ▼ (Manager side)
execute_schedule(node):
    • Redis publish {"action": "run_session", "node_id": N}
    • if run_mode == "once":
        Redis publish {"action": "deactivate", "node_id": N}
        (also: APScheduler auto-removes the DateTrigger job, which
         eventually fires _on_job_removed — but the deactivate publish
         here is the authoritative one)
        │
        ▼ (Django side)
schedule_channel_handler (Django pubsub)
        │
        ├─ action=="run_session"  → ScheduleTriggerService.handle_schedule_trigger(node_id)
        │                           (see 5.3)
        │
        ├─ action=="deactivate"   → ScheduleTriggerService.deactivate_node:
        │                           (row locked; a repeat node with a fire time
        │                            left is skipped as stale, see 5.4)
        │                           ScheduleTriggerNode.is_active=False via .save()
        │                           → post_save fires
        │                           → Redis node_update{is_active:false}
        │                           → Manager remove_schedule(node_id)
        │                              (idempotent if job already gone)
        │
        └─ action=="node_update"  → skipped (Django→Manager echo of our own publish)
```

### 5.3 `handle_schedule_trigger` (Django, transactional)

Steps 1-5 are one transaction (`_fire`); the switch-off of a finished
schedule is a second one (`_deactivate_ended`):

1. `SELECT … FOR UPDATE SKIP LOCKED` on `(id=node_id, is_active=True)`.
   Concurrent workers race for the fired node; only one wins, others exit
   silently (row is locked or node is inactive).
2. **Pre-fire guards**:
   - `end_type == "on_date"` and `end_date_time <= now` → no session is
     started, step 6.
   - `end_type == "after_n_runs"` and `current_runs >= max_runs` → the same.
     Normally the last run switched the node off already; this makes up for a
     switch-off that never happened (Django died right after the run).
3. Start a session:
   `session_manager_service.run_session(graph_id=…, variables={}, trigger=TriggerSpec.schedule(node))`.
   A run refused at admission (`RunAdmissionRefusedError`) is logged and
   skipped: nothing about the node changes and it keeps firing.
4. Atomically increment `current_runs` via `UPDATE … SET current_runs =
   current_runs + 1` (`F("current_runs") + 1`) — safe under concurrent
   increments.
5. `refresh_from_db()` and check the post-increment limit:
   - If `end_type == "after_n_runs"` and `current_runs >= max_runs` → step 6.
   - Otherwise store the new `next_run_date_time` via `.update()`, which
     sends no signal.
6. Switch-off, in its own transaction: lock the flow row, then the node, check
   again that the schedule is over (the user may have extended it), flip
   `is_active=False` and clear `next_run_date_time` via `.save()`. The
   post_save echo carries `is_active=false` to Manager, which drops the job.

Note: terminal-condition deactivation is intentionally done via
`.save()` (not by publishing `deactivate` directly) so the channel
direction rule (Manager → Django for `deactivate`) is preserved. Manager
sees the `node_update{is_active:false}` echo and drops the job there.

### 5.4 Auto-deactivation at `end_date_time`

For a `repeat` node with `end_type="on_date"`, APScheduler's trigger
eventually has no fire time left before the end, and APScheduler removes
the job itself. The global `EVENT_JOB_REMOVED` listener
(`_on_job_removed`) fires:

1. If `job_id` is in `self._manual_removals` → pop and return (it was our own
   remove, or a once-mode job).
2. Otherwise reverse-lookup `job_id → node_id` via `self.schedule_nodes`,
   pop the entry, and publish `{"action": "deactivate", "node_id": N}`.
   Django may be restarting at that moment, so the `deactivate` is kept in
   `_pending_signals` and republished until the DB acknowledges it, exactly
   as in §5.5 step 4: the node is no longer active, or its schedule has a
   fire time left again (the user extended it). A `node_update` for the node
   (`add_schedule` / `remove_schedule`) also drops it. While it is pending, a
   reconcile re-adds the node, finds no fire time left (§5.6) and leaves the
   pending signal as it is.
3. Django's `deactivate_node` locks the flow row, then the node's. An
   already inactive node is a no-op. A `repeat` node whose
   `_compute_next_run_date_time` is not `None` is left untouched: the signal
   is stale (the user extended the schedule after Manager sent it, and a
   republish arrived after the edit). Otherwise it sets `is_active=False`
   via `.save()`, the resulting `post_save` re-enters Manager — but since the
   job is already gone and `node_id` was removed from `self.schedule_nodes`,
   `remove_schedule` drops the pending signal, logs a debug message and
   exits idempotently. A once-mode `deactivate` (sent after a fire, §5.2) is
   applied without that check.

This path only covers a schedule that runs out of fire times while the job
is registered. A schedule that ran out while Manager was down (or a node
activated with an end already in the past) never produces
`EVENT_JOB_REMOVED` — see §5.6.

Together with the once-mode `deactivate` of §5.2, §5.5 and §5.6 these are the
only paths where Manager itself
initiates the `is_active=False` write — all others are initiated by Django.

### 5.5 Missed once-mode run

If a once-mode node's start time passes while Manager is down (by more than
the 30 s `misfire_grace_time`), APScheduler skips the run on startup and
removes the job; `execute_schedule` never runs, and `_on_job_removed` stays
silent because once-mode jobs are pre-marked in `_manual_removals`.
APScheduler reports the skip as `EVENT_JOB_MISSED`, handled by
`_on_job_missed`:

1. The event carries only the job id and the job is already gone, so Manager
   keeps its own `_once_jobs` (`job_id → node_id`) map, filled by
   `add_schedule` and drained by `remove_schedule`. Missed ticks of repeat
   schedules are not in the map: Manager finds their node in `schedule_nodes`
   and logs a WARNING with the node id and the scheduled time (UTC). No signal
   is sent and the schedule keeps running at its next run time.
2. For a once-mode job Manager logs a WARNING and publishes
   `{"action": "missed", "node_id": N, "scheduled_at": "<ISO 8601 UTC>"}`.
3. Django's `ScheduleTriggerService.mark_missed` locks the flow row, then
   the node's, and, if the node is still an active once-mode node
   whose `start_date_time` equals `scheduled_at`, sets `is_active=False`,
   `next_run_date_time=None`, `missed_run_at=scheduled_at` via `.save()`.
   A node the user changed in the meantime is left untouched. The
   `post_save` echo makes Manager drop the node.
4. Pub/sub drops a message nobody is subscribed to, and Django is often still
   starting when Manager reports misses right after its own start (on a host
   reboot `restart: unless-stopped` ignores `depends_on`). Manager therefore
   keeps the miss in `_pending_signals` (`node_id → PendingScheduleSignal`)
   and, every `SCHEDULE_SIGNAL_REPUBLISH_INTERVAL_SECONDS` (5 s), rereads the active
   nodes and republishes until the DB shows the node is no longer an active
   once-mode node starting at `scheduled_at`. Only the first republish of a
   signal is logged at INFO, later ones at DEBUG. The receiver count returned
   by `PUBLISH` cannot serve as the acknowledgement: Manager itself is
   subscribed to `schedule_channel`. A `node_update` from Django for the node
   (`add_schedule` / `remove_schedule`) also drops the pending signal.

The UI shows a warning on the node when `schedule.missed_run_at` is set. A
once-mode node activated with a start time already more than 30 s in the
past takes the same path.

### 5.6 Schedule that ended while Manager was down

If a `repeat` node's last fire time before its `end_date_time` passes while
Manager is down, the node
is still `is_active=true` when Manager starts. APScheduler's `add_job`
computes the first run time as `trigger.get_next_fire_time(None, now)`,
which is `None` for an exhausted trigger, and stores the job **paused**:
it never fires and no `EVENT_JOB_REMOVED` follows, so §5.4 never runs.

`add_schedule` therefore checks the trigger itself before registering a job
(the check cannot read `job.next_run_time`: during
`load_schedules_from_django` the scheduler is not started yet and the run
time is only computed at start). When the trigger has no fire time left
before its end — not only when the end itself is past: a weekly schedule
whose next match is after a future end has none either —
`_switch_off_ended_schedule`:

1. Removes the node's job if one exists (an update may replace a live job),
   marked manual so `_on_job_removed` stays silent, and stops tracking it.
2. Logs a WARNING and publishes `{"action": "deactivate", "node_id": N}`.
   Django's `ScheduleTriggerService.deactivate_node` sets `is_active=False`
   (with the stale-signal guard of §5.4 step 3); its `post_save` echo
   reaches `remove_schedule`. No `missed_run_at` is recorded for repeat
   schedules.
3. Keeps the `deactivate` in `_pending_signals` and republishes it the same
   way as a miss (§5.5 step 4) until the DB shows the node is no longer
   active, or its schedule has a fire time left again (the user changed it).

A once-mode node never takes this path: a `DateTrigger` returns its run
date for any `now` on the first call, so a passed once-mode start goes
through misfire handling (§5.5). A `repeat` node activated with an
`end_date_time` already in the past is switched off the same way.

`reconcile_schedules_with_db` sees such a node as active without a job and
calls `add_schedule` for it on every reconcile until Django switches it off;
while its `deactivate` is pending that only logs at DEBUG — the retry loop
does the republishing. The reconcile summary counts such a node as "not
registered", not as "added or replaced".

6. Invariants
-------------

- All datetime columns (`start_date_time`, `end_date_time`) are stored in
  **UTC**. Naive-string handling lives only at the API boundary
  (`ScheduleTriggerValidator.parse_naive_to_utc` /
  `format_utc_to_local_naive_iso`). Inside the service layer, datetimes are
  always tz-aware UTC.
- `timezone` is a **per-node display/scheduling context**, not a storage
  format. Changing it does not move the underlying instants — only how they
  render and how Manager builds the next trigger.
- `is_active=true` is permitted only on a fully configured node
  (`run_mode`, `start_date_time`, `end_type` all set). The activation gate
  enforces this on every write that could turn the flag on.
- `self.schedule_nodes` in Manager is **the source of truth for currently
  scheduled jobs** from Manager's perspective. It must be kept in sync with
  APScheduler's internal job store: populated by `add_schedule`, drained by
  `remove_schedule` and `_on_job_removed`. A node whose schedule has no run
  left is not in it (§5.6).
- `_manual_removals` is a **one-shot** set: every flag pushed in must be
  popped on the next matching `EVENT_JOB_REMOVED`. If you add a flag but
  never triggered a removal (e.g. `scheduler.add_job` raised), discard the
  flag (`add_schedule` does this in its `except` branch).
- `current_runs` is written **only** by Django, and always via
  `UPDATE … SET current_runs = F('current_runs') + 1` or by
  `ScheduleTriggerService.update_node` (which resets it to 0 on reactivation
  or `max_runs` change). Never increment it from Python attribute assignment.
- The wire-protocol payload to Redis must stay flat. Manager is not aware of
  the nested HTTP `schedule` block; changing the flat keys requires
  coordinated changes in both `ScheduleTriggerNodePayload` (shared) and
  `ScheduleTriggerNodeRepository.get_all_active_schedule_nodes()` (Manager).
- Every Manager→Django signal that Manager may repeat must be idempotent and
  ignore a stale copy on the Django side: `mark_missed` checks the node is
  still a once-mode node starting at `scheduled_at`, `deactivate_node`
  checks a repeat node has no fire time left. Both lock the rows first.
- Channel direction is enforced: `node_update` is Django→Manager only,
  `deactivate`, `run_session` and `missed` are Manager→Django only. Django's
  `redis_pubsub` skips its own `node_update` echo; Manager's listener
  ignores anything that isn't `node_update`.
- The run (`_fire`) must be one transaction that takes the node with
  `SELECT FOR UPDATE SKIP LOCKED` before anything else — without it, two
  Django workers consuming the same Redis message would double-run the
  session and double-increment `current_runs`.
- A transaction that calls the node's `.save()` must lock the flow row before
  the node (`_lock_flow_and_node`): `.save()` also writes the flow's
  `updated_at`, and every write through the API takes the flow first, so the
  other order can deadlock. This is why the switch-off is not part of the run.

7. Related Files
----------------

Django:
- `tables/models/graph_models.py` — `ScheduleTriggerNode` model.
- `tables/migrations/0176_create_schedule_trigger_node.py` — creates the table.
- `tables/serializers/model_serializers/node_serializers/trigger_serializers.py`
  — `ScheduleTriggerNodeSerializer`,
  `_ScheduleConfigInputSerializer`, `_ScheduleIntervalInputSerializer`,
  `_ScheduleEndInputSerializer`.
- `tables/validators/schedule_trigger_validator.py` —
  `ScheduleTriggerInputParser`, `ScheduleTriggerValidator` (with the helpers
  `parse_naive_to_utc` and `format_utc_to_local_naive_iso`).
- `tables/views/model_view_sets.py` — `ScheduleTriggerNodeViewSet`.
- `tables/signals/schedule_signals.py` —
  `schedule_trigger_post_save_handler`,
  `schedule_trigger_post_delete_handler`.
- `tables/services/schedule_trigger_service.py` — `ScheduleTriggerService`
  (`create_node`, `update_node`, `handle_schedule_trigger`, `deactivate_node`,
  `mark_missed`).
- `tables/services/schedule_condition_strategies.py` — the `end_type` guards.
- `tables/services/redis_pubsub.py` — Redis listener that routes
  `schedule_channel` messages into `ScheduleTriggerService`.
- `tables/services/graph_bulk_save_service/registry.py` — bulk-save
  registration of the node type.

Shared (`src/shared`):
- `models/graph_nodes.py` — `ScheduleTriggerNodePayload` and the
  `node_update` message.
- `schedule/trigger_builder.py`, `schedule/trigger_strategies.py`,
  `schedule/anchored_triggers.py` — `build_trigger` and the triggers.

Manager:
- `services/schedule_service.py` — `ScheduleService`, `add_schedule`,
  `remove_schedule`, `execute_schedule`, `reconcile_schedules_with_db`,
  `_resolve_tz`, `_on_job_removed`, `_on_job_missed`, `_start_redis_listener`.
- `repositories/schedule_trigger_repository.py` —
  `ScheduleTriggerNodeRepository.get_all_active_schedule_nodes` (SELECT
  includes `timezone`).
