Telegram Trigger API Endpoints
==============================

This document describes the HTTP endpoints used to manage Telegram Trigger nodes
and to synchronize webhook registrations.

1. Manage Telegram Trigger Nodes
--------------------------------

- **Endpoint**: `/api/telegram-trigger-nodes/`  
- **Methods**: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`

Use this endpoint to create and configure a Telegram Trigger node within a
graph. The node receives Telegram updates through its webhook trigger, on the
server's public address (`WEBHOOK_PUBLIC_BASE_URL`), which must be public https.

### 1.1 Create (POST) Request Body

```json
{
  "node_name": "My Telegram Trigger",
  "telegram_bot_api_key_secret_id": 42,
  "graph": 1,
  "fields": [
    {
      "parent": "message",
      "field_name": "text",
      "variable_path": "variables.telegram_data.user_input"
    }
  ],
  "webhook_trigger": 5
}
```

Note: the bot token is never accepted or returned as plaintext. Create a
`Secret` first (holding the actual Telegram bot token), then reference it by
id via `telegram_bot_api_key_secret_id`.

### 1.2 Field Descriptions

- **node_name**: Human‑readable name of the Telegram Trigger node.
- **telegram_bot_api_key_secret_id**: ID of the `Secret` holding the API
  token for the Telegram bot that will receive updates. Maps to the model's
  `telegram_bot_api_key_secret` foreign key (`on_delete=SET_NULL`); the
  plaintext token itself is only ever resolved server-side.
- **graph**: ID of the graph this trigger node belongs to.
- **fields**: List of mapping rules that describe how to extract data from
  the incoming Telegram payload into your graph state.
  - **parent**: Root object in the Telegram payload (for example, `message`).
  - **field_name**: Specific field inside the parent (for example, `text`).
  - **variable_path**: Target path in the graph state
    (for example, `variables.telegram_data.user_input`).
- **webhook_trigger**: ID of the related `WebhookTrigger` object. This links the
  Telegram node to a concrete webhook path and public id. Linking a trigger is
  refused while `WEBHOOK_PUBLIC_BASE_URL` is not a public https address.

### 1.3 Response Details

The bot is registered at `<WEBHOOK_PUBLIC_BASE_URL>/webhooks/<public_id>/<path>/`.
`GET /api/telegram-trigger-nodes/{id}/webhook-info/` reports the registration, and
`POST /api/telegram-trigger-nodes/{id}/register-webhook/` registers the bot again
(the **Register** button in the node's webhook panel).

### 1.4 Inbound Webhook Authentication

You must set the secret before the node can register; EpicStaff does not
generate one. The secret lives on the linked webhook trigger, not on this
endpoint: send `auth_kind: "telegram"` and `auth_secret_id: <secret id>` to
`/api/webhook-triggers/` (create or `PATCH`). In the UI, this is **Auth
Strategy** = **Telegram Node** and **Auth Secret** in the webhook trigger
dialog. The secret value must be 32 to 256 characters long and use only
letters, digits, `_` and `-`; the API refuses another value with 400 on
`auth_secret_id`.

Registering (or resyncing) the node's webhook passes that secret to
Telegram's `setWebhook` as `secret_token`. Telegram sends it back on every
update in the `X-Telegram-Bot-Api-Secret-Token` header, and the `webhook`
service checks it against the trigger's `WebhookTriggerAuth` row
(`kind="telegram"`).

Without a secret the node cannot register. On a node save the refusal ("No
Telegram secret configured for this webhook trigger") is logged and the save
still succeeds. A webhook trigger save that registers its nodes again (setting
the Telegram auth, switching it Online, a new path) names each failed node and
this reason in `telegram_registration_warning`. `POST .../register-webhook/` answers 409
with the blocker `no_telegram_secret`, which `webhook-info` also reports. The `webhook`
service answers 401 to every update on a trigger with no secret. See the
Webhook Developer Guide's "Webhook Inbound Authentication
(`WebhookTriggerAuth`)" section for details.

2. Register Webhooks (Global Sync)
----------------------------------

Webhook trigger registration happens automatically:

- **Automatically**: `WebhookTrigger` and `WebhookTriggerAuth` save/delete
  signals (`webhook_signals.py`) publish the config set with
  `WebhookTriggerService().register_webhooks()` after commit. The
  `TelegramTriggerNode` signals (`telegram_signals.py`) do not publish it
  themselves (a registration that updates the trigger's `WebhookTriggerAuth`
  row publishes it through that row's signal); a save registers the node's bot through
  `TelegramTriggerService().register_telegram_trigger()`, and a delete, or a
  change of the bot key or the trigger, removes the old bot's webhook after
  commit. No HTTP call to EpicStaff is needed for normal operation.
- **Manually** (global re-sync of every organization's webhook triggers): run
  the management command from `src/django_app`:

  ```bash
  python manage.py register_webhooks
  ```

  See `src/django_app/tables/management/commands/register_webhooks.py`.

### 2.1 Behavior

When triggered (automatically via signals, or manually via the management
command):

1. Every live, online `WebhookTrigger` is read from the database.
2. The full set is published on the Redis channel `webhook_trigger_configs`.
3. The webhook service's trigger config listener applies the set to its trigger
   registry, which serves exactly those triggers from then on.