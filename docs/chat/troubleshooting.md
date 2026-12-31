# Chat service troubleshooting

Logs, from `src/`: `docker compose logs chat` for the chat service, and `logs epicstaff-nginx` /
`logs django_app` for the rest of the stack. Settings are described in
[configuration.md](configuration.md).

## The service refuses to start

- **`required variable X is missing a value`** from compose: `X` is missing or empty in
  `src/.env`. Copy it from `src/.env.example` or regenerate the file with `scripts/envtool.py`;
  use `none` where a value is optional. Compose checks the chat variables even when the `chat`
  profile is off.
- **The container exits with `EnvironmentNotFoundError`** (a variable is missing) or
  **`EnvironmentBlankError`** (`CHAT_DB_PASSWORD`, `DJANGO_API_KEY`, `CHAT_INTERNAL_API_KEY`,
  `CHAT_ENCRYPTION_KEY` or `SECRETS_TRANSPORT_KEY` is empty or `none`).
- **The container exits with a pydantic `ValidationError`** naming the variable. The checks in
  `src/chat/settings.py`:
  - `CHAT_DJANGO_URL`: must be `http(s)://host[:port]` with no path, query or fragment and a
    valid port. Plain http is allowed only for a single-label host (`django_app`, `localhost`)
    or a private or loopback IP.
  - `CHAT_TRUSTED_PROXIES`: comma-separated CIDRs or bare addresses.
  - Durations: whole seconds where required, greater than 0 (`CHAT_RECONCILE_INTERVAL` may be 0).
    Rates must be `<count>/<unit>`.
  - `CHAT_UNCONFIRMED_START_RELEASE` must be longer than `CHAT_DJANGO_TIMEOUT`.
  - Token budgets: 1 to 2147483647, and each `…_DEFAULT` no larger than its `…_MAX`.
  - Conversation lifecycle durations (`CHAT_RESPONSE_TIME_*`, `CHAT_CLOSE_AFTER_*`): whole
    seconds from 60 to 2147483647, and each `…_DEFAULT` no larger than its `…_MAX`.
  - `CHAT_WIDGET_URL`: an absolute https URL (plain http only for a single-label host or a
    private or loopback IP), with no `"`, `<`, `>` or whitespace: it goes into the embed snippet.
  - `CHAT_WIDGET_INTEGRITY`: empty, or one or more space-separated `sha256-`, `sha384-` or
    `sha512-` hashes in standard base64 at their full length. A valid hash that does not match
    the script makes the browser block the widget (an integrity error in the page's console):
    recompute it for the pinned `CHAT_WIDGET_URL`, or leave it empty with the rolling URL.
  - `CHAT_ACTION_MAX_BYTES`, `CHAT_EXTRA_DATA_MAX_BYTES`: plain positive numbers.
- **Migration failure in the log**: `alembic upgrade head` runs before uvicorn. Check that
  `CHAT_DB_*` match the `chatdb` container and that `chatdb` is healthy.
- **`column … does not exist`**, or another schema error, right after an upgrade: the database was
  created by an earlier development build. Its migrations were folded into a single `0001` twice,
  the second time for the conversation lifecycle (closed conversations, desk styles and inactivity
  rules), so a database from before either fold carries a revision number that is in use today but
  has an older schema. No production
  database used those schemas, so nothing in them is worth keeping: empty the database and
  restart `chat`, which creates the schema again.

  ```bash
  docker compose exec chatdb sh -c 'dropdb -U "$POSTGRES_USER" --force "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
  docker compose restart chat
  ```

## 502 on `/chat/…`

EpicStaff's nginx cannot reach `CHAT_UPSTREAM_URL`. Its log names the cause.

- **The `chat` container is not running.** Most often `COMPOSE_PROFILES` in `src/.env` lacks
  `chat` while `CHAT_ENABLED=true`. nginx resolves `chat` at request time through Docker's DNS,
  so it starts fine but answers 502. Add `chat` to `COMPOSE_PROFILES` and run
  `docker compose up -d` again.
- **`CHAT_UPSTREAM_URL` points at a chat service outside this compose project**:
  - The upstream name does not resolve from the nginx container: nginx uses Docker's resolver
    `127.0.0.11`, which forwards to the host's DNS.
  - The port is not reachable.
  - "upstream SSL certificate verify error": the upstream's certificate does not chain to a
    public CA, or the chain is incomplete.

## Error answers

Every error answer is `{type, errors: [{code, detail, attr, context}]}`. The code in the
tables below is `errors[0].code`; a field the error names is in `attr`, and its other data
(a cap's `max`, `retry_after`, a `close_reason`) in `context`.

## Operator API (EpicStaff UI chat pages) errors

| Status / code | Cause |
|---|---|
| 401 `invalid_token` | Django's `/api/auth/introspect/` says the JWT is not active (expired or revoked). Sign in again. |
| 400 `validation_error` | No numeric `X-Organization-Id` header. |
| 404 on every call | The user is not a member of that organization (introspection `org_ids`), or `/api/permissions/me/` answered 403/404. Cross-org access is reported as 404 on purpose. |
| 403 `forbidden`, "chats:… is required" | The user's role lacks that `chats` action, or `/api/permissions/me/` answered 401. Role changes take up to `CHAT_IDENTITY_CACHE_TTL` to apply. The `chats` resource exists in EpicStaff only with `CHAT_ENABLED=true`. |
| 503 `upstream_unavailable` | Django was unreachable, timed out (`CHAT_DJANGO_TIMEOUT`), or answered an unexpected status. A wrong `DJANGO_API_KEY` shows up here, because introspection is a system-key call. The chat log names the path and status. |

## Widget errors on a message

| Status / code | Cause |
|---|---|
| 400 `validation_error`, `errors[0].attr` `action` or `chat_extra_data` | The object is larger than `CHAT_ACTION_MAX_BYTES` / `CHAT_EXTRA_DATA_MAX_BYTES` as compact JSON. The widget reads both limits from the conversation state. |
| 413 | A `/chat/` request body over 1 MiB. Refused by nginx, the answer has no JSON body; refused by the service, it has the error body above. A TLS terminator in front of EpicStaff may have a lower limit of its own. |

## Replies never arrive

1. **The run never started.** The visitor sees "Something went wrong. Please try again later."
   and the chat log shows `run-session failed for conversation … HTTP 400`. The log never holds
   Django's reason. One cause is that the host of `CHAT_CALLBACK_URL` is not allowed: add it to
   EpicStaff's `DJANGO_SESSION_CALLBACK_ALLOWED_HOSTS` (host only, no port) and restart
   `django_app`.
2. **The callback is not delivered.** Ask Django for the session:
   ```bash
   curl -H "X-Api-Key: $DJANGO_API_KEY" -H "X-Organization-Id: <org id>" <EpicStaff origin>/api/sessions/<session id>/
   ```
   `callback_status` is one of:
   - `delivered`: the callback arrived; look further in the chat log.
   - `pending`: Django is still retrying.
   - `failed`: Django gave up.

   For `pending` or `failed`, check that `CHAT_CALLBACK_URL` is reachable from the
   `django_app` container: DNS, firewall, a trusted certificate, and no redirect.
3. **The callback is rejected with 401 `invalid_signature`.** The signed timestamp differs from
   the chat host's clock by more than `CHAT_CALLBACK_MAX_SKEW`. Sync both hosts with NTP.

A lost callback is not fatal. After `CHAT_STALE_RUN_AFTER` the reconcile loop asks Django for
the run's status and applies the result. Replies that keep arriving about that much late mean
callbacks are failing.

## Every visitor is rate-limited together

All visitors get 429 `rate_limited` at once: the service sees one client IP for everyone.

- **The peer is not in `CHAT_TRUSTED_PROXIES`**, so the peer address is used.
- **A load balancer sits in front of EpicStaff's nginx.** nginx appends the address it sees
  connecting to `X-Forwarded-For`, and that is the load balancer's for every visitor, so the last
  entry is the load balancer. List the load balancer in `NGINX_TRUSTED_PROXIES`; it must
  append the client's address to `X-Forwarded-For`. See
  [SSL: real client addresses](../setup/ssl.md#real-client-addresses).

## Conversations return to the bot or close on their own

That is a desk's inactivity rules (Settings → Inactivity in the EpicStaff UI), applied by the
reconcile loop:

- A visitor who waited for a person longer than the desk's response time goes back to the bot,
  which posts the desk's notice (none when the notice is empty), if the desk is set to hand back.
- A Support desk closes a conversation silent for its close-after time (reason `inactive`).
  Ongoing desks never close on their own.

Neither touches test conversations, and the close never touches a conversation without
messages or one whose bot is still answering. With `CHAT_RECONCILE_INTERVAL=0` nothing applies
the rules. A message to a closed conversation answers 409 `conversation_closed`; the widget then
starts a new conversation.

A change to a desk's style or rules applies to all of its conversations on the next passes, not
only to new ones:

- Switching a desk to Support, or shortening its close-after time, closes every conversation
  already silent for longer than that, at up to 500 per pass.
- Switching it to hand back, or shortening its response time, hands back every visitor already
  waiting for longer, however long ago they wrote, each with the notice.

## Telegram

The desk's Telegram connection is described in [telegram.md](telegram.md).

- **Connect answers `telegram_needs_https`.** `CHAT_PUBLIC_BASE_URL` is `http://` or names a
  port Telegram does not post to. Set it to the deployment's public `https://` address (no port,
  or 443, 80, 88, 8443) and restart `chat`.
- **Connect, Reconnect, Disconnect or deleting the desk answers `telegram_change_in_progress`.**
  Another Telegram change of the desk (for a connect or reconnect, also another desk's connect
  of the same bot) is still waiting for Telegram. Nothing was changed; try again in a moment.
- **Connect shows "This bot already sends its updates to another address".** Something else
  (another service, a flow's webhook trigger, another EpicStaff) is the bot's webhook. Press
  **Replace** only when this desk should take the bot over: the other address stops getting its
  messages. A flow trigger set up for the same bot stops firing.
- **The desk shows "Connected to @your_bot" but receives nothing.** A bot has one webhook, and
  something else took it: a flow's Telegram trigger node for the same bot, a bridge script,
  another service or another EpicStaff (or a `deleteWebhook` sent with the token). The
  **Integration** tab checks the bot's webhook with Telegram and says when it does not point at
  this desk, with the address it uses now. Press **Reconnect** to point the bot at the desk
  again; whatever used it then stops getting the bot's messages. If both should get the bot's
  messages, they cannot: use one bot per receiver. Over the API: `GET` and `POST
  /chat/operator/v1/bindings/{id}/telegram/webhook` ([telegram.md](telegram.md#checking-the-webhook-and-reconnecting)).
- **Checking the webhook or Reconnect answers `telegram_token_rejected`.** The stored token was
  revoked or regenerated in @BotFather, or no configured `CHAT_ENCRYPTION_KEY` decrypts it (the
  chat log says so). Put the bot's current token in its secret, then press **Change token** and
  select the secret again.
- **The secret was changed, but the desk still uses the old token.** The desk keeps its own copy.
  Press **Change token** and select the secret again.
- **The secret cannot be selected, or Connect answers `secret_use_forbidden`.** Connecting Telegram
  needs **Read** and **Use** on Secrets. Ask an organization admin to grant them.
- **Connect answers `upstream_unavailable`.** Read the chat log:
  - "No configured SECRETS_TRANSPORT_KEY opens secret …": give `chat` and `django_app` the same key
    and restart both.
  - "HTTP 500 from /api/internal/secrets/sealed-value/": Django could not read the secret, for
    example because `SECRETS_ENCRYPTION_KEY` was replaced; the `django_app` log says why.
  - Otherwise Django was unreachable or timed out.
- **The bot does not answer at all.** Ask Telegram what it sees, with the bot's token:
  `curl https://api.telegram.org/bot<token>/getWebhookInfo` (the **Integration** tab shows the
  same).
  - `url` is not this desk's webhook (the **Integration** tab shows it): something replaced it.
    Press **Reconnect**.
  - `last_error_message` "Wrong response from the webhook: 403 Forbidden": the address nginx
    sees is not in `NGINX_TRUSTED_PROXIES`, so the service takes it for the caller's instead of
    Telegram's ([SSL: real client addresses](../setup/ssl.md#real-client-addresses)). The chat
    log names it: `Telegram update for desk … refused: caller address … is outside Telegram's
    networks`. Behind a tunnel or load balancer, list the proxy's address. On Docker, the
    address nginx sees for a published port is the gateway of one of nginx's networks, and it
    can change when the container is recreated: until it is pinned, list each network's gateway
    (for example `172.20.0.1,172.22.0.1,172.26.0.1`; `docker network inspect` shows them). Do
    this only when nothing but the tunnel or load balancer can reach nginx's published ports
    (block the rest with a firewall): a client reaching them directly comes from that gateway
    too, and can then choose its own address in `X-Forwarded-For`
    ([SSL: behind a load balancer](../setup/ssl.md#behind-a-load-balancer)).
  - `last_error_message` "Wrong response from the webhook: 401 Unauthorized": the secret Telegram
    holds is not this desk's (the bot was connected again elsewhere, the desk was disconnected,
    or a first connect or a switch to this bot answered `telegram_unavailable` after Telegram
    took the webhook, or a reconnect found a pending secret no configured `CHAT_ENCRYPTION_KEY`
    decrypts and its own secret did not reach Telegram). Connect again.
  - A TLS or connection error: `CHAT_PUBLIC_BASE_URL` is not reachable from the internet with a
    certificate Telegram trusts.
- **The bot answers some users and not others.** Messages a desk does not take are dropped
  without a notice: the desk is paused or broken, or the text is over the desk's message length.
  A user over the desk's messages per minute is dropped too, but told "Too many messages. Try
  again in N s." The chat log has `Telegram update for desk … from chat … not taken: <code>`.
  Group chats are never answered.
- **The Integration tab shows "Telegram rejected the bot token".** The token was revoked or
  regenerated in @BotFather. Put the new token in the secret and select it again with **Change
  token**, without disconnecting first: the replies still waiting then go out with it (a
  disconnect drops them). Replies wait for 24 hours and are then dropped.
- **Buttons answer "This button is no longer active."** Only the latest bot reply's buttons
  work, and none while an operator has the conversation.
