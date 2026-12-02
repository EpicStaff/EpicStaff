from drf_spectacular.utils import OpenApiExample, OpenApiResponse

from tables.serializers.model_serializers import (
    TelegramWebhookInfoSerializer,
    WebhookTriggerFlowsSerializer,
)
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

_TRIGGER_NODE_USE_PERMISSION_DESCRIPTION = (
    "Requires Run (USE) on the node's flow besides Edit on it: a trigger node starts "
    "flow runs by itself. Without it the response is 403 "
    "`trigger_nodes_require_use_permission`, naming the flow in `denied_entities`, and "
    "nothing is written."
)

WEBHOOK_TRIGGER_NODE_CREATE = {
    "description": (
        "Auth for this node's inbound webhook is not configured here -- it "
        "lives on the linked `webhook_trigger` (see `/webhook-triggers/`), "
        "not on the node. " + _TRIGGER_NODE_USE_PERMISSION_DESCRIPTION
    ),
}

WEBHOOK_TRIGGER_NODE_UPDATE = {"description": _TRIGGER_NODE_USE_PERMISSION_DESCRIPTION}

WEBHOOK_TRIGGER_NODE_PARTIAL_UPDATE = {"description": _TRIGGER_NODE_USE_PERMISSION_DESCRIPTION}

TELEGRAM_TRIGGER_NODE_WRITE = {"description": _TRIGGER_NODE_USE_PERMISSION_DESCRIPTION}

SCHEDULE_TRIGGER_NODE_WRITE = {"description": _TRIGGER_NODE_USE_PERMISSION_DESCRIPTION}

_WEBHOOK_TRIGGER_AUTH_DESCRIPTION = (
    "`auth_secret_id` sets/updates this trigger's user-settable auth "
    "strategy secret (write-only; the resolved state is echoed back "
    "read-only as `auth`: `{kind, secret_id, secret_tail}`, or null when the trigger "
    "has no auth; `secret_id` and `secret_tail` are null when the auth row has no "
    "secret, e.g. a bare `twilio` reservation. `secret_id` is the id only -- send it "
    "back unchanged as `auth_secret_id` to keep the current secret, which needs no "
    "secrets:USE permission). `auth_kind` picks which "
    "strategy -- `webhook` (`EPICSTAFF_API_KEY`, default if omitted and no "
    "auth exists yet) or `telegram` (`X-Telegram-Bot-Api-Secret-Token`; "
    "must be 1-256 characters using only `A-Z a-z 0-9 _ -`, a constraint "
    "from Telegram's own Bot API). Setting a `telegram` secret immediately "
    "resyncs (re-calls `setWebhook` for) any Telegram trigger nodes already "
    "attached to this trigger. A trigger already used by a Twilio channel "
    "manages its own auth automatically and rejects `auth_secret_id`. "
    "There is no disable toggle: auth is mandatory once a secret is set. "
    "If a `telegram` secret update saves successfully but the immediate "
    "`setWebhook` resync fails for one or more attached nodes (e.g. tunnel "
    "not up yet, Telegram API error), the response still returns 200/201 "
    "with the new secret persisted, plus a `telegram_registration_warning` "
    "string field describing which node(s) failed and that a retry is "
    "needed -- the request is not failed outright since the user's secret "
    "was correctly saved. Changing `path` re-registers the attached Telegram trigger "
    "nodes the same way, with the same warning when that fails. Setting a `telegram` or "
    "`twilio` auth on a trigger that is or becomes direct while `WEBHOOK_PUBLIC_BASE_URL` "
    "is not a public https address is refused with a 400 before anything is saved."
)

_ALLOWED_SENDERS_DESCRIPTION = (
    " `source_mode` limits who may send to the trigger: `any` (default) or `list` (only the "
    "senders in `allowed_source_cidrs`). The webhook service refuses any other sender with "
    '403 `{"detail": "Sender not allowed"}` before it checks the secret. '
    "`allowed_source_cidrs` holds 1-50 distinct entries in `list` mode (a list of more than "
    "200 is refused before any entry is read) and must be empty (or omitted) with `any`, "
    "which stores an empty list. An entry is an IPv4 or IPv6 address or CIDR range, stored "
    "as its network (`10.1.2.3/8` becomes `10.0.0.0/8`, an address gets `/32` or `/128`, "
    "an IPv4-mapped range such as `::ffff:203.0.113.0/120` becomes `203.0.113.0/24`), or a "
    "preset, `preset:telegram` (Telegram's published webhook ranges, kept up to date with "
    "releases). Duplicates are dropped. A range covering every address (`0.0.0.0/0`, "
    "`::/0`) is refused: choose `any` instead. A preset a later release no longer knows "
    "stays accepted on a trigger that already stores it, and allows no sender. Omitting "
    "`allowed_source_cidrs` keeps the stored entries while the mode stays the same and "
    "clears them when it changes. Limits: the sender is the address nginx reports, so "
    "behind a load balancer or reverse proxy the check is only correct when that proxy is "
    "listed in `NGINX_TRUSTED_PROXIES` and adds the client to `X-Forwarded-For`; where "
    "Docker relays the published port through its own proxy (Docker Desktop, rootless "
    "Docker or Podman, IPv6 clients on an IPv4 bridge), every outside client arrives from "
    "the Docker gateway address, so a list refuses them all unless that address is listed, "
    "and listing it accepts them all. The setting limits senders; it does not replace the "
    "secret and does not separate organizations on one server. Only requests on "
    "`/webhooks/` are checked: calls to a Twilio channel that uses the trigger are not."
)

_ONLINE_OFFLINE_DESCRIPTION = (
    " `is_enabled` is the Online / Offline switch: `true` when omitted on create, unchanged "
    "when omitted on update (PUT included). An offline trigger is not served by the webhook "
    "service: both its URLs answer 404, it starts no flow (not even for a request accepted "
    "just before the switch) and its ngrok tunnel is closed. Its path, public id, tunnel "
    "settings, auth and allowed senders are kept, so switching it back on serves the same "
    "URL again -- except that an ngrok tunnel without a `domain` may come back on a new "
    "address (free ngrok plan). While offline, `live_url` and `legacy_url` are null for an "
    "ngrok trigger and unchanged for a direct trigger. Telegram bots are not unregistered: "
    "Telegram gets 404, and updates sent while offline may be delivered once the trigger is "
    "back online, or dropped; the node's webhook-info reports the blocker "
    "`webhook_trigger_offline`. Switching back on registers the attached Telegram nodes "
    "again (a node whose registration is still current is not sent again), so a secret, "
    "path or tunnel address changed while offline reaches Telegram; a failure leaves the "
    "trigger online and is returned as `telegram_registration_warning`. Calls to a Twilio "
    "channel that uses an offline trigger are refused on both providers: the realtime "
    "service answers the call's voice webhook with 404 (Twilio plays its application-error "
    "message and hangs up) and refuses a media stream opened after the switch. It is told "
    "of the switch when it is saved; if that notice is lost, its cached channel config "
    "expires within 60 seconds. `configure-webhook` still sets a phone number's voice URL "
    "while the trigger is offline, if the trigger has a public address (a direct trigger, "
    "or an ngrok one with a `domain`); calls are refused until it is back online. The "
    "recycle bin keeps the value."
)

WEBHOOK_TRIGGER_CREATE = {
    "description": _WEBHOOK_TRIGGER_AUTH_DESCRIPTION
    + _ALLOWED_SENDERS_DESCRIPTION
    + _ONLINE_OFFLINE_DESCRIPTION
}

_ATTACHED_TRIGGER_USE_DESCRIPTION = (
    " Updating a trigger that a live webhook or Telegram trigger node is attached to "
    "(switching it Online or Offline included) "
    "also requires Run (USE) on every flow holding such a node, since its auth, path, "
    "tunnel or switch decides whether those nodes receive deliveries; without it the "
    "response is 403 `trigger_nodes_require_use_permission` and nothing is written. "
    "`denied_entities` names the flows the caller can view, `hidden_denied_count` "
    "counts the others. A trigger with no attached nodes needs only the webhooks "
    "permission."
)

WEBHOOK_TRIGGER_UPDATE = {
    "description": _WEBHOOK_TRIGGER_AUTH_DESCRIPTION
    + _ALLOWED_SENDERS_DESCRIPTION
    + _ONLINE_OFFLINE_DESCRIPTION
    + _ATTACHED_TRIGGER_USE_DESCRIPTION
}

WEBHOOK_TRIGGER_PARTIAL_UPDATE = {
    "description": _WEBHOOK_TRIGGER_AUTH_DESCRIPTION
    + _ALLOWED_SENDERS_DESCRIPTION
    + _ONLINE_OFFLINE_DESCRIPTION
    + _ATTACHED_TRIGGER_USE_DESCRIPTION
}

WEBHOOK_TRIGGER_STOP_LEGACY_URL_POST = {
    "summary": "Stop the trigger answering on its old one-segment URL.",
    "description": (
        "A trigger that existed before webhook URLs carried the trigger's id also answers "
        "on its old URL `<base>/webhooks/<path>` (`legacy_url`, `legacy_path_route: true`). "
        "This ends that for good: the old URL answers 404 once the webhook service has the "
        "new configs, and nothing turns it back on. `live_url` "
        "(`<base>/webhooks/<public_id>/<path>`) keeps working. The Telegram trigger nodes "
        "attached to the trigger are registered again at that URL; when that fails for any "
        "node, the stop still holds and the 200 response carries a "
        "`telegram_registration_warning` naming the nodes to retry. Calling it "
        "again, or on a trigger that never had the old URL, changes nothing, registers "
        "nothing and returns the same 200. Needs update permission on webhooks; a trigger that a live webhook or "
        "Telegram trigger node is attached to also needs USE on flows, as for an update "
        "(403 `trigger_nodes_require_use_permission`). Another organization's trigger is a "
        "404. Takes no body; returns the trigger."
    ),
    "request": None,
}

WEBHOOK_TRIGGER_FLOWS_GET = {
    "summary": "List the flows that hold a trigger node on this webhook trigger.",
    "description": (
        "The live flows of the active organization with at least one live webhook or "
        "Telegram trigger node attached to this trigger -- the trigger nodes that make "
        "updating the trigger require Run on those flows. `flow_count` is the number of "
        "such flows, each counted once. `flows` lists them by name, then id, at most 50, "
        "each by name; `id` is null for a flow the caller cannot view."
    ),
    "responses": {
        200: OpenApiResponse(
            response=WebhookTriggerFlowsSerializer,
            examples=[
                OpenApiExample(
                    "Used by two flows",
                    value={
                        "flow_count": 2,
                        "flows": [
                            {"id": 12, "name": "Inbound orders"},
                            {"id": 7, "name": "Support bot"},
                        ],
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "Caller cannot view one of the flows",
                    value={
                        "flow_count": 2,
                        "flows": [
                            {"id": 12, "name": "Inbound orders"},
                            {"id": None, "name": "Support bot"},
                        ],
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(description="The caller lacks read permission on webhooks."),
        404: OpenApiResponse(description="No such webhook trigger in the active organization."),
    },
}


_TELEGRAM_BOT_KEY_REJECTED_422 = OpenApiResponse(
    description=(
        "Telegram answered 401 (unknown or revoked bot token) or 404 (malformed bot token) "
        "for the node's bot key."
    ),
    examples=[
        OpenApiExample(
            "Bot key rejected",
            value={
                "status_code": 422,
                "code": "telegram_bot_key_rejected",
                "message": (
                    "Telegram rejected this bot key. Check the secret selected as the bot "
                    "key on this node."
                ),
            },
            response_only=True,
            status_codes=["422"],
        ),
    ],
)


TELEGRAM_TRIGGER_NODE_WEBHOOK_INFO_GET = {
    "summary": "Return the webhook URL Telegram has registered for this node's bot key.",
    "description": (
        "Calls Telegram's `getWebhookInfo` for the node's bot key (one attempt, short "
        "timeout) and compares the result with this node's own callback URL "
        "(`<tunnel>/webhooks/<public_id>/<path>/`). A bot still registered at "
        "the old `<tunnel>/webhooks/<path>/` reports `is_match: false`; registering it again "
        "moves it to the new URL. Telegram keeps only the last `setWebhook` URL "
        "per bot key, so when several Telegram trigger nodes share a key only one of "
        "them receives messages -- `is_match: false` flags a node that is not it. "
        "`registered_url` is null when Telegram has no webhook set. `expected_url` is "
        "null when the node has no webhook trigger, the trigger is in the recycle bin, has no tunnel "
        "provider, is a direct trigger while `WEBHOOK_PUBLIC_BASE_URL` is not a public "
        "https address, is an offline ngrok trigger, or its tunnel URL is not currently "
        "available (an offline direct trigger keeps its address). `is_match` is false when Telegram has no webhook set, and null "
        "only when `expected_url` is null (the match cannot be determined); the "
        "comparison ignores a trailing slash. `last_error_date` is ISO-8601 UTC. "
        "`registration_blocker` is `{code, message}` when this node's configuration makes "
        "registration impossible (checked without calling Telegram, by the same rules "
        "registration applies), else null. Codes: `bot_key_in_recycle_bin` (then "
        "Telegram is not asked, so its fields are null), `no_webhook_trigger`, "
        "`webhook_trigger_in_recycle_bin`, `webhook_trigger_offline` (the trigger is switched "
        "Offline, so the webhook service answers Telegram 404; reported after "
        "`webhook_trigger_in_recycle_bin`), `no_tunnel_provider`, `public_url_not_https`, `auth_kind_conflict`, "
        "`no_telegram_secret`, `invalid_telegram_secret`, `unresolvable_telegram_secret` "
        "(`no_bot_key` is answered with the 400 below instead). The bot key is never "
        "returned."
    ),
    "responses": {
        200: TelegramWebhookInfoSerializer,
        400: OpenApiResponse(
            description="The node has no bot key configured.",
            examples=[
                OpenApiExample(
                    "No bot key",
                    value={
                        "status_code": 400,
                        "code": "telegram_bot_key_not_configured",
                        "message": "This Telegram trigger node has no bot key configured.",
                    },
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(description="The caller lacks read permission on flows."),
        404: OpenApiResponse(description="No such node in the active organization."),
        500: OpenApiResponse(
            description="The node's bot key secret could not be resolved (missing or not decryptable, e.g. after an encryption key rotation)."
        ),
        422: _TELEGRAM_BOT_KEY_REJECTED_422,
        502: OpenApiResponse(
            description=(
                "Telegram was unreachable, answered another non-2xx (401/404 are the 422 "
                "above), or answered `ok: false`."
            ),
            examples=[
                OpenApiExample(
                    "Telegram unavailable",
                    value={
                        "status_code": 502,
                        "code": "telegram_webhook_info_unavailable",
                        "message": "Could not fetch webhook info from Telegram.",
                    },
                    response_only=True,
                    status_codes=["502"],
                ),
            ],
        ),
    },
}


TELEGRAM_TRIGGER_NODE_REGISTER_WEBHOOK_POST = {
    "summary": "Register this node's webhook with Telegram now, taking over the bot key.",
    "description": (
        "Sends Telegram `setWebhook` for this node's callback URL even when EpicStaff "
        "believes it is already registered, overriding a URL another trigger sharing the "
        "bot key holds. A flow save only re-saves changed nodes, so this is how an "
        "unchanged node is re-registered. Takes no request body. On success the response "
        "is the same object as `GET .../webhook-info/`, read from Telegram after the "
        "registration. Configuration problems are checked first, without calling "
        "Telegram. Error messages are fixed text; the bot key is never returned."
    ),
    "request": None,
    "responses": {
        200: TelegramWebhookInfoSerializer,
        400: OpenApiResponse(
            description="The node has no bot key configured.",
            examples=[
                OpenApiExample(
                    "No bot key",
                    value={
                        "status_code": 400,
                        "code": "telegram_bot_key_not_configured",
                        "message": "This Telegram trigger node has no bot key configured.",
                    },
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            description=(
                "The caller lacks Edit, or Run (`trigger_nodes_require_use_permission`), "
                "on the node's flow."
            )
        ),
        404: OpenApiResponse(description="No such node in the active organization."),
        409: OpenApiResponse(
            description=(
                "The node's configuration makes registration impossible. "
                "`registration_blocker` has the same shape and codes as in webhook-info."
            ),
            examples=[
                OpenApiExample(
                    "No Telegram secret on the trigger",
                    value={
                        "status_code": 409,
                        "code": "telegram_registration_blocked",
                        "message": (
                            "This node's configuration does not allow registering its webhook."
                        ),
                        "registration_blocker": {
                            "code": "no_telegram_secret",
                            "message": (
                                "No Telegram secret configured for this webhook trigger. Set "
                                "one via the trigger's `auth_secret_id` before registering."
                            ),
                        },
                    },
                    response_only=True,
                    status_codes=["409"],
                ),
            ],
        ),
        500: OpenApiResponse(
            description="The node's bot key secret could not be resolved (missing or not decryptable)."
        ),
        503: OpenApiResponse(
            description="The trigger's tunnel URL is not available.",
            examples=[
                OpenApiExample(
                    "Tunnel unavailable",
                    value={
                        "status_code": 503,
                        "code": "telegram_tunnel_unavailable",
                        "message": (
                            "The webhook tunnel is not available yet. Check the trigger's "
                            "tunnel and try again."
                        ),
                    },
                    response_only=True,
                    status_codes=["503"],
                ),
            ],
        ),
        422: _TELEGRAM_BOT_KEY_REJECTED_422,
        502: OpenApiResponse(
            description=(
                "Telegram was unreachable or rejected the registration (one attempt; "
                "the user can retry). If registration succeeds but the follow-up "
                "webhook-info read fails, the response is still 200, built from what "
                "`setWebhook` confirmed."
            ),
            examples=[
                OpenApiExample(
                    "Registration failed",
                    value={
                        "status_code": 502,
                        "code": "telegram_registration_failed",
                        "message": (
                            "Telegram could not register the webhook. Check the panel "
                            "status and try again."
                        ),
                    },
                    response_only=True,
                    status_codes=["502"],
                ),
            ],
        ),
    },
}
