# AgentNode & TaskNode — Session Messages

How AgentNode and TaskNode report execution to the client during a graph/flow
run. Both are normal graph nodes streamed over the session SSE connection as
`event: messages`. Branch on `message_data.message_type`.

- **AgentNode** (`src/crew/services/graph/nodes/agent_node.py`) runs one agent
  over an **ordered list of sub-tasks** (`AgentNodeTask`), dispatched to the
  agent service as `RunType.LIST_OF_TASKS`.
- **TaskNode** (`src/crew/services/graph/nodes/task_node.py`) runs one agent
  over a **single task**, dispatched as `RunType.SINGLE_TASK`.

Producers: `agent_node.py` / `task_node.py` (stream events) and the shared
`BaseNode.run` (`start`/`finish`/`error`). Envelope model:
`src/crew/models/graph_models.py` (`GraphMessage`). Transport details (Redis
channels, SSE endpoint) live in the general session-messages reference; this doc
covers only these two nodes.

## Envelope

Every `messages` event's `data` is:

```jsonc
{
  "session_id": 123,          // Session PK
  "name": "Writer #1 #352",   // emitting node's runtime name: its label, then " #<node id>"
  "execution_order": 7,       // monotonic per-run counter — order the timeline by this
  "timestamp": "2026-07-07T10:56:54.045Z", // ISO-8601 UTC, ms precision
  "uuid": "…",                // unique per message — use as key / dedupe id
  "node_type": "AGENT",       // set on start / finish / error; may be "" on other messages
  "message_data": { "message_type": "…", /* type-specific fields below */ }
}
```

A message read back from the database (history replay on connect) has `created_at`
instead of `timestamp`.

## AgentNode vs TaskNode — the only differences

|                         | AgentNode                                            | TaskNode                          |
|-------------------------|------------------------------------------------------|-----------------------------------|
| stream `message_type`   | `agent_node_stream`                                  | `task_node_stream`                |
| sub-tasks               | 1..N ordered tasks; stream events carry `data.task`  | single task; `data.task` is `null` |
| `finish.output`         | aggregated (last task's text, summed totals)         | the single task's result          |

Lifecycle, `finish`/`error` shape, `stop_reason`, and `token_usage` are
identical between them.

## Message types

### `start`
```jsonc
{ "message_type": "start", "input": <mapped input> }
```
Node began; `input` is the node's mapped input.

### Live activity — `agent_node_stream` / `task_node_stream` (0..N)
```jsonc
{
  "message_type": "agent_node_stream",   // or "task_node_stream"
  "event": "tool_call" | "tool_result" | "task_start" | "task_finish" | "llm_fallback" | "llm_fallback_skipped",
  "step_id": 3,            // monotonic within this node execution
  "is_final": false,       // always false for these
  "agent_id": 12,          // AgentDefinition PK
  "data": {
    // event = "tool_call":   { id, name, arguments, truncated, token_usage }
    // event = "tool_result": { tool_call_id, name, content, is_error, truncated, duration_ms, token_usage }
    // event = "task_finish": { message, truncated, token_usage, iterations, tool_invocations, stop_reason }
    // event = "llm_fallback": { primary, fallback, error_type }
    // event = "llm_fallback_skipped": { message }, no `task`
    "task": { "name": "Task 2", "order": 1 }   // AgentNode only; null for TaskNode
  }
}
```
Streamed as the agent works. `data` is the raw agent-service event
payload. For an AgentNode, `data.task` attributes the event to a
sub-task — **guard for it being null or absent**. `task_start` and `task_finish`
are sent by AgentNode only.

A knowledge search is sent as its own message, `message_type: "extracted_chunks"`,
instead of a `tool_call` / `tool_result` pair. A search that never ran to a report (tool
timeout, invalid arguments, refused) is still sent as that pair.

### `finish`
```jsonc
{
  "message_type": "finish",
  "output": {
    "message": "…final text…",   // AgentNode: last task's text. TaskNode: the task's answer.
    "structured_output": null,   // the parsed answer when the task has an output_schema
    "stop_reason": "completed",  // see "stop_reason values" below
    "iterations": 2,             // AgentNode: summed across sub-tasks
    "tool_invocations": 0,       // AgentNode: summed across sub-tasks
    "token_usage": { "prompt_tokens": 95, "completion_tokens": 55, "total_tokens": 150, … },
    "tasks": [...]               // AgentNode only: each sub-task's own result
  },
  "state": { "variables": {…}, "state_history": [...] },
  "additional_data": {}
}
```
Node completed successfully. `output.message` is what you render.

### `error`
```jsonc
{
  "message_type": "error",
  "error": {
    "code": "llm_rate_limit",      // machine-readable: branch on this, not on the text
    "detail": "…error message…",   // safe to show the user
    "attr": null,                  // always null on a session error
    "context": null                // always null on a session error
  }
}
```
The run failed (LLM error, timeout, or an output schema that could not be
satisfied) — the node raised. `error` is the same item an HTTP error carries in
`errors[]` (foundation `ErrorDetailSchema`). Codes these two nodes send:

| `code` | meaning |
|---|---|
| `llm_auth` | The provider rejected the LLM config's API key. |
| `llm_rate_limit` | The provider's rate limit (or credit) for the model was reached. |
| `llm_context_window` | The prompt is too long for the model. |
| `llm_content_refused` | The provider refused the request because of its content policy. |
| `llm_model_not_found` | The provider has no such model. |
| `llm_timeout` | The provider took too long to answer. |
| `llm_unavailable` | The provider isn't responding. |
| `llm_failed` | Any other failed LLM request. |
| `llm_secret_unreadable` | A sealed secret of the LLM config couldn't be opened; `detail` names the config and field, never the value. |
| `llm_setting_not_accepted` | A setting of the LLM config holds a value that is not accepted; `detail` names the setting and the model, never the value. |
| `agent_timeout` | The agent didn't finish within its time limit. |
| `output_schema_unusable` | The task's output schema can't be used to check the answer (not a JSON Schema, a `$ref` that isn't local, the schema or the answer nested too deeply to check — a `$ref` that loops ends here too — or its check took too long); `detail` says which and never quotes the answer. Not retried. |
| `agent_failed` | The agent failed for a reason with no fact of its own; `detail` is "The agent failed." |
| `agent_task_timeout` | The agent service didn't answer in time. |
| `node_not_configured` | The node has no agent or no tasks chosen, or its agent has no LLM. |
| `refused_placeholder` | An instruction holds a placeholder that is never allowed. |
| `invalid_state_path` | The input map or output path names a state path that can't be read or written. |
| `node_failed` | Anything else, including a failure the agent sent without a `{code, detail}`; `detail` is the fixed `Node "<name>" failed.` and the raw error is only logged. |

The codes from `llm_auth` to `agent_failed` are the agent service's own: crew passes
them on with their `detail` unchanged. Expect new ones as the agent learns to name more
failures, and treat a code you don't know like `node_failed`. Cards saved before the
agent's codes were passed on carry `agent_task_failed` for all of these.

Error cards saved before this shape existed were migrated to an item with code
`unknown`: their old text is the `detail`, or the fixed text "This error was
recorded in an older format." when the old value was not a non-empty string.

A session that fails outside any node (no error card streamed) stores the same
kind of item in its status: `status_data.error`, code `flow_failed`, detail
`The flow failed.`.

## `stop_reason` values (in `finish.output`)

| value | meaning |
|---|---|
| `completed` | Normal completion — the agent returned a final answer and stopped calling tools. |
| `schema_satisfied` | The task had an `output_schema` and the run ended on its own; `message` is a JSON string matching it. |
| `max_iter_reached` | Hit the tool-turn cap (`max_iter`). Partial result. |
| `max_tool_calls_reached` | Hit the tool-call budget (`max_tool_calls`). Agent produced a graceful summary. Partial result. |
| `max_consecutive_failures` | Hit the consecutive tool-failure cap (`max_consecutive_failures`). Agent produced a graceful summary. Partial result. |

With an `output_schema`, a run cut off by a limit keeps that limit's value, not
`schema_satisfied`, even though its `message` (and `structured_output`) still
match the schema. Read `structured_output` to know whether a schema-valid result
exists; read `stop_reason` to know whether the work was finished.

> ⚠️ `completed` **replaced the legacy value `no_tool_calls`**. Update any FE
> code keyed on `no_tool_calls`.

Hard failures (`llm_error`, `timeout`) do **not** appear here — they arrive as an
`error` message instead of `finish`. A run the token budget or a spend limit
refused (`token_budget_reached`, `spend_limit_reached`) sends neither: the session stops.

## Handling rules

- **Lifecycle:** exactly one `start`, then 0..N stream events, then one `finish`
  **or** one `error` (neither when the session is stopped).
- **Order** the timeline by `execution_order`, then `timestamp`; **dedupe** by
  `uuid` (history replay on connect can overlap live events).
- **AgentNode multi-task:** group `agent_node_stream` events by
  `data.task.order` / `data.task.name` for per-sub-task display. `finish.output`
  is the aggregate.
- **Unknown `message_type`:** ignore gracefully — new types may be added.

## Related

- `src/shared/models/agent_service.py` — `StopReason` enum (source of truth for
  the `stop_reason` values above).
- General session-messages reference — all other node/graph/status message types
  and the Redis/SSE transport.
