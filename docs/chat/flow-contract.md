# Chat flow contract

What a flow bound to a chat desk gets when a visitor's message starts it, and what it must
answer. A message from the desk's own bot ([bot API](bot-api.md)) starts the flow the same way,
with the same variables and outputs. The chat service checks the declared names when a desk is saved
(`check_contract`); the values are built by `run_variables()` in
`src/chat/application/orchestrators/conversation.py`.

## Start variables

Sent on every run, whether the start node declares them or not. A flow must declare
`chat_history` and `user_message`.

| Variable | Value |
|---|---|
| `chat_history` | The desk's last `history_window` visitor, bot and operator messages other than this one, oldest first: `[{role, content}]`. A visitor message that answered an action adds `action`, cut to its `type`, `action` and `text` (see below), just as untrusted. On a bot API conversation, messages that waited while a run was in flight are here too, before the reply to that run when they came in during it (see [Queued messages](bot-api.md#queued-messages)). |
| `user_message` | The visitor's text; `""` for a message that is only an action. After queued bot API messages, the newest of them. |
| `action` | The visitor's answer to an offered action, whole (up to `CHAT_ACTION_MAX_BYTES`, e.g. an edited table); `null` for a plain message. Untrusted: the service doesn't check it against the offered actions, so the flow must validate it before acting on it. |
| `chat_extra_data` | The widget's (or bot's) context object, untrusted; `null` when none was sent. |
| `chat_user_id` | The verified customer id on a signed desk; on a bot API conversation, the user id the bot sent (`chat_user_id`), which the desk's bot key vouches for; `null` otherwise. |
| `chat_conversation_id` | The conversation's id, as a string: the same on every run of the conversation. |

### Past actions in `chat_history`

An action can be large (an edited table) and the history goes into every later run, up to
`history_window` times. So in `chat_history` a past action keeps only `type`, `action` and
`text`; its `params`, `tables` and any other key went to the run it started, as that run's
`action` variable, and nowhere else. A flow that needs an earlier table must keep it itself
(for example in a persistent variable).

## End node outputs

Read from the end node's result. The `output_map` must contain `reply`.

| Output | Meaning |
|---|---|
| `reply` | The bot's answer, a non-empty string. Missing or blank: the visitor sees "Something went wrong. A person will reply to you soon." when `request_human` hands the conversation to a person, otherwise "Something went wrong. Please try again later." |
| `actions` | Optional list of actions the widget offers with the reply; a desk's bot gets them in its push and renders them its own way. |
| `request_human` | Optional; `true` hands the conversation to a person, if the desk allows hand-offs. |

## Human approval nodes

A flow with a Human approval node pauses at it until someone answers in EpicStaff or the request
times out. The conversation stays `processing` and the visitor cannot send another message
meanwhile. The widget sees the pause as a `run.paused` event (`paused_at`, `expires_at`, null
when the request never times out) and as `run_pause` in the conversation state. Django sends no
notice when the flow goes on. The reconcile loop notices it within `CHAT_STALE_RUN_AFTER` plus
`CHAT_RECONCILE_INTERVAL` and sends `run.resumed`; a flow that finishes before that sends its
reply and `run.finished` without one. The wait does not count against `CHAT_RUN_TIMEOUT`: each
check that finds the flow waiting restarts the timeout, also when the pause notice was lost.
A request with no timeout holds the conversation until someone answers. The visitor's Stop, a new
chat, or an operator's take over or resolve stops the run and cancels the approval request.
