# Organization Scoping (resource data isolation)

How the backend keeps one organization's data invisible and unreachable to another. This is the
**data isolation** layer; it is orthogonal to **authorization** (which *verbs* a role may perform —
see `roles_and_permissions.md`). A caller can have permission to create agents yet still be unable
to touch, or even reference, another org's data.

## Active organization

Every resource request carries the active organization in the `X-Organization-Id` header (see
`roles_and_permissions.md` for the header contract). All reads and writes are performed as that org.

## Ownership model

Every org-scoped resource is one of:

- **Strict** — owned by exactly one org (an `org` foreign key). Examples: `Graph`, `AgentDefinition`, `Surface`,
  the config rows (`LLMConfig`, `EmbeddingConfig`, `OpenAIRealtimeConfig`,
  `ElevenLabsRealtimeConfig`, `GeminiRealtimeConfig`), `McpTool`, `SourceCollection`,
  `Label` (built-in tool labels have no org and are visible to every org).
- **Hybrid** — either a **shared built-in** (visible to every org, no owning org) **or** an org's own
  **custom** row (org-private). Examples: `LLMModel` / `EmbeddingModel` (built-ins have
  `is_custom = false`); `PythonCodeTool` (built-ins have `built_in = true`).

## Read isolation

- List endpoints return only the active org's rows — plus the shared built-ins for hybrid resources.
- Fetching another org's row by id returns **404**, indistinguishable from a truly missing id.

## Write / reference isolation

When a write **references another resource by id** (a foreign key, or an id inside a list/string),
the referenced id must resolve within the active org's visibility:

- **strict** target → must be an active-org row;
- **hybrid** target → must be a shared built-in **or** an active-org custom row.

A reference to another org's row is rejected as a validation error —
`Invalid pk "<id>" - object does not exist.` (HTTP 400). Cross-org and non-existent references are
**indistinguishable** (no existence leak), and the write fails atomically, leaving no partial or
orphan row.

Inside the organization, an item the caller's role hides answers the same way: 404 by id, "object does
not exist" as a reference. See [per_entity_permissions.md](per_entity_permissions.md).

This rule is applied uniformly wherever such references appear, including (non-exhaustive):

- **AgentDefinition** — `llm_config`, `fallback_llm_config`, `labels`, and the `surface` of each
  default surface.
- **Surface** — `owner_agent`, `labels`, and each connection's `python_tool` (hybrid), `mcp_tool`
  and `collection`. Exception: a `storage_file` that is not a live file of the active org is
  dropped from the write without an error, so the caller can't tell whether it exists elsewhere.
- **Agent and task nodes** — `agent_definition`, `surface_list`; an agent node's tasks also
  `agent_node` and `context_tasks`.
- **Graph** — `label_ids`.
- **Every graph-child node's `graph` FK** (python/file-extractor/audio/knowledge/task/agent/subgraph/edge/
  start/end/decision-table/classification-decision-table/key-value/human-approval/webhook-trigger/
  telegram-trigger/schedule-trigger/note) is
  scoped, so a node cannot be created under, or repointed (on update) to, another org's graph.
- **Node-id references must live in the same graph** (⇒ same org): `Edge.start_node_id`/`end_node_id`,
  `DecisionTableNode.default_next_node_id`/`next_error_node_id`, and each decision-table condition
  group's `next_node_id`.
- **init-realtime** (`POST /api/init-realtime/`) requires `AGENTS.READ` and an `agent_definition_id` in the active
  org. The `realtime` service's SYSTEM key is exempt: the org is then the agent's own.
- **Configs → model** (hybrid targets — shared built-ins allowed, other orgs' custom rows rejected):
  `LLMConfig.model`, `EmbeddingConfig.model`.
- **Tool connections** (hybrid target): `python_tool` of a surface's `python_tools`.
- **Graph nodes**: `SubGraphNode.subgraph`.
- **Label** — `parent`.
- **Bulk save** (`POST /api/graphs/{pk}/save/`) enforces the same on every referenced entity — see
  `bulk_save/BULK_SAVE_API.md`.
- **Storage / files** — every operation is scoped to the active org (files are keyed by org, gated by
  the `FILES` permission). A flow's Flow files (`storage_file_permissions`, saved with the flow) and
  its nodes' picks name only files of the flow's org: another org's file id is answered like a
  missing one, and at run start a row naming another org's file gives nothing. Cross-org file `move` / `copy` is superadmin-only. See `storage/STORAGE_API_REFERENCE.md`.

## Execution & platform endpoints

Some endpoints expose execution artifacts or platform-wide infrastructure. Their access rules:

- **`GET /api/python-code-result/{execution_id}/`** — needs View on flows, in the active org, and
  answers only the person who started the run; anyone else gets 404. There is no list endpoint.
- **`/api/realtime-session-items/`** — read-only, needs View on voice. An item follows the agent of
  its conversation: an item of an agent the caller cannot view, or of no conversation, is 404.
- **`POST /api/run-python-code/`** — needs Edit on flows, and Edit on the item that owns the code: the
  node's flow, or the Python tool. Code a trigger node owns also needs Run on that flow. The request names
  the code by exactly one of `python_code_id` and `target` (a code slot of a node). Code of
  another org, or of an item the caller cannot view, is rejected like a missing one
  (`Invalid pk … - object does not exist.`, HTTP 400).
- **`GET /api/quickstart/`** — returns `last_config` (the org's most recent quickstart config) scoped
  to the active org; one org never sees another org's quickstart config.

## Example

Active org **A**; org **B** owns `LLMConfig id 42`.

```http
POST /api/agent-definitions/
X-Organization-Id: <A>
{ "name": "my-agent", "llm_config": 42 }

HTTP 400 Bad Request
{
  "type": "client_error",
  "errors": [
    {
      "code": "does_not_exist",
      "detail": "Invalid pk \"42\" - object does not exist.",
      "attr": "llm_config",
      "context": null
    }
  ]
}
```

The same request with an org-A config id (or, for a hybrid target, a shared built-in id) succeeds.
