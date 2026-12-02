🛠️ Webhook Developer Guide
This guide covers the technical architecture and maintenance of the webhook system.

System Architecture
The webhook system is a three-part architecture that decouples the public-facing receiver from the internal graph execution.

Django Application (The "Core"):

Purpose: The main platform where users build graphs.

Components:


WebhookTrigger / WebhookTriggerNode (models): These link a Graph to the trigger. A `WebhookTrigger` has its `path`, `public_id`, `legacy_path_route`, allowed senders (`source_mode`, `allowed_source_cidrs`), the Online switch (`is_enabled`) and one `WebhookTriggerAuth` row. It has no provider and no connection settings: every trigger is reached on this server's own public address, `WEBHOOK_PUBLIC_BASE_URL`, through nginx.

API ViewSets: Exposes CRUD endpoints to manage triggers and their nodes (`/api/webhook-triggers/`, `/api/webhook-trigger-nodes/`).

Management & Signals: Django publishes the full set of live, online triggers to the webhook service on the Redis channel `webhook_trigger_configs` (`TRIGGER_CONFIG_CHANNEL`) after every commit that changes a row the set is built from (see "The trigger config set" below).


FastAPI Webhook Service (The "Receiver"):

Purpose: A standalone, lightweight service (run.py, main.py) that receives incoming webhooks from the public internet.


Trigger registry (`TriggerRegistry`, `app/services/trigger_registry.py`): the routing table for triggers. It holds exactly the last config set Django published, keyed by config id, and resolves a request's URL path to one trigger. `apply_config_set` replaces the whole table at once and `resolve_by_path` reads it; both are synchronous, so on the one event loop a request is always checked against one whole set, never a half-applied one: a rotated secret, a trigger switched offline and a moved URL take effect together.

Trigger config listener (`TriggerConfigListener`, `app/services/trigger_config_listener.py`): subscribes to `webhook_trigger_configs` and applies each config set it reads to the registry. It asks Django for the full set after every subscribe and keeps the registry in step across Redis drops (see "The trigger config set" below).

The trigger config set
----------------------

The contract lives in `src/shared/models/webhook_triggers.py`, imported by both sides:

- `WebhookConfigData` -- the message: `{"triggers": [...]}`, the full set of triggers the webhook service serves. `triggers` is required; a trigger left out answers `404`.
- `WebhookTriggerConfigData` -- one trigger: `path`, `org_id`, `public_id` (32 lowercase hex characters), `legacy_path_route`, `source_mode`, `allowed_source_cidrs` (presets already expanded) and `auth` (`WebhookTriggerAuthData`: `kind`, `header_name` and the secret, sealed for transport).
- `TRIGGER_CONFIG_CHANNEL = "webhook_trigger_configs"` -- the Redis channel Django publishes the set on. It is a constant, not a setting.
- `trigger_config_id(org_id, path)` -- the config id, `"<org_id>:<path>"` (for example `"7:orders"`). The registry keys the set by it, the webhook service passes it back with every event, and `WebhookTrigger.get_config_id()` and `WebhookTriggerConfigData.config_id` both build it here.
- `parse_trigger_config_id(config_id)` -- reads `(org_id, path)` back, strictly: the organization must be ASCII digits with no leading zero, the path non-empty. Anything else, such as an id from an older webhook service (`"direct:<org_id>:<path>"`), gives `None`, and Django starts no flow for that event.

Example message:

```json
{"triggers": [{"path": "orders", "org_id": 7, "public_id": "<32 hex>", "legacy_path_route": false, "source_mode": "any", "allowed_source_cidrs": [], "auth": {"kind": "webhook", "header_name": "EPICSTAFF_API_KEY", "secret": "<sealed>"}}]}
```

Django side: `WebhookTriggerService.register_webhooks()` builds the set from `WebhookTrigger.enabled_objects` (live and online) with `ConverterService.convert_webhook_trigger_to_pydantic` and publishes it. A trigger whose secret cannot be read is logged and left out. `register_webhooks_after_commit` runs it once the transaction is saved; the signals in `tables/signals/webhook_signals.py` and `telegram_signals.py` call it for every saved or deleted trigger, trigger auth and trigger node. Django also answers each message on `REQUEST_WEBHOOK_UPDATE_CHANNEL` with the full set (`redis_pubsub.py`), and the management command `register_webhooks` publishes it by hand.

Webhook service side: pub/sub keeps no messages, so after every subscribe, the first one included, the listener publishes on `REQUEST_WEBHOOK_UPDATE_CHANNEL` and asks again at a growing interval (2s up to 30s) until a set arrives and is applied. Once synced it still asks for the full set every 300 seconds (`FULL_SYNC_INTERVAL_SECONDS`), which bounds how long a change whose publish failed stays unapplied. A subscription that delivers nothing for 30 seconds is pinged and dropped as dead when no reply comes within 10 seconds; a dropped subscription is resubscribed with a delay that doubles from 1s up to 30s. A message the service cannot read (malformed, or in the shape of another version) is logged without its content and skipped; it changes nothing. Until the first set is applied every request answers `503` with `Retry-After`. The health check `GET /` fails once the listener has gone 60 seconds without a synced subscription.

On startup the webhook service deletes the Redis hash `tunnel_urls` (`STALE_TUNNEL_URLS_HASH_KEY`), where older versions published tunnel addresses; nothing reads it any more.


Endpoints:

Public route: `@router.post("/webhooks/{custom_path:path}")` (`webhook_routes.handle_webhook`). A trigger's URL is `<base>/webhooks/<public_id>/<path>`, so two organizations can use the same `path`.

- **Public id** (`WebhookTrigger.public_id`): a random UUID per trigger, written in URLs as 32 hex characters with no dashes (`public_id.hex`; the webhook service accepts any case). Generated when the trigger is created (migration `tables/0304` gave every trigger that existed then, live or in the recycle bin, its own) and fixed for its life: a rename and a trip through the recycle bin keep it, and neither the API nor an import can set it -- every URL handed to a sender holds it. An imported trigger is a new trigger and gets a new id, so its URL differs from the source's. The id is public, not a secret: it names the trigger, and the trigger's auth (below) authenticates the sender. The API returns it read-only, in the same hex form.
- **`path`** (`WebhookTrigger.path`): unique among the live triggers of its organization, and never contains `/` (`webhook_path_validator`), so the two URL forms below cannot be confused. It is a routing key chosen by the user, not a numeric trigger or node id.
- **Legacy route** (`WebhookTrigger.legacy_path_route`): triggers that existed before URLs carried the trigger's id also answer on the old one-segment URL `<base>/webhooks/<path>`, so senders configured with it keep working. Migration `tables/0304` set the flag on every trigger that existed then, live or in the recycle bin; a new trigger never gets it, the API cannot set it, and once cleared it is never set again. At most one live trigger per path has it (constraint `unique_live_legacy_webhook_path`). It ends when:
  - the user calls `POST /api/webhook-triggers/{id}/stop-legacy-url/` (see the endpoint below);
  - the trigger's `path` is renamed (the old URL named the old path);
  - the trigger is restored from the recycle bin while another live trigger answers on the same old URL, or the restore had to rename its path (`restore_hooks.end_old_url_unless_still_its_own`).

Routing rules (`TriggerRegistry.resolve_by_path`), on the URL path after `/webhooks/` with surrounding slashes ignored:

| URL path | Reaches |
|---|---|
| `<id>/<path>` | the config whose `public_id` is `<id>` (32 hex characters, any case) and whose `path` is `<path>` |
| `<path>` | only a config with `legacy_path_route` set and that `path` |
| anything else: no segment, an empty segment, an id in another form (with dashes, say), three or more segments | nothing |

Nothing matched -> `404`: an unknown id, the right id with another trigger's path, the right path with another trigger's id, a one-segment URL whose trigger has no legacy route. Two configs on one route cannot come from Django's constraints (public ids are unique, and at most one live trigger per path has the legacy route); should a set ever hold them, the request is refused with `503` and `Retry-After` rather than routed to either (`AmbiguousWebhookPathError`), and a later set resolves it.

Public URL lookup: there is no HTTP endpoint for this. `WebhookTriggerService.get_public_base_url(trigger)` is the one place that decides whether a trigger has an address to show: it returns `WEBHOOK_PUBLIC_BASE_URL` (via `WebhookTrigger.get_webhook_url()`), or `None` while the trigger is in the recycle bin; an offline trigger keeps its address. Nothing is read from Redis, so the address is known as soon as the trigger exists. `build_webhook_url` / `build_legacy_webhook_url` in `webhook_trigger_service.py` append the route; the API's `live_url`, Twilio's configure-webhook and Telegram's expected callback URL all come from here.

`WEBHOOK_PUBLIC_BASE_URL`: the address of this EpicStaff server as outside services reach it -- scheme, host and, if not the default, port; no path. Only Django reads it, and Django refuses to start on a malformed value. It must be the address nginx answers on: the `webhook` container publishes no port on the host, and `/webhooks/` and `/voice/` exist only in nginx. Twilio's request signature is checked against this exact address, so it must be the one Twilio is given, not an alias of it.

Telegram and Twilio: both are refused unless `WEBHOOK_PUBLIC_BASE_URL` is a public https address (`tables/services/webhook_reachability.py`). Telegram only delivers to https, and a Twilio call's media stream is always opened as `wss://` on the same host. The check reads the address as text -- https scheme, not `localhost`, not a private or loopback IP, not a single-label or internal name -- and makes no DNS lookup. A plain webhook node has no such requirement. A Telegram node on a refused trigger reports the registration blocker `public_url_not_https`.

Core Logic: When a POST request hits `/webhooks/{custom_path}`, the `webhook` FastAPI service has **no database access at all** -- there are no Django/DB imports anywhere in it. Routing and auth are resolved purely in-memory / via Redis, and Django only gets involved after the fact:

1. It resolves `custom_path` to a served trigger via `TriggerRegistry.resolve_by_path` -- an in-memory table of `WebhookTriggerConfigData` entries, the last config set Django published on `webhook_trigger_configs` -- by the routing rules above: each config carries `path`, `public_id` and `legacy_path_route`.
2. It checks the sender against the trigger's allowed senders (`source_mode`, `allowed_source_cidrs`; see "Allowed senders" below). A sender the trigger does not accept -> `403` `{"detail": "Sender not allowed"}`, before the secret is checked and without reading the body or publishing anything.
3. The matched config carries a single inbound auth strategy (`config.auth`, resolved from that trigger's `WebhookTriggerAuth` row -- one per `WebhookTrigger`, not per node). It reads the header named by `auth.header_name` and compares it against `auth.secret` with `hmac.compare_digest` (see "Webhook Inbound Authentication" below). If `config.auth` is `None`, or the header is missing/doesn't match -> `401`. There is no auth-free passthrough: every trigger either has auth configured or the request is rejected (fail-closed).
4. Only then it reads the JSON body: a body that is not a JSON object is a `400`.
5. It republishes the payload -- plus the resolved `config_id` (`<org_id>:<path>`) and the trigger's `path`, never the URL path with the public id -- to Redis for Django to pick up. No `SessionData`/graph knowledge lives in this service. It answers `{}` instead of the usual body when the trigger's `path` is listed in `WEBHOOK_EMPTY_JSON_PATHS` (comma-separated trigger paths, compared without the public id, so a listed path applies on both URL forms and in every organization).
6. On the Django side, `WebhookTriggerService.handle_webhook_trigger` / `TelegramTriggerService.handle_telegram_trigger` resolve the actual `WebhookTriggerNode` / `TelegramTriggerNode` row(s) by filtering on `webhook_trigger__path`, scoped to the organization `parse_trigger_config_id` reads out of `config_id` (an id it refuses, or one naming another path, starts nothing), read each matched node's `graph` and `node_name` as the entrypoint, and call `run_session(variables={"trigger_payload": payload}, ...)` (`telegram_payload` for Telegram).

Key Files Summary
run.py: Entrypoint for the FastAPI "Receiver" service.


main.py: FastAPI app factory; its lifespan creates the trigger registry, starts the trigger config listener and deletes a stale Redis hash (see "The trigger config set").


trigger_registry.py: `TriggerRegistry`, the table of served triggers and the routing rules above.


trigger_config_listener.py: `TriggerConfigListener`, which keeps the registry in step with Django over Redis.

src/shared/models/webhook_triggers.py: the trigger config set, the channel name and the config id, shared by Django and the webhook service.

What must be reachable from outside: only `/webhooks/` (this service: generic webhooks and the Telegram callback) and `/voice/` (the realtime service's Twilio call webhook and MediaStream WebSocket), both served by nginx on EpicStaff's own server from `src/nginx/templates/public-routes.snippet.template`. EpicStaff opens no extra port for them: how `WEBHOOK_PUBLIC_BASE_URL` reaches nginx (a public host, or a reverse proxy the operator runs) is the operator's concern. An operator who points their own proxy at nginx's port 80 makes all of EpicStaff public on that address unless they limit it to these two paths. A new route that an outside service must reach goes into `public-routes.snippet.template`.

graph_session_manager_service.py: The "Worker" service. Listens to Redis session_schema_channel and manages the session lifecycle.

graph_builder.py: Compiles the langgraph graph from the schema.

webhook_trigger_node.py: Executing Python code to process the incoming payload.

model_view_sets.py / urls.py: Define Django API endpoints for creating configs and triggers.


Webhook-Related API Endpoints
-----------------------------

This section summarizes the REST API endpoints and payloads relevant to
webhook triggers.

WebhookTrigger
~~~~~~~~~~~~~~

- **Endpoint**: `/api/webhook-triggers/`  
- **Methods**: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`

Represents the logical webhook entry: its path, auth, allowed senders and Online
switch. Served by `WebhookTriggerNestedSerializer`.

**Fields:**

- **path** *(string, required)*: The trigger's part of its URL, unique among the
  organization's live triggers.
  - Pattern: `^[a-zA-Z0-9]{1}[a-zA-Z0-9-_]*$`
  - Length: 1–255 characters.
- **live_url** *(string, read-only)*: Resolved public webhook URL
  (`{base}/webhooks/{public_id}/{path}`, no trailing slash). The base is
  `WEBHOOK_PUBLIC_BASE_URL`, available as soon as the trigger exists; `null`
  while the trigger is in the recycle bin.
- **legacy_url** *(string, read-only)*: The old one-segment URL
  (`{base}/webhooks/{path}`) while the trigger still answers on it, else `null`;
  also `null` whenever `live_url` is.
- **public_id** *(string, read-only)*: The trigger's public id as 32 hex
  characters, the first segment of `live_url`. Fixed; ignored on write.
- **legacy_path_route** *(boolean, read-only)*: Whether the trigger still answers
  on its old URL. Ignored on write.
- **source_mode** *(string, optional)*: `"any"` (default) or `"list"`; see
  "Allowed senders" below.
- **allowed_source_cidrs** *(string[], optional)*: The senders a `"list"` trigger
  accepts, as stored (normalised); always `[]` for `"any"`.
- **is_enabled** *(boolean, optional)*: Online (`true`) or Offline. `true` when
  omitted on create; omitted on update (`PUT` included) keeps the stored value. See
  "Online / Offline" below. While it is `false`, `live_url` and `legacy_url` are
  unchanged: the address does not change, only the routes stop answering.

**An update is not atomic.** `update()` saves the path, allowed senders and
`is_enabled`, sends the webhook service the new configs after commit, and only then
applies the auth change (`set_trigger_auth_secret`). An auth change refused there (a
changed auth kind, a node of another type, a secret that is too short or not a valid
Telegram token) answers `400`, but the path, allowed senders and `is_enabled`
sent in the same request stay saved and published. Refusals that can be judged up front -- including every allowed-senders rule --
are made in `validate()`, before anything is saved.

**Stop the old URL:** `POST /api/webhook-triggers/{id}/stop-legacy-url/`, no body.
Clears `legacy_path_route` and sends the webhook service the configs; the old URL
then answers `404` while `live_url` keeps working. Returns `200` with the trigger. A second call, or a call on a trigger
that never had the old URL, changes nothing and returns the same `200`.
Permissions are those of an update: webhooks UPDATE, plus flows USE when a live
webhook or Telegram trigger node is attached (`403`
`trigger_nodes_require_use_permission`). Another organization's trigger is a `404`.

**Example `POST /api/webhook-triggers/` body:**

```json
{
  "path": "myWebhook123",
  "auth_kind": "webhook",
  "auth_secret_id": 2
}
```

WebhookTriggerNode
~~~~~~~~~~~~~~~~~~

- **Endpoint**: `/api/webhook-trigger-nodes/`  
- **Methods**: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`

Represents a node in the graph that starts execution when a webhook is
received.

**Fields:**

- **node_name** *(string, required)*: Display name of the node (1–255 chars).
- **graph** *(integer, required)*: ID of the graph that owns this node.
- **python_code** *(object, required)*: Python code executed when the webhook
  fires.
  - **libraries** *(string[])*: List of library names to import.
  - **code** *(string, required)*: Source code.
  - **entrypoint** *(string, required)*: Name of the function to call.
  - **global_kwargs** *(object, optional)*: Arbitrary key/value pairs available
    to the code.
- **webhook_trigger** *(integer, optional, write)*: ID of an **existing**
  `WebhookTrigger` row to attach. This endpoint does not create a
  `WebhookTrigger` inline -- create it first via `POST /api/webhook-triggers/`
  (see above), then attach it here by id.
  - On `GET`/`list`/`retrieve` (`WebhookTriggerNodeReadSerializer`), this
    field is instead rendered as the full nested `WebhookTrigger`
    representation (`id`, `path`, `public_id`, `live_url`, `legacy_url` and
    the other `WebhookTrigger` fields above).

**Example `POST /api/webhook-trigger-nodes/` body:**

```json
{
  "node_name": "My Webhook Trigger",
  "graph": 1,
  "python_code": {
    "libraries": ["requests", "json"],
    "code": "def handler(event, context):\n    # your logic here\n    return event",
    "entrypoint": "handler",
    "global_kwargs": {
      "some_flag": true
    }
  },
  "webhook_trigger": 5
}
```

Online / Offline (`is_enabled`)
-------------------------------

`WebhookTrigger.is_enabled` comes from `EnabledToggleFields`, the same mixin as
`RealtimeChannel`'s switch: `objects` keeps offline triggers (so the trigger list and every
CRUD endpoint still show them), `enabled_objects` leaves out offline and binned ones.
Migration `tables/0306` added it with default `true`, so every existing trigger, live or in
the recycle bin, is Online.

What Offline does:

- **Not served.** `WebhookTriggerService.register_webhooks()` publishes only the configs of
  online triggers. The webhook service serves exactly the set it receives, so an offline
  trigger is a config removed from the set: both its URLs (`/webhooks/<public_id>/<path>`
  and the legacy `/webhooks/<path>`) answer `404`. The webhook service has no code of its
  own for it.
- **No flow starts.** `get_trigger_filters` also requires `webhook_trigger__is_enabled`, so
  an event the webhook service accepted just before the switch starts nothing in
  `handle_webhook_trigger` or `handle_telegram_trigger`.
- **No Twilio calls.** The realtime service refuses calls to a Twilio channel that uses the
  trigger; see "Twilio on an offline trigger" below.
- **Kept as it is.** The path, `public_id`, legacy route, auth and allowed senders stay.
  Switching back on publishes the config again, and the trigger answers at the same URL at
  once.
- **Publishing.** The trigger's own `post_save` signal publishes the config set when
  `WebhookTriggerService.update_trigger` saves the switch. A trigger created offline is
  never published (the set published on its save leaves it out).
- **URLs in the API.** The address is a setting and stays, so `live_url` and `legacy_url`
  are unchanged; the client shows the trigger as offline from `is_enabled`.
- **Recycle bin.** Binning and restoring do not touch `is_enabled`: a restored offline
  trigger stays offline.
- **Import / export.** `is_enabled` is exported; a file without it imports the trigger
  Online. An import that reuses an existing trigger with the same path keeps that trigger's
  own `is_enabled`, as it keeps its other fields.
- **Who may switch it.** It is an ordinary field of the trigger update: webhooks `UPDATE`,
  plus flows `USE` when a live webhook or Telegram trigger node is attached (`403`
  `trigger_nodes_require_use_permission`). Another organization's trigger is a `404`.

Telegram on an offline trigger: nothing calls `deleteWebhook`. Telegram keeps the
registration and gets `404` for every update. Telegram retries a failed delivery and keeps
an undelivered update only for a limited time, so updates sent while the trigger is offline
may be delivered, and start flows, once it is back online, or may be dropped. The node's
webhook info reports the registration blocker `webhook_trigger_offline`
("This node's webhook trigger is offline."), checked right after
`webhook_trigger_in_recycle_bin` (a binned trigger is reported as binned). Registration on a
node save, a restore, a trigger rename or a secret change is skipped quietly (logged), and
the explicit `register-webhook` action answers `409` with that blocker; Telegram is not
called either way.

Switching back on registers the trigger's Telegram nodes again: `WebhookTriggerService.update_trigger`
calls `TelegramTriggerService.reregister_trigger_nodes` (as a rename does) after the save.
The request is not wrapped in a transaction, so the config set is published first, then
`setWebhook` is called. That carries what changed while the trigger was offline -- a new
secret or path, a node created or saved.
A node whose recorded URL, bot key and secret still match is not sent again (one
`getWebhookInfo` check, as on any save). A failure leaves the trigger Online and is returned
as `telegram_registration_warning`, like after any other trigger edit.

Twilio on an offline trigger: a Twilio channel's calls go to `/voice/` on the realtime
service, not through the webhook service, so the realtime service refuses them itself. The channel lookup it uses (`RealtimeChannelViewSet.lookup_by_token`)
carries the trigger's `is_enabled` in `twilio.webhook_trigger`, and `src/realtime/api/main.py`
checks it (`_webhook_trigger_is_offline`; a trigger sent without `is_enabled` counts as
offline, a channel with no trigger does not):

- **Voice webhook** (`POST /voice/<channel token>`): `404` with the detail "Channel not
  accepting calls: its webhook trigger is offline", answered before the Twilio signature is
  checked and before a stream token is minted -- the same place and status as a channel
  with no usable agent, which is what a disabled channel looks like (the lookup answers
  `404` for it). Twilio logs error 11200 with that body, plays its "an application error
  has occurred" message to the caller and hangs up (or requests the number's fallback URL,
  if one is set).
- **Media stream** (`/voice/<channel token>/stream`): closed with code `1008` before the
  socket is accepted, as for a channel with no agent, so a stream URL handed out while the
  trigger was Online opens no session after the switch.

The realtime service caches each channel's lookup for 60 seconds (`_CHANNEL_TTL`). Switching
the trigger either way therefore also publishes a cache invalidation on
`REALTIME_CHANNELS_INVALIDATE_CHANNEL` for every channel whose Twilio settings use the
trigger (`WebhookTriggerService.invalidate_realtime_channels_after_commit`, run on commit
from `WebhookTriggerService.update_trigger`), the channel the `RealtimeChannel` signals already use. The
switch takes effect on the next call; only if that message is lost (Redis down, the realtime
service not subscribed at that moment) does the cached state keep answering for up to
60 seconds, in either direction: a cached Online config keeps taking calls after the trigger
went Offline, and a cached Offline one keeps refusing them after it came back Online. A call already connected when the trigger goes Offline is not hung up.

The channel's own "Is enabled" switch (`RealtimeChannel.is_enabled`) still exists and stops
only that channel; the trigger's switch stops every channel that uses the trigger.

`configure-webhook` is unchanged: on an offline trigger it still sets the number's voice URL
to `<WEBHOOK_PUBLIC_BASE_URL>/voice/<channel token>` when that address is public https, and
fails with the existing "needs a public https address" error otherwise. Calls to a number set
up this way are refused until the trigger is back online.

Allowed senders (`source_mode`, `allowed_source_cidrs`)
-------------------------------------------------------

Each `WebhookTrigger` can limit who may send to it. The `webhook` service checks the
sender after the route is resolved and before the secret, so an unknown route is still
`404`, and a refused sender gets `403` `{"detail": "Sender not allowed"}` even with a wrong
secret. A refused request is logged with the path, the config id and the sender address;
its body is not read and nothing reaches Django. The secret is still required for every
sender the trigger accepts: the sender check narrows who may try, it does not replace
authentication.

- **`any`** (default, and every trigger that existed before the setting): no check.
- **`list`**: the sender must be inside one of 1-50 entries in `allowed_source_cidrs`.
  An entry is an IPv4 or IPv6 address or CIDR range, parsed with
  `ipaddress.ip_network(strict=False)` and stored as its network (`10.1.2.3/8` ->
  `10.0.0.0/8`, `203.0.113.7` -> `203.0.113.7/32`), or a preset `preset:<name>`. The one
  preset is `preset:telegram`, Telegram's published webhook ranges
  (`tables/constants/webhook_source_presets.py`, updated with releases, never fetched at
  runtime). Duplicates are dropped; the limit counts what is left. An IPv4-mapped range
  (`::ffff:203.0.113.0/120`) is stored as its IPv4 range (`203.0.113.0/24`), because the
  webhook service compares a mapped sender as its IPv4 address; a range that is only partly
  mapped (prefix shorter than `/96` overlapping `::ffff:0:0/96`) is refused. An IPv6 zone
  is dropped (`fe80::1%eth0` -> `fe80::1/128`), as the webhook service ignores it when
  matching. A range that covers every address (`0.0.0.0/0`, `::/0`, `::ffff:0:0/96`) is
  refused: that is `any`. This is a usability guard, not a security limit -- two half-ranges
  (`0.0.0.0/1`, `128.0.0.0/1`) still cover every address.

No mode accepts "private addresses only". Behind Docker's port publishing, outside clients
can reach nginx from a private gateway address, and every EpicStaff container is on a
private network, so "private address" does not mean "inside your network". To limit a
trigger to your own network, choose `list` and enter your network's ranges explicitly (for
example `192.168.10.0/24`), within the limits below.

A missing or malformed sender address never passes `list`.

The rules live in `tables/services/webhook_allowed_senders.py`, used by both the trigger
API (`WebhookTriggerNestedSerializer`) and the import (`WebhookTriggerImportSerializer`).
Entries sent with `any` are refused (400), not dropped. An update that omits
`allowed_source_cidrs` keeps the stored entries while the mode stays the same and clears
them when it changes, so switching to `list` needs its entries in the same request. Both
serializers refuse a raw list of more than 200 entries (`BoundedListField`) before any entry
is read, and an error quotes at most the first five offending entries. A preset that a
later release removes stays accepted on a trigger that already stores it, so the trigger
can still be edited; it expands to nothing (logged) and so allows no sender. A preset the
trigger does not store must be known.

Presets are stored by name and expanded only when Django builds the wire config
(`ConverterService`), so a release that updates a preset updates every trigger using it.
`WebhookTriggerConfigData` carries `source_mode` and `allowed_source_cidrs` (plain networks,
presets expanded, deduplicated, parsed strictly). A stored entry that is not a canonical
network is skipped and logged while the config set is built rather than failing it, so one
damaged row cannot stop every trigger's config from being published. A stored `source_mode`
other than `any` or `list` is published as `list` with no networks (logged with the trigger
id), so that trigger refuses every sender until it is saved again. A trigger update that
changes them publishes the config set again (the trigger's `post_save` signal), and the
registry serves the new values with the next set it applies.

**Where the sender address comes from.** Outside requests reach the service only through
nginx, which sends its `$remote_addr` in `X-Real-IP` (`public-routes.snippet.template`) and
never passes a caller's own `X-Real-IP` on. On EpicStaff's server that address follows
`NGINX_REAL_IP_ENABLED` like every other route's: the connection's address, or, with the switch
on and the connection from a proxy in `NGINX_TRUSTED_PROXIES`, the last address of its
`X-Forwarded-For`. For a `list`
trigger the service first requires that the request's TCP peer is nginx, i.e. one of the
addresses `WEBHOOK_TRUSTED_PROXY_HOST` resolves to (`TrustedProxyResolver` in
`app/services/sender_check.py`), and only then judges the sender named in `X-Real-IP`. A
request from any other peer -- another container calling the service directly -- is
refused (`403`, logged as "did not come through the trusted proxy") whatever its own
address, since it could name any sender. The resolved addresses are cached for 10 seconds;
a peer outside them resolves the name again at once (at most once a second, one lookup for
a burst), so nginx recreated with a new address is believed on its first request. With
`WEBHOOK_TRUSTED_PROXY_HOST=none`, or while the name does not resolve (logged once when it
stops resolving), `list` triggers refuse every request; `any` triggers are unaffected. A
lookup that takes longer than 2 seconds counts as failed, so slow DNS cannot hold `list`
requests waiting on it longer than that.

`WEBHOOK_TRUSTED_PROXY_HOST` is not a `.env` setting: `src/docker-compose.yaml` passes the
webhook service `webhook-proxy`, nginx's alias on `webhook-network` defined in the same file.
A deployment that does not use this compose file must set it for the webhook service to its
own proxy's host name; the service does not start without it.

**Limits -- what the check can and cannot tell.**

- The check uses the address nginx reports. Behind a load balancer or reverse proxy it is
  only correct with `NGINX_REAL_IP_ENABLED=true`, that proxy listed in `NGINX_TRUSTED_PROXIES`,
  and the proxy appending the client address to `X-Forwarded-For`
  (`docs/setup/ssl.md`, "Real client addresses"); otherwise every sender looks like that
  proxy, and a list refuses everyone (or, if the proxy's address is listed, accepts everyone).
- Where Docker relays a published port through its own proxy (Docker Desktop, rootless
  Docker or Podman, IPv6 clients on an IPv4 bridge), every outside client reaches nginx
  from the Docker gateway address, so a list cannot tell them apart: it refuses them all
  unless the gateway address is listed, and listing it accepts them all.
- The setting limits senders; it does not replace the secret, and it does not separate
  organizations on one server.
- A range that overlaps the server's own Docker networks (Docker's default pools lie in
  `172.16.0.0/12` and `192.168.0.0/16`) also admits EpicStaff's own containers, which reach
  nginx from those addresses.
- Only requests on `/webhooks/` are checked. A Twilio channel's calls go to the realtime
  service on `/voice/`, which does not apply this setting; Twilio's request signature
  authenticates them.

Webhook Inbound Authentication (`WebhookTriggerAuth`)
------------------------------------------------------

Auth is configured once per `WebhookTrigger`, not per node. Each
`WebhookTrigger` can carry one `WebhookTriggerAuth` row
(`tables.models.webhook_models.WebhookTriggerAuth`, a one-to-one on
`trigger`) that gates every inbound request on that trigger's
routes (`/webhooks/{public_id}/{path}`, and `/webhooks/{path}` while it has the legacy route). There are three fixed strategies
(`WebhookTriggerAuthKind`), each with a code-constant header name
(`WebhookTriggerAuth.HEADER_NAMES`):

- **`webhook`** -- generic `WebhookTriggerNode`s. Header:
  `EPICSTAFF_API_KEY`. User-settable: the client points `auth_secret_id` at
  an existing `Secret` (holding the plaintext key the sender must send back
  in that header) via `WebhookTriggerService.set_trigger_auth_secret`.
- **`telegram`** -- `TelegramTriggerNode`s. Header:
  `X-Telegram-Bot-Api-Secret-Token`. Also user-settable via
  `set_trigger_auth_secret`, but in practice it is normally auto-provisioned
  and kept in sync by `TelegramTriggerService.register_telegram_trigger`
  (which passes the resolved plaintext to Telegram's `setWebhook` as
  `secret_token`); Telegram echoes it back on every update, and the
  `webhook` service compares it against the stored secret. The URL given to
  `setWebhook` is `<WEBHOOK_PUBLIC_BASE_URL>/webhooks/<public_id>/<path>/`. A bot
  registered at the old `<WEBHOOK_PUBLIC_BASE_URL>/webhooks/<path>/` keeps receiving through the
  legacy route; the node's webhook info then reports `is_match: false`, and
  registering it again moves it to the new URL. Nothing re-registers bots on
  upgrade by itself.
- **`twilio`** -- reserved via `set_trigger_auth_secret(kind="twilio")` as a
  bare, secret-less claim on the trigger (it rejects an explicit `secret`
  argument for this kind); the row is filled in once a `TwilioChannel`
  claims the trigger and syncs its own `auth_token_secret` onto it. This
  kind has **no** `src/webhook`-side header check at all
  (`WebhookTriggerAuth.header_name` returns `None` for it) -- Twilio inbound
  requests are authenticated separately, in `src/realtime`, by verifying the
  `X-Twilio-Signature` header against `TwilioChannel.auth_token_secret` (see
  `src/realtime/utils/twilio_signature.py`).

For both user-settable kinds, the resolved plaintext secret must be at
least `AUTH_SECRET_MIN_LENGTH = 32` characters
(`webhook_trigger_service.AUTH_SECRET_MIN_LENGTH`); `telegram` additionally
runs `validate_telegram_secret_token` (1-256 chars, `[A-Za-z0-9_-]` only) on
top of the length check. `set_trigger_auth_secret` also enforces: a trigger's
`kind` can't be changed once set (must delete/recreate the auth row to
switch strategies) and a trigger can only be claimed by nodes/channels of
one kind at a time -- `kind="webhook"` is rejected if a Telegram node is
already attached (and vice versa), and `kind="twilio"` is rejected if either
a webhook or Telegram node is already attached. Cross-type conflicts are
also enforced at the node-attach layer (`trigger_serializers.py`
validation) and orphaned `WebhookTriggerAuth` rows are cleaned up by
signals in `webhook_signals.py`/`telegram_signals.py` when the last node of
a kind is detached.

**Configuring it:** via `/api/webhook-triggers/` (`WebhookTriggerNestedSerializer`
in `tables/serializers/base_serializers.py`), write-only fields
`auth_kind` (`webhook` / `telegram` / `twilio`) and `auth_secret_id` (id of
an existing `Secret`). The read-only nested `auth` object on the trigger
representation exposes `{"kind": ..., "secret_tail": ...}` -- the resolved
secret's plaintext is never returned through the API, only its `tail`
(a truncated preview) via `Secret.tail`.

**Response codes** from the `webhook` service's auth layer: `403` first when
the sender is not allowed (see "Allowed senders"), then `401` when the
trigger has no `WebhookTriggerAuth` configured, or the request's header is
missing or doesn't match the stored secret (fail-closed -- there is no
auth-free passthrough), `400` when the body of an authenticated request is
not a JSON object (the body is read only after authentication). Routing
answers before auth: `404` for a URL no config answers on, `503` with
`Retry-After` before the first config sync, or on the two-configs case above.