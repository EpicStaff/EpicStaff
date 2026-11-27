🛠️ Webhook Developer Guide
This guide covers the technical architecture and maintenance of the webhook system.

System Architecture
The webhook system is a three-part architecture that decouples the public-facing receiver from the internal graph execution.

Django Application (The "Core"):

Purpose: The main platform where users build graphs.

Components:


NgrokWebhookConfig (model): Defines custom Ngrok tunnel settings including name, `auth_token_secret` (a `ForeignKey` to `Secret`, `on_delete=SET_NULL` -- the token is never stored as plaintext on this model), domain, and region.



WebhookTrigger / WebhookTriggerNode (models): These link a Graph to the trigger. `WebhookTrigger` itself only has `path` and `provider_type`; the provider's config lives on a separate row pointing back at it -- `NgrokWebhookConfig.trigger` (reverse accessor `trigger.ngrok`) or `DirectWebhookConfig.trigger` (reverse accessor `trigger.direct`), selected by `provider_type`. `DirectWebhookConfig` has no settings of its own: the row only marks the trigger as served on this server's own address, and `WebhookTriggerService.sync_provider_config` creates and removes it so that a trigger always has exactly the row of its provider.

API ViewSets: Exposes CRUD endpoints to manage configurations and triggers (e.g., NgrokWebhookConfigViewSet and /api/webhook-trigger-nodes/).

Management & Signals: The backend registers tunnels dynamically by pushing config data to a Redis channel (REDIS_TUNNEL_CONFIG_CHANNEL) automatically when configurations are saved or deleted.


FastAPI Webhook Service (The "Receiver"):

Purpose: A standalone, lightweight service (run.py, main.py) that receives incoming webhooks from the public internet.


Tunneling (TunnelRegistry): Instead of a single static tunnel, the application uses a TunnelRegistry that listens to the REDIS_TUNNEL_CONFIG_CHANNEL to dynamically register, update, or remove multiple Ngrok tunnels on the fly. The tunnels also include an auto-reconnect background task if they fail.

Providers: every registered config gets a provider from `provider_factory.get_provider`, and the registry treats them alike -- a config's path resolves once its provider has connected. An ngrok config (`NgrokConfigData`, id `ngrok:<org_id>:<path>`) starts a real tunnel and writes its public URL to the `tunnel_urls` Redis hash. A direct config (`DirectConfigData`, id `direct:<org_id>:<path>`) opens nothing: callers reach this server on its own public address through nginx, so `DirectTunnel` only marks the path as served. It has no connection settings, cannot fail to start, and writes no URL to Redis.


Endpoints:

Public route: `@router.post("/webhooks/{custom_path:path}")` (`webhook_routes.handle_webhook`). A trigger's URL is `<base>/webhooks/<public_id>/<path>`, so two organizations can use the same `path`.

- **Public id** (`WebhookTrigger.public_id`): a random UUID per trigger, written in URLs as 32 hex characters with no dashes (`public_id.hex`; the webhook service accepts any case). Generated when the trigger is created (migration `tables/0301` gave every trigger that existed then, live or in the recycle bin, its own) and fixed for its life: a rename, a provider switch and a trip through the recycle bin keep it, and neither the API nor an import can set it -- every URL handed to a sender holds it. An imported trigger is a new trigger and gets a new id, so its URL differs from the source's. The id is public, not a secret: it names the trigger, and the trigger's auth (below) authenticates the sender. The API returns it read-only, in the same hex form.
- **`path`** (`WebhookTrigger.path`): unique among the live triggers of its organization, and never contains `/` (`webhook_path_validator`), so the two URL forms below cannot be confused. It is a routing key chosen by the user, not a numeric trigger or node id.
- **Legacy route** (`WebhookTrigger.legacy_path_route`): triggers that existed before URLs carried the trigger's id also answer on the old one-segment URL `<base>/webhooks/<path>`, so senders configured with it keep working. Migration `tables/0301` set the flag on every trigger that existed then, live or in the recycle bin; a new trigger never gets it, the API cannot set it, and once cleared it is never set again. At most one live trigger per path has it (constraint `unique_live_legacy_webhook_path`). It ends when:
  - the user calls `POST /api/webhook-triggers/{id}/stop-legacy-url/` (see the endpoint below);
  - the trigger's `path` is renamed (the old URL named the old path);
  - the trigger is restored from the recycle bin while another live trigger answers on the same old URL, or the restore had to rename its path (`restore_hooks.end_old_url_unless_still_its_own`).

Routing rules (`TunnelRegistry.resolve_by_path`), on the URL path after `/webhooks/` with surrounding slashes ignored:

| URL path | Reaches |
|---|---|
| `<id>/<path>` | the config whose `public_id` is `<id>` (32 hex characters, any case) and whose `name` is `<path>` |
| `<path>` | only a config with `legacy_path_route` set and that `name` |
| anything else: no segment, an empty segment, an id in another form (with dashes, say), three or more segments | nothing |

Nothing matched -> `404`: an unknown id, the right id with another trigger's path, the right path with another trigger's id, a one-segment URL whose trigger has no legacy route. A route whose config failed to register -> `503` with `Retry-After`. Two configs on one route cannot come from Django's constraints, only from a config set read across a concurrent change (Django reads ngrok and direct configs in two queries, so a trigger switching provider in between is in both); the request is refused with `503` and `Retry-After` rather than routed to either, and the next set resolves it. A change of `public_id` or `legacy_path_route` alone is swapped into the running tunnel's entry; it never restarts an ngrok tunnel.

Public URL lookup: there is no HTTP endpoint for this, and the answer depends on the provider. The lookup gives the base address; `build_webhook_url` / `build_legacy_webhook_url` in `webhook_trigger_service.py` append the route. For an ngrok config Django reads the live public URL out of Redis -- `WebhookTriggerService._get_tunnel_url(config)` does `redis_client.hget(TUNNEL_URLS_HASH_KEY, config.get_redis_key())` against the hash the `webhook` FastAPI service writes to whenever a tunnel comes up; `wait_for_tunnel_url` polls it with a timeout right after a trigger is created. For a direct config the same method returns `settings.WEBHOOK_PUBLIC_BASE_URL` and reads nothing from Redis, so the address is known at once. `get_tunnel_url_for_trigger` is the provider-agnostic wrapper (via `WebhookTrigger.get_active_config()`).

`WEBHOOK_PUBLIC_BASE_URL`: the address of this EpicStaff server as outside services reach it -- scheme, host and, if not the default, port; no path. Only Django reads it, and Django refuses to start on a malformed value. It must be the address nginx answers on: the `webhook` container publishes no port on the host, and `/webhooks/` and `/voice/` exist only in nginx. Twilio's request signature is checked against this exact address, so it must be the one Twilio is given, not an alias of it.

Telegram and Twilio on a direct trigger: both are refused unless `WEBHOOK_PUBLIC_BASE_URL` is a public https address (`tables/services/webhook_reachability.py`). Telegram only delivers to https, and a Twilio call's media stream is always opened as `wss://` on the same host. The check reads the address as text -- https scheme, not `localhost`, not a private or loopback IP, not a single-label or internal name -- and makes no DNS lookup. A plain webhook node has no such requirement, and an ngrok trigger always passes. A Telegram node on a refused trigger reports the registration blocker `public_url_not_https`.

Core Logic: When a POST request hits `/webhooks/{custom_path}`, the `webhook` FastAPI service has **no database access at all** -- there are no Django/DB imports anywhere in it. Routing and auth are resolved purely in-memory / via Redis, and Django only gets involved after the fact:

1. It resolves `custom_path` to a registered tunnel config via `TunnelRegistry.resolve_by_path` -- an in-memory pool of `BaseTunnelConfigData` entries (populated from messages Django publishes on `REDIS_TUNNEL_CONFIG_CHANNEL` whenever a `WebhookTrigger`/tunnel config is saved or deleted), by the routing rules above: each config carries `name` (the path), `public_id` and `legacy_path_route`.
2. The matched config carries a single inbound auth strategy (`config.auth`, resolved from that trigger's `WebhookTriggerAuth` row -- one per `WebhookTrigger`, not per node). It reads the header named by `auth.header_name` and compares it against `auth.secret` with `hmac.compare_digest` (see "Webhook Inbound Authentication" below). If `config.auth` is `None`, or the header is missing/doesn't match -> `401`. There is no auth-free passthrough: every trigger either has auth configured or the request is rejected (fail-closed).
3. Only then it reads the JSON body: a body that is not a JSON object is a `400`.
4. It republishes the payload -- plus the resolved `config_id` (`<provider>:<org_id>:<path>`) and the trigger's `path`, never the URL path with the public id -- to Redis for Django to pick up. No `SessionData`/graph knowledge lives in this service. It answers `{}` instead of the usual body when the trigger's `path` is listed in `WEBHOOK_EMPTY_JSON_PATHS` (comma-separated trigger paths, compared without the public id, so a listed path applies on both URL forms and in every organization).
5. On the Django side, `WebhookTriggerService.handle_webhook_trigger` / `TelegramTriggerService.handle_telegram_trigger` resolve the actual `WebhookTriggerNode` / `TelegramTriggerNode` row(s) by filtering on `webhook_trigger__path` (plus org/provider scoping parsed out of `config_id`), read each matched node's `graph` and `node_name` as the entrypoint, and call `run_session(variables={"trigger_payload": payload}, ...)` (`telegram_payload` for Telegram).

Key Files Summary
run.py: Entrypoint for the FastAPI "Receiver" service.


main.py: FastAPI app factory; sets up the lifespan context to subscribe to Redis tunnel configurations.


tunnel_registry.py: Replaces the old webhook_service.py to maintain a pool of multiple AbstractTunnelProvider instances.



provider_factory.py / ngrok_tunnel.py: Factories and implementation for configuring robust Ngrok connections.

direct_tunnel.py: The provider of a direct webhook, which has no tunnel to open.

What an ngrok tunnel exposes: every tunnel forwards to `NGROK_TARGET_HOST:NGROK_TARGET_PORT`, by default `epicstaff-nginx:8083` -- nginx's webhook tunnel listener (`src/nginx/templates/default.conf.template`). That listener serves only the routes in `tunnel-routes.snippet.template`: `/webhooks/` (this service: generic webhooks and the Telegram callback) and `/voice/` (the realtime service's Twilio call webhook and MediaStream WebSocket). Every other path is a 404, so the tunnel's public URL never exposes EpicStaff's frontend, API, admin or media. It is always plain HTTP, whatever `NGINX_SSL_MODE` (ngrok ends TLS at its edge), it is not published on the host, and with plugins on it refuses the plugins network. Never point a tunnel at nginx's port 80: that is the whole of EpicStaff, for every organization. A new route that an outside service must reach through the tunnel goes into `tunnel-routes.snippet.template`; `src/nginx/tests/check_templates.sh` checks the listener's routes and that its port matches the `NGROK_TARGET_PORT` default.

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

Represents the logical webhook entry, including its path and its associated
tunnel configuration. Served by `WebhookTriggerNestedSerializer`; `ngrok_config`
is set only for an ngrok trigger; a direct trigger has no config to send.

**Fields:**

- **path** *(string, required)*: The trigger's part of its URL, unique among the
  organization's live triggers.
  - Pattern: `^[a-zA-Z0-9]{1}[a-zA-Z0-9-_]*$`
  - Length: 1–255 characters.
- **provider_type** *(string, optional)*: `"ngrok"` or `"direct"`. A direct
  trigger is reached on this server's own public address, with no tunnel.
- **ngrok_config** *(object, optional)*: Required when `provider_type` is
  `"ngrok"`. Nested `NgrokWebhookConfig` fields:
  - **name** *(string, required)*
  - **auth_token_secret_id** *(integer, optional)*: ID of the `Secret` holding
    the ngrok auth token.
  - **domain** *(string, optional)*
  - **region** *(string, optional)*: one of `NgrokWebhookConfig.Region`
    (`us`/`eu`/`ap`), defaults to `eu`.
  Not allowed when `provider_type` is `"direct"`.
- **live_url** *(string, read-only)*: Resolved public webhook URL
  (`{base}/webhooks/{public_id}/{path}`, no trailing slash). For
  ngrok the base is the tunnel's address, and the field is `null` until the
  tunnel is up. For direct the base is `WEBHOOK_PUBLIC_BASE_URL`, available as
  soon as the trigger exists.
- **legacy_url** *(string, read-only)*: The old one-segment URL
  (`{base}/webhooks/{path}`) while the trigger still answers on it, else `null`;
  also `null` whenever `live_url` is.
- **public_id** *(string, read-only)*: The trigger's public id as 32 hex
  characters, the first segment of `live_url`. Fixed; ignored on write.
- **legacy_path_route** *(boolean, read-only)*: Whether the trigger still answers
  on its old URL. Ignored on write.

**Stop the old URL:** `POST /api/webhook-triggers/{id}/stop-legacy-url/`, no body.
Clears `legacy_path_route` and sends the webhook service the configs; the old URL
then answers `404` while `live_url` keeps working, and an ngrok tunnel is not
restarted. Returns `200` with the trigger. A second call, or a call on a trigger
that never had the old URL, changes nothing and returns the same `200`.
Permissions are those of an update: webhooks UPDATE, plus flows USE when a live
webhook or Telegram trigger node is attached (`403`
`trigger_nodes_require_use_permission`). Another organization's trigger is a `404`.

**Example `POST /api/webhook-triggers/` body:**

```json
{
  "path": "myWebhook123",
  "provider_type": "ngrok",
  "ngrok_config": {
    "name": "my-tunnel",
    "auth_token_secret_id": 2,
    "region": "eu"
  }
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
    representation (`id`, `path`, `provider_type`, `ngrok_config`,
    `live_url`, `legacy_url` -- see `WebhookTrigger` fields above).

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
  `setWebhook` is `<tunnel>/webhooks/<public_id>/<path>/`. A bot
  registered at the old `<tunnel>/webhooks/<path>/` keeps receiving through the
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

**Response codes** from the `webhook` service's auth layer: `401` when the
trigger has no `WebhookTriggerAuth` configured, or the request's header is
missing or doesn't match the stored secret (fail-closed -- there is no
auth-free passthrough), `400` when the body of an authenticated request is
not a JSON object (the body is read only after authentication). Routing
answers before auth: `404` for a URL no config answers on, `503` with
`Retry-After` for a config that failed to register, before the first config
sync, or on the transient two-configs case above.