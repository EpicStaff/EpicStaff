# Telegram connector

Connect a chat desk to a Telegram bot. The desk answers the bot's private chats with its flow,
operators take over in the inbox as with the EpicStaff widget, and every reply, operator message
and notice goes back to the Telegram user. No relay of your own: the chat service talks to
Telegram itself.

The flow sees a Telegram chat as any bot conversation (see [flow-contract.md](flow-contract.md)):
`chat_user_id` is the Telegram chat id, as a string.

## Before you start

- **A public HTTPS address.** Telegram posts the bot's updates to the chat service, so
  `CHAT_PUBLIC_BASE_URL` (see [configuration.md](configuration.md)) must be an `https://` address
  reachable from the internet, on a port Telegram posts to: none (443), 443, 80, 88 or 8443.
  Otherwise **Connect** answers `telegram_needs_https` and Telegram is not called.
- **A tunnel or a load balancer in front of EpicStaff** (ngrok, Cloudflare Tunnel, a cloud load
  balancer) must be listed in `NGINX_TRUSTED_PROXIES`, as for webhook triggers
  ([SSL: real client addresses](../setup/ssl.md#real-client-addresses)). The desk accepts updates
  only from Telegram's networks (`149.154.160.0/20`, `91.108.4.0/22`); without that setting the
  service sees the tunnel's address instead of Telegram's, and refuses every update with 403.
- **A bot** from [@BotFather](https://t.me/BotFather) (`/newbot`), with its token saved as a secret
  of your organization (**Settings**, **Secrets**).
- **Permissions on Secrets.** Whoever connects the bot needs **Read** on Secrets to choose the
  secret and **Use** to connect with it, besides `chats:update`. **Disconnect** and **Reconnect**
  do not need them.

## Setup

In the desk's settings, tab **Integration**, **Connect through** **Telegram** (needs
`chats:update`). Picking **Telegram** on a desk with a bot key asks first, then removes the key.

1. Select the secret that holds the bot token and press **Connect**. The chat service gets the
   token from EpicStaff, checks it with Telegram, registers the desk's webhook with a new random
   secret and stores its own copy of the token, encrypted with `CHAT_ENCRYPTION_KEY`. The token is
   never shown.
2. The tab shows **Connected to @your_bot**. Open the bot in Telegram and write to it.

**Change token.** The desk keeps its own copy of the token. It is not linked to the secret:
changing or deleting the secret changes nothing on the desk, and the desk is not listed in the
secret's usage. After you change the secret's value, press **Change token** and select the secret
again.

**A desk uses the bot API or Telegram, never both.** A desk with a bot key cannot connect
Telegram (`bot_api_enabled`): picking **Telegram** on the tab removes the key first. A desk
connected to Telegram cannot create a bot key (`telegram_connected`). One bot serves one desk: a
bot connected to another desk is refused (`telegram_bot_in_use`; the other desk is named only when
it is in your organization).

**The bot already sends its updates elsewhere.** A bot has one webhook. If it already points at
another address (another service, a flow's webhook trigger, another EpicStaff), **Connect**
shows that address and changes nothing. **Replace** points the bot at this desk: the other
address stops receiving the bot's messages. **Cancel** leaves everything as it was. Reconnecting
the desk's own bot is no conflict; it gets a new secret, or, when an earlier reconnect failed,
the secret that one sent (see "A connect cancelled part way" below). Another bot always gets a
new secret. Connecting a desk that already has a bot (the same bot with a new token, or another
bot) starts its delivery status clear. The same bot with a
new token keeps the replies still waiting to be sent, and sends them with the new token. Another
bot drops them (they belong to the old bot's chats), and the old bot's webhook is removed when it
still points at this desk.

**Disconnect** removes the bot's webhook when it still points at this desk (a webhook someone
set since is left alone), erases the token and drops the replies still waiting to be sent. It
succeeds also while Telegram is unreachable. Deleting a desk removes its webhook the same way,
before the desk is gone, and so does deleting its organization in EpicStaff.

One desk's **Connect**, **Disconnect** and delete never run at once, also across chat workers:
while one runs (it may wait for Telegram for up to a minute), a second is refused at once with
409 `telegram_change_in_progress` and changes nothing; try it again in a moment. Two desks
connecting the same bot are kept apart the same way, so only one of them gets it.

## Checking the webhook and reconnecting

**A bot has one webhook.** The desk shows **Connected to @your_bot** as long as it stores the
bot's token, but it receives the bot's messages only while the bot's webhook points at it.
Anything else that registers a webhook for the same bot takes it away from the desk: a flow's
Telegram trigger node, a bridge script, another service or another EpicStaff. So does a
`deleteWebhook` sent with the token. The desk then receives nothing, and nothing tells it so.

The **Integration** tab asks Telegram (`getWebhookInfo`, with the stored token) where the bot
sends its updates and shows whether that is this desk. When it is not, it shows the address
the bot uses now and **Reconnect**. **Reconnect** (needs `chats:update`) registers the desk's
webhook again with the stored token, replacing that address: whatever used it stops getting
the bot's messages (a flow trigger set up for the same bot stops firing). It is a reconnect of
the same bot with **Replace**: the same checks and `telegram_change_in_progress` refusal as
**Connect**, the replies still waiting are kept, the delivery status starts clear, updates
Telegram held for the address it replaces are dropped, and it is recorded in the desk's history
as a change. When the bot already points at this desk, **Reconnect** still registers it again
(with a reconnect's secret, as above), but keeps the updates Telegram holds for it (customers' messages it could
not deliver yet): they arrive once the webhook is registered. **Connect** keeps them the same way.

The operator API, with `chats:update` unless noted:

| Call | Body | Answer |
|---|---|---|
| `POST /chat/operator/v1/bindings/{id}/telegram` | `{secret_id, replace_webhook: false}` | 200, the desk |
| `DELETE /chat/operator/v1/bindings/{id}/telegram` | | 204, also when nothing was connected |
| `GET /chat/operator/v1/bindings/{id}/telegram/webhook` (`chats:read`) | | 200, the bot's webhook (below) |
| `POST /chat/operator/v1/bindings/{id}/telegram/webhook` | | 200, the desk |

Every desk answer has `telegram`: `null`, or `{bot_username, webhook_url, connected_at}`.

The webhook answer is `{url, points_here, pending_update_count, last_error_message,
last_error_at}`: `url` is where the bot sends its updates (empty when nowhere), `points_here`
whether that is the desk's `webhook_url`, and `last_error_message` and `last_error_at` (ISO 8601,
or `null`) Telegram's report of its last failed delivery to `url`. Both calls answer 409
`telegram_not_connected` for a desk without a bot, and `telegram_token_rejected` and
`telegram_unavailable` as **Connect** does (below). A stored token no configured
`CHAT_ENCRYPTION_KEY` decrypts answers `telegram_token_rejected` too (logged as a warning): connect
the bot again by selecting the secret with its token.

## What the user sends

Only private chats are answered; groups, channels and edits are ignored.

| The user sends | The desk |
|---|---|
| Text | Takes it as the user's message: their open conversation, or a new one. |
| A photo, file, video or voice note with a caption | Takes the caption as the message. The file itself is not read. |
| The same without a caption, a sticker | Ignores it. |
| `/start` (also `/start <payload>`, from a `t.me/your_bot?start=<payload>` link) | Takes it like any other text: the user's message to their open conversation, or the first one of a new conversation. Nothing is closed; the flow decides what `/start` means. To start each `/start` in a fresh conversation, connect the bot through your own bridge and call `conversations/end` there (see [bot-api.md](bot-api.md)). |
| A tap on a button | Takes the button's text, and for a flow button its action, as the widget sends a tap. |

As with the bot API, a message sent while the flow is still answering waits for it, and the next
run answers the newest one with the others in its history. A message the desk does not take (the
desk is paused or broken, the text is longer than the desk allows) is dropped without telling the
user.

Over the desk's **messages per minute**, a message or a button tap is dropped too, and the bot
answers it at once with "Too many messages. Try again in N s.", N being the seconds left of the
conversation's one-minute window: as a message for a message, as a short pop-up over the chat for a tap.
Every refused message or tap gets its own answer; nothing of it is stored.

## What the user gets

Each reply of the flow, each operator message and each notice of the desk (for example "Something
went wrong. Please try again later.") is sent as a Telegram message from the bot:

- **Plain text**, exactly as written: no Markdown or HTML formatting.
- An **operator's message** starts with the name the widget shows on it (their alias on the
  desk, else the desk's operator name) on a line of its own: `Support:` and then the text. The
  flow's replies and the desk's notices carry no name.
- A text longer than Telegram's limit of 4096 characters is split into several messages, at a
  line break or a space where it can. The desk counts the limit in UTF-16 units, so an emoji can
  count as two. An operator's name heads only the first one, and counts toward its limit.
- Hand-offs and closes are not sent. A flow or a notice that should tell the user says so in a
  message, as the desk's hand-off notice does: "Something went wrong. A person will reply to you
  soon."

**Buttons.** The flow's `actions` become inline buttons under the reply (under its last part,
when it is split):

| Action | Button |
|---|---|
| `button` with `action` `sendAction` or `sendButtonTextWithParams`, and `prompt` | A button the user taps; the tap is the user's next message. |
| `link` with an `http(s)` `params.url` | A button that opens the link. |
| Anything else (forms, tables, date pickers, host actions) | Not shown: Telegram has nothing to show it with. |

Actions with the same `sequence` share a row (at most 8 per row; more wrap onto the next), other
actions get a row each, and at most 100 buttons are shown. As in the widget, only the buttons of
the conversation's latest bot reply work: a tap on an older one, or after an operator took over,
shows "This button is no longer active." and sends nothing.

When Telegram refuses a reply's buttons (it answers 400, for example for a link it does not take
as a button's address), the reply is sent again once without them: the user gets the text, with no
buttons.

## Delivery and the desk's status

Messages to Telegram go out like the bot API's pushes (see **Delivery rules** in
[bot-api.md](bot-api.md#delivery-rules)): in order per conversation, retried with a backoff for
24 hours, and a split message continues where it stopped.

| Telegram answers | The message is |
|---|---|
| 429 (too many requests) | Retried, no sooner than Telegram asks. |
| 5xx, no answer, a timeout | Retried. |
| 403 (the user blocked the bot), 400 (no such chat) | Dropped. This is one user, not a desk failure: the desk's status stays clear. |
| 401, 404 (the token no longer works, for example revoked in @BotFather) | Retried; the desk shows **Telegram rejected the bot token**. Put the new token in the secret and select it again with **Change token**; the messages still waiting then go out with it. |

The **Integration** tab shows **Delivery failing since ...** while messages fail, as it does for
the bridge; the first one that goes through clears it, and so do disconnecting and connecting
again. A message that was on its way while the desk was disconnected or connected again does not
change the status when Telegram answers it afterwards.

## Errors when connecting or reconnecting

| Status / code | Cause |
|---|---|
| 400 `validation_error`, `attr` `secret_id` | The secret does not hold a token in @BotFather's format (`<digits>:<35 or so characters>`). Telegram is not called. |
| 400 `unknown_secret`, `attr` `secret_id` | Your organization has no such secret, or it is in the recycle bin. |
| 403 `secret_use_forbidden`, `attr` `secret_id` | You do not have **Use** on Secrets in this organization. |
| 400 `telegram_token_rejected`, `attr` `secret_id` | Telegram knows no bot by this token: mistyped, or revoked in @BotFather. |
| 409 `telegram_not_connected` | Checking or reconnecting the webhook of a desk that has no Telegram bot. Connect one first. |
| 409 `telegram_needs_https` | `CHAT_PUBLIC_BASE_URL` is not `https://`, or is on a port Telegram does not post to. |
| 409 `telegram_change_in_progress` | Another **Connect** or **Disconnect** of this desk, its delete, or another desk's **Connect** of the same bot is running. Nothing was changed; try again in a moment. Disconnecting and deleting a desk answer it too, while a **Connect**, **Disconnect** or delete of the same desk runs. |
| 409 `bot_api_enabled` | The desk has a bot key. |
| 409 `telegram_bot_in_use` | Another desk has this bot; `context.desk_name` names it when it is in your organization. |
| 409 `telegram_webhook_conflict` | The bot's webhook points elsewhere: `context.current_url`. Send again with `replace_webhook: true` to take it over. |
| 502 `telegram_unavailable` | Telegram did not answer usefully (unreachable, a timeout, 5xx, 429). The desk's connection was not changed; try again. When the desk already had this bot, Telegram may still have taken the new webhook: the desk then keeps receiving the bot's messages. |
| 503 `upstream_unavailable` | EpicStaff did not hand over the secret: it was unreachable or timed out, it answered with an error (the `django_app` log says why), or the chat service and `django_app` do not have the same `SECRETS_TRANSPORT_KEY`. The chat log says which. The desk was not changed. |

See [troubleshooting.md](troubleshooting.md#telegram) when the bot does not answer.

## Known limits

- **The rate-limit answer is best effort.** It is the webhook's answer to Telegram's update,
  which Telegram carries out on the bot's behalf; it is not queued with the desk's other messages.
  The desk does not learn whether Telegram carried it out, so a failure is neither retried nor
  logged. It can arrive before a reply still waiting to be sent, and it is not stored in the
  conversation, so operators do not see it. For a tap it is a short pop-up, not a message in the
  chat.
- **A bot switch that fails to store.** Connecting a desk to another bot removes the old bot's
  webhook before the new connection is stored. When storing then fails, the desk still shows the
  old bot, which no longer has a webhook. Connect again.
- **A connect cancelled part way.** A first **Connect**, or one that switches the desk to another
  bot, cancelled (the request aborted, the service stopped) or answered 502
  `telegram_unavailable` after Telegram took the new webhook leaves the new bot posting with a
  secret the desk never stored: every update is answered 401. The desk shows what it showed
  before (not connected, or the old bot, which still works). Connect again. Reconnecting the
  bot the desk already has is not affected: the desk keeps the secret it sends as pending (its
  hash, and the secret encrypted with `CHAT_ENCRYPTION_KEY`) until the reconnect is stored, and
  takes it as soon as Telegram presents it. A reconnect retried before then sends that same
  secret again, so Telegram and the desk agree whichever of the attempts Telegram took. Only a
  pending secret no configured `CHAT_ENCRYPTION_KEY` decrypts is replaced by a new one (logged
  as a warning): when Telegram held the old one, updates are answered 401 until a reconnect
  succeeds.
- **A database connection per change.** **Connect**, **Disconnect** and deleting a desk hold one
  database connection while they call Telegram (each call at most 10 seconds); reconnecting the
  bot a desk already has takes a second one for a moment, to note a new secret before Telegram
  is told it. Nothing waits for them: a second change of the same desk is refused at once.
- **A desk changed while its organization is deleted.** Deleting an organization removes the
  webhooks of its Telegram desks, then deletes the desks. A desk connected, or switched to another
  bot, between the two keeps a webhook that points at a desk that no longer exists. Connecting
  that bot to another desk then shows the webhook conflict: press **Replace**. The same goes for
  a webhook Telegram did not remove (unreachable, or all removals not done within 15 seconds):
  the desks are deleted anyway.
