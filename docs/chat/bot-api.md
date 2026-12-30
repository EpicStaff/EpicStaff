# Chat bot API

Connect your own bot (Telegram, WhatsApp, a support widget of your own...) to a chat desk. Your
bot posts each of its users' messages to the desk; the desk's flow answers with the
conversation's history, operators can take over in the inbox as with the EpicStaff widget, and
every reply, operator message, hand-off and close is pushed, signed, to your bot.

The flow sees a bot conversation exactly as a widget one: same start variables, same outputs
(see [flow-contract.md](flow-contract.md)).

**For Telegram, use the built-in connector** ([telegram.md](telegram.md)): select the
secret that holds the bot's token, and the desk talks to Telegram itself, with no bot of your own
to run. A desk uses either the bot API or Telegram, never both: a desk connected to Telegram
cannot create a bot key (409 `telegram_connected`), and a desk with a bot key cannot connect
Telegram.

## Setup

In the desk's settings, tab **Integration**, **Connect through** **Bridge**. Picking **Bridge** on
a desk connected to Telegram asks first, then disconnects Telegram.

1. **Create bot key.** The key (`cbk_...`) is shown once; store it in your bot's secrets. Only
   its encryption is kept (see `CHAT_ENCRYPTION_KEY` in [configuration.md](configuration.md)).
   **Rotate bot key** replaces it: the old key stops working at once. **Turn off bot API**
   removes it: your bot's calls get 401, the pushes still pending are dropped and the desk's
   delivery failure, if any, is cleared.
2. **Delivery URL**: your bot's HTTPS endpoint for the pushes. It must name a host (not an IP
   address) that resolves only to public addresses. Leave it empty to only send messages: the
   flow still runs and its replies are kept, but nothing is pushed. Clearing it drops the
   pushes still pending and clears the desk's delivery failure, if any.
3. **Allowed senders** (optional): "Only these addresses" lists the IPv4/IPv6 networks your
   bot calls from (1-50; a bare address is its own /32 or /128). Calls from elsewhere get 403.
4. Copy the **Messages endpoint**: `<CHAT_PUBLIC_BASE_URL>/chat/server/v1/bindings/<desk id>/messages`.

The same settings are on the operator API: `delivery_url`, `bot_source_mode` (`any` | `list`)
and `bot_allowed_source_cidrs` on `POST`/`PATCH /chat/operator/v1/bindings`, and
`POST`/`DELETE /chat/operator/v1/bindings/{id}/bot-key` (both need `chats:update`).

## Calling the desk

Every call carries `Authorization: Bearer <bot key>` and a JSON body of at most 1 MiB. Each
call is checked in this order: the key (401), your address against the allowed senders (403),
the desk (410 paused, 503 broken), then the body (400, 413). So a caller without the key only
ever sees the 401, and it is the same response whatever is wrong: no key, a wrong one, another
desk's, an unknown desk or a desk without a key.

Errors use the service's error envelope, `{"type", "errors": [{"code", "detail", "attr",
"context"}]}`, with the field in `attr` on a 400.

### `POST /chat/server/v1/bindings/{binding_id}/messages`

One message of one of your users.

| Field | Rule |
|---|---|
| `chat_user_id` | Required. Your user's id, 1-255 characters, no NUL. The desk keeps one open conversation per user; the flow gets it as `chat_user_id`. |
| `content` | Optional, default `""`. The user's text, at most the desk's message length. |
| `action` | Optional object: the action (button) the user picked, sent to the flow as `action`. At most `CHAT_ACTION_MAX_BYTES` as compact JSON. |
| `chat_extra_data` | Optional object: context for the flow, stored on the conversation; a later message's non-null value replaces it, `{}` clears it. At most `CHAT_EXTRA_DATA_MAX_BYTES`. |

The user's open conversation takes the message; without one, a new one opens. A widget visitor
and a bot user with the same id never share a conversation.

| Status | Body | When |
|---|---|---|
| 202 | `{conversation_id, message_id, state}` | Accepted; `state` below. |
| 400 `validation_error` | `attr` names the field | `chat_user_id` missing, empty, too long or not storable; `action` or `chat_extra_data` over its limit. |
| 401 `invalid_bot_key` | always the same | See above. |
| 403 `sender_not_allowed` | | The key is right, your address is not in the desk's allowed senders. |
| 410 `binding_inactive` | | The desk is paused. |
| 413 `message_too_long` | | `content` empty with no `action`, or longer than the desk allows. |
| 429 `rate_limited` | `context.retry_after`, `Retry-After` header | Over the desk's messages per minute for this conversation. There is no per-address limit: all your users call from your bot's address. |
| 503 `binding_broken` / `flow_unavailable` | | The desk is broken, or its flow is gone or could not be started. Both return the detail "Something went wrong. Please try again later.". Tell them apart by `code`. The message may already be stored: **do not send it again**. There is no idempotency key, so a resend is stored as a second message. A stored one is in the history of the user's next message. |

`state`:

| State | Meaning |
|---|---|
| `processing` | A run of the flow answers it; the reply comes as a push. |
| `queued` | A run was already in flight for this user. The message is kept and answered by the next run (below). |
| `forwarded_to_operator` | A person has the conversation (or is about to); their reply comes as a push. |
| `budget_exhausted` | The desk's turn or token budget is used up: the desk's budget message, or a hand-off, comes as a push. |
| `stopped` | The run was stopped while it started; no reply comes. |

#### Queued messages

Users often send several messages in a row. While a run is in flight, each new message is
stored and answered `queued` rather than refused. The follow-up run starts as soon as the
run's result is committed; the reply to the run before is only queued for its push then. That
one run answers the **newest** queued message: its `user_message` is that message, and the
earlier queued ones are in its `chat_history` with the reply to the run before. If that result
hands the conversation to a person, no run starts: the queued messages wait for the operator.
A run that waits at a Human approval node stays in flight until someone decides in EpicStaff
or the wait times out (with no time limit, it waits for good), and nothing is pushed about the
pause: messages sent meanwhile stay queued.

If the desk is paused or broken by the time the follow-up run would start, the queue is
dropped: the queued messages stay in the conversation, but no run answers them and nothing is
pushed for them. Once the desk takes messages again, the user's next message runs with them in
its `chat_history`.

### `POST /chat/server/v1/bindings/{binding_id}/conversations/end`

Your user starts over (for example Telegram's `/start`). Body `{chat_user_id}`. Closes their
open conversation with reason `ended`, in any mode, also one an operator holds (a
`conversation.closed` push follows). The next message opens a new conversation.

| Status | Body |
|---|---|
| 200 | `{conversation_id}`: the conversation closed, or `null` when the user had none open (calling it again is harmless). |
| 400, 401, 403, 410, 503 | As for messages. |

## Pushes

The desk pushes to its delivery URL, for each of your bot's conversations:

| `type` | `data` | When |
|---|---|---|
| `message.created` | `{message: {id, role, content, actions, created_at}}`; an operator's message also has `visible_name`, the name to show on it | Every bot reply (`assistant`), operator reply (`operator`) and notice (`system`, e.g. "Something went wrong. Please try again later."). Your users' own messages are never pushed. |
| `conversation.mode_changed` | `{mode}`: `bot`, `awaiting_human` or `human` | Every mode change: a hand-off, an operator taking over, a hand-back to the bot. |
| `conversation.closed` | `{reason}`: `resolved`, `ended` or `inactive` | Every close. |

Each push is `POST <delivery URL>` with:

- `Content-Type: application/json`
- `X-Chat-Delivery-Id: <id>`, the body's `id`
- `X-Chat-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256>`, keyed with the bot key, over
  `"<t>."` followed by the raw body bytes. `t` is the time of that attempt.

and the body `{id, type, binding_id, conversation_id, chat_user_id, created_at, data}`.

Verify the signature over the raw body, before parsing it:

```python
import hashlib
import hmac
import time

MAX_SKEW_SECONDS = 300


def is_signed_by_desk(bot_key: str, raw_body: bytes, signature_header: str) -> bool:
    parts = dict(part.split("=", 1) for part in signature_header.split(",") if "=" in part)
    try:
        timestamp = int(parts["t"])
    except (KeyError, ValueError):
        return False
    if abs(time.time() - timestamp) > MAX_SKEW_SECONDS:
        return False
    expected = hmac.new(bot_key.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256)
    return hmac.compare_digest(expected.hexdigest(), parts.get("v1", ""))
```

### Delivery rules

- **Order**: a conversation's pushes arrive in the order they happened; the next one is sent
  only after the one before it was answered or given up. Different conversations do not wait
  for each other, unless your bot fails (see **Retried**).
- **Concurrency**: your desk gets at most 5 concurrent requests, counted over all chat
  workers (`CHAT_WORKERS`), and all desks of one organization together at most 10. Each worker
  has up to 50 pushes in flight. Free slots go by load, not by age: the next one goes to the
  organization, then the desk, with the fewest pushes in flight. A desk whose bot is slow or
  has a long backlog therefore slows only its own organization's pushes, never another
  organization's.
- **At least once**: a push can arrive twice (for example when the service restarts after your
  bot answered). Deduplicate by `id`.
- **Answer 2xx quickly**, within 10 s: handle the push
  after answering if it takes longer.
- **Retried**: no answer in time, a connection error, 408, 429, 5xx and 3xx (redirects are not
  followed), with a backoff from 1 s doubling up to 10 minutes, for 24 hours. Such a failure also pauses **every** push of the desk, in all of its
  conversations, for the same kind of backoff: 1 s after the first failure, doubling with each
  failed retry, up to 10 minutes. After the pause one push is tried. If it is answered (2xx, or
  a 4xx other than 408 and 429), the desk's pushes flow again at once; if it fails, the next
  pause is longer. So a bot that is down gets about one push per pause, not one per conversation.
- **Expired**: a push still unsent after 24 hours is dropped unsent, and the
  desk shows the error `expired`. The conversation's next push follows.
- **Dropped at once**: any other 4xx. The conversation's next push follows.
- The push is signed with the key current when it is sent: after a rotation, pending pushes
  carry the new key's signature.
- The host is resolved again for every push and must still resolve only to public addresses;
  otherwise the push is retried as `blocked_address`.
- The desk dialog shows **Delivery failing since ...** with the last error (`HTTP <status>`,
  `timeout`, `connection_error`, `blocked_address`, or `expired` when a push was dropped
  unsent) while pushes fail or are lost; the first one that goes through clears it.
- A paused desk still sends its pending pushes.

## Example: a self-hosted Telegram bot

The built-in [Telegram connector](telegram.md) does all of this for you. A relay of your own is
for what the connector does not do (formatting, files, groups). If you run one with
`chat_user_id` = the Telegram chat id, as below, you can switch to the connector later and keep
the open conversations: pick **Telegram** on the desk's **Integration** tab (it asks, then
removes the bot key) and connect the bot.

A bot of your own that relays between Telegram and a desk. It needs the bot key, its own
Telegram token and an HTTPS endpoint for the pushes.

1. **A Telegram message** (`message.text` in an update): post it to the messages endpoint with
   `chat_user_id` = the Telegram chat id as a string and `content` = the text.
2. **`/start`**: post `{chat_user_id}` to `conversations/end` first, so the user starts a fresh
   conversation, then send whatever greeting you want.
3. **A `message.created` push**: `sendMessage` to the chat id in `chat_user_id`, with
   `message.content` (prefix `visible_name` on an operator's message, if you like). Answer the
   push with 200 once Telegram accepted it, or 503 to have it retried. A 503 pauses all of the
   desk's pushes for a while, so keep it for failures that would hit every user (Telegram
   down, a rate limit). When Telegram refuses one user for good (for example 403, the user
   blocked the bot), answer 4xx (for example 410): that push is dropped and the others go on.
4. **Actions as buttons**: the shape of `actions` is your flow's. Map the options to an
   `inline_keyboard`. Telegram's `callback_data` holds at most 64 bytes, so put a short id in
   it (the option's id, or an index into the message's actions that you keep for a while), not
   the whole action.
5. **A tapped button** (`callback_query`): look the action up by that short id, call
   `answerCallbackQuery`, and post it to the messages endpoint with the button's label as
   `content` and the action as `action`, in the shape your flow expects. A `prompt` button is
   its text alone, with no `action`. With `content` empty, the desk shows an empty message
   from the user.
6. **`conversation.mode_changed`** to `human` or `awaiting_human`: optionally tell the user a
   person will answer. **`conversation.closed`**: optionally tell them the conversation ended;
   their next message opens a new one.

A message the user sends while the flow is still answering is answered `queued`: nothing to
do, the flow answers it next.
