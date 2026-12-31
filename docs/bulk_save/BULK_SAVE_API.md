# Bulk Save Flow — API Reference

## Overview

`POST /api/graphs/{pk}/save/`

This endpoint is the single write surface for the entire graph canvas. A single request can create new nodes, update existing ones, connect them with edges, and delete obsolete entities — all atomically. Nothing is written to the database unless every entity in the request passes validation.

---

## Key Concepts

### `id` vs `temp_id`

Every entity in the payload follows a simple rule to distinguish creates from updates:

| Field present | Meaning |
|---|---|
| No `id` (or `id: null`) | **Create** a new record |
| `id: <integer>` | **Update** the existing record with that database id |

`temp_id` is a completely separate concept. It is a client-generated UUID that you assign to a **new** node so that edges in the **same request** can reference it before the node has been written to the database and received a real id.

- `temp_id` is wire-only. It is stripped before any database write and is never stored.
- A `temp_id` must be a valid UUID.
- You only need `temp_id` on a node when an edge in the same request must point to that node.
- If both `id` and `temp_id` are supplied on the same node, the node is updated by its `id`; edges in the same request may still reference it by that `temp_id`.

---

## Request

**Method:** `POST`
**URL:** `/api/graphs/{pk}/save/`
**Content-Type:** `application/json`

### Top-Level Payload Shape

`save_version` is required: the flow's current `save_version` (an integer), as `GET /api/graphs/{pk}/` returns it. When the flow changed since then, the request fails with HTTP 409 `graph_version_conflict` and nothing is written (see [Save version](#save-version)).

All other keys are optional. Omitting one or passing an empty list for it means "no changes for this type." The one exception is `storage_file_permissions` (see [Flow files](#flow-files-storage_file_permissions)): left out, the flow's rows stay as they are; sent, it is the whole list, so an empty list removes every row.

```json
{
  "save_version": 7,

  "task_node_list":                [],
  "agent_node_list":               [],
  "python_node_list":              [],
  "file_extractor_node_list":      [],
  "key_value_node_list":           [],
  "audio_transcription_node_list": [],
  "start_node_list":               [],
  "end_node_list":                 [],
  "subgraph_node_list":            [],
  "decision_table_node_list":      [],
  "classification_decision_table_node_list": [],
  "graph_note_list":               [],
  "knowledge_node_list":           [],
  "human_approval_node_list":      [],
  "webhook_trigger_node_list":     [],
  "telegram_trigger_node_list":    [],
  "schedule_trigger_node_list":    [],

  "edge_list":              [],

  "storage_file_permissions": [{ "storage_file": 31, "actions": ["list", "read"] }],

  "deleted": {
    "task_node_ids":                [],
    "agent_node_ids":               [],
    "python_node_ids":              [],
    "file_extractor_node_ids":      [],
    "key_value_node_ids":           [],
    "audio_transcription_node_ids": [],
    "start_node_ids":               [],
    "end_node_ids":                 [],
    "subgraph_node_ids":            [],
    "decision_table_node_ids":      [],
    "classification_decision_table_node_ids": [],
    "graph_note_ids":               [],
    "knowledge_node_ids":           [],
    "human_approval_node_ids":      [],
    "webhook_trigger_node_ids":     [],
    "telegram_trigger_node_ids":    [],
    "schedule_trigger_node_ids":    [],
    "edge_ids":                     []
  },

  "stop_waiting_sessions": false
}
```

`stop_waiting_sessions: true` agrees that the save stops the flow's sessions that wait for a human approval; without it such a save is refused (see HTTP 409 below).

### Node List Items

Each item in any `*_node_list` array mirrors the payload of the corresponding single-node create/update endpoint, with these extra fields. An item's `graph` is ignored: the server always uses the flow in the URL.

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | integer | No | Omit (or send `null`) to create. Pass the DB id to update. |
| `temp_id` | UUID string | No | Client-assigned UUID for new nodes. Used only so edges and routing fields in this same request can reference the node. Never stored. |
| `uuid` | UUID string | No | The node's stable identity, unique in the flow. Generated when omitted on create; cannot be changed on update. |
| `node_number_hint` | integer | No | The `#N` badge the editor showed for a new node. Only orders the nodes created in one save. Never stored. |

All other fields follow the respective node serializer rules. See per-node notes below.

### Edge List Items (`edge_list`)

Regular edges connect two nodes. Each endpoint (start / end) is referenced by **exactly one** of a real db id or a temp id.

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | integer | No | Omit to create a new edge; include to update an existing one. |
| `graph` | integer | No | Ignored: the server always uses the flow in the URL. |
| `start_node_id` | integer | Conditional | Real DB id of the start node. Required if `start_temp_id` is absent. |
| `start_temp_id` | UUID string | Conditional | `temp_id` of a new node in this same request. Required if `start_node_id` is absent. |
| `end_node_id` | integer | Conditional | Real DB id of the end node. Required if `end_temp_id` is absent. |
| `end_temp_id` | UUID string | Conditional | `temp_id` of a new node in this same request. Required if `end_node_id` is absent. |

**Rule:** For each end (start and end independently), provide exactly one of the `_node_id` or `_temp_id` variant. Providing both or neither is a validation error.

### `deleted` Object

Every key in `deleted` is optional and defaults to an empty list. Pass a list of integer ids to delete. All ids are validated as belonging to the target graph — an id from a different graph is a validation error.

Edges are always deleted before nodes (to respect foreign key constraints), regardless of the order keys appear in the payload.

---

## Processing Model

The service performs a strict two-pass cycle:

**Pass 1 — Validation (no DB writes):**
1. Validate all deletion ids (must belong to this graph).
2. Validate every item in every node list against its serializer. A node's picks are validated against the rows the save leaves, so a node can pick a row the same save adds.
3. Validate every edge item, including node reference resolution.
4. Validate the entries of `storage_file_permissions`, when sent.
5. Collect all errors across all entity types.

If any error is found anywhere, the entire request is rejected with HTTP 400 and the full error map. No database write occurs.

**Pass 2 — Atomic write (only if Pass 1 is clean):**
1. Delete all requested edges (before nodes).
2. Delete all requested nodes.
3. Write the flow's Flow files (`storage_file_permissions`), when sent, under the delegation ceiling.
4. Save nodes in the order of `NODE_TYPE_REGISTRY`, which populates the `temp_id → real id` map, with their picks.
5. Save edges and the nodes' deferred routing fields (temp references resolved from the map built in step 4).

The entire Pass 2 runs inside a single database transaction, under the organization-wide save lock. A refusal of the delegation ceiling or of the node lock (403, see [Flow files and picks: refusals](#flow-files-and-picks-refusals)) rolls the whole save back.

### Save version

`save_version` is the flow's version the caller read. If the flow was written since, the save is refused with HTTP 409 (`graph_version_conflict`, the current version in `context.current_version`) and nothing is stored: read the flow again and repeat the change.

Every successful save raises the version by one. So does every create, update or delete of a single node, edge, note or agent task through its own endpoint (`/api/pythonnodes/`, `/api/edges/`, `/api/graph-notes/`, …): a script that writes a node that way must read `save_version` again before it saves the flow. Moving a node to another flow raises both flows.

---

## Organization scoping

The endpoint operates within the caller's **active organization** (the `X-Organization-Id`
header, the same contract as every other resource endpoint). The graph in `{pk}` must belong
to the active org; otherwise the request returns `404`.

Every entity the payload **references by id** is validated against the active org, for example:

| Reference | Must resolve to |
|---|---|
| `subgraph_node_list[].subgraph` | a Graph in the active org |
| `webhook_trigger_node_list[].webhook_trigger` | a webhook trigger in the active org |
| `knowledge_node_list[].source_collection` | a source collection in the active org |
| `classification_decision_table_node_list[].default_llm_config` | an LLM config in the active org |

A referenced id that belongs to **another** organization is rejected **exactly like a
non-existent id**: the request fails validation with HTTP 400 and nothing is written.
Existence in another org is never revealed.

A **new** reference also needs a permission on the item: View on an agent, tool, knowledge
source or file, Use on a secret, View and Run on a subflow. An item the caller cannot view is
answered like a non-existent id (400); a viewable one without the permission is
`403 entity_permission_denied`, naming it. A reference the node already holds needs nothing.

Existing-record ids (the `id` field on updates) and all `deleted` ids are likewise scoped to
the target graph — an id from another graph/org is reported as `not found in graph {pk}`.

---

## Flow files (`storage_file_permissions`)

A flow's **Flow files** are the one list of storage files and folders its nodes may use, each with the permissions the flow may use there. Each entry is one row:

| Field | Type | Description |
|---|---|---|
| `storage_file` | integer | The id of a file or folder of the flow's organization. A file is in the list once. |
| `actions` | string[] | Any of `list`, `read`, `update`, `delete` (shown as List, View, Edit, Delete). Only a listed permission is given; an empty list closes the item. A folder row covers everything inside it; an item's own row decides it, else the nearest folder row above it. |

- **Absent = unchanged; present = the whole list.** The rows the list does not name are removed, and the nodes' picks of them with them.
- A row whose file the caller cannot view is never changed by the save, whatever the list says. The flow's `GET` shows such a row as `{"storage_file": null, "actions": [...], "reference_names": {"storage_file": "<name>"}}`; sending it back with `storage_file: null` is ignored. Its id, sent as a number, is answered like an id that does not exist.
- For a file the caller can view, `reference_names.storage_file` in the `GET` is its path (a folder's ending with `/`).
- A change of the rows counts as an edit of the flow (its last edit).

Validation errors (400), with `attr` `storage_file_permissions.<index>.<field>`:

| Mistake | `detail` |
|---|---|
| An entry without `storage_file` | `This field is required.` |
| A file that does not exist, is in the recycle bin, belongs to another organization or that the caller cannot view | `Invalid pk "77" - object does not exist.` |
| The same file twice | `This file is already in the list.` |
| `actions` not a list of the four codes (for example `create`) | `Expected a list of these permissions: list, read, update, delete.` |

## Picks of Flow files on nodes

Five node types pick rows of their flow's Flow files. A pick is the storage file id of the row:

| List key | Pick field(s) | What the node gets from a picked row |
|---|---|---|
| `python_node_list` | `graph_storage_file_permissions` | what the flow's rows give at and under the row |
| `webhook_trigger_node_list` | `graph_storage_file_permissions` | what the flow's rows give at and under the row |
| `classification_decision_table_node_list` | `pre_graph_storage_file_permissions`, `post_graph_storage_file_permissions` (the code before and after, each on its own) | what the flow's rows give at and under the row |
| `file_extractor_node_list` | `graph_storage_file_permissions` | View only |
| `audio_transcription_node_list` | `graph_storage_file_permissions` | View only |

```json
{ "id": 9, "graph": 12, "graph_storage_file_permissions": [31, 34] }
```

- A pick field left out is unchanged; sent, it is the slot's whole list.
- A pick of a file the caller cannot view is never changed by a save. The `GET` shows it as `null` (its name is in the node's `reference_names`); a `null` sent back is ignored.
- A pick of a file that is not a row of the flow (after this save's `storage_file_permissions`), or that the caller cannot view, is a 400 on the pick field, for example `attr` `python_node_list.0.graph_storage_file_permissions`, `detail` `Invalid pk "34" - object does not exist.`
- The picks of one slot must fit one storage credential: about 40 single files. More is `400 temporary_policy_too_large`, "Too many single files — grant their folder instead".

## Flow files and picks: refusals

These checks run on the caller in Pass 2 (the delegation ceiling, `rbac/adr/0008-flow-files-surfaces-and-the-delegation-ceiling.md`). Each answers `403 entity_permission_denied` with `denied_entities` (the files the caller can view) and `has_hidden_denied_entities` in the error's `context`, and rolls the whole save back.

| What the save does | The caller needs | Example `detail` |
|---|---|---|
| Gives a permission the rows did not give: ticks it, or removes a row that kept an item closed under a folder row giving more (unticking needs nothing) | List, View: View; Edit: Edit, and Create on a folder; Delete: Delete — on the file, or on the folder and everything inside it. The error's `attr` is `storage_file_permissions`. | `You can't give this flow Edit on the folder "reports/": your role lacks Edit on something inside it.` |
| A node adds a pick | every permission the node newly gets through it, as for ticking it | `You can't use "reports/" in this node: your role lacks Edit on it or on something inside it.` |
| An agent or task node attaches or removes a surface, or changes its inline surface's file rows or python tools | every permission the node newly gets in this flow (where its surfaces and the Flow files both allow it), and the permissions held back by every deny a surface of the node gives up; newly allowing a python tool needs every permission the node gets | `You can't give this node Edit on the folder "reports/" through its surfaces: your role lacks Edit on something inside it.` |
| A node the caller does not fully hold (what it gets through its picks, or what an agent or task node gets in the flow) changes in anything but its `metadata`, its connections (edges, and the routing fields of a Classification Decision Table) or deletion | all of that node's file access | `You can't change this node: it uses files your role doesn't have full access to.`, then one sentence per permission the caller lacks on a file they can view |

---

## Per-Node Notes

### PythonNode

`python_code` is a **nested object**, not an id. Pass the full code definition inline.

```json
{
  "graph": 12,
  "python_code": {
    "code": "def main(input): return input.upper()",
    "entrypoint": "main"
  },
  "node_name": "my_python_node",
  "input_map": {},
  "output_variable_path": "result",
  "metadata": {}
}
```

### DecisionTableNode

`condition_groups` is a nested list. On **update**, the server replaces all existing condition groups and their conditions wholesale — it does not patch them individually. Passing an empty list `[]`, or omitting the key, removes all groups.

#### Node-Level Routing Fields

| Field | Type | Description |
|---|---|---|
| `default_next_node_id` | integer \| null | Real DB id of the default-path target node. |
| `default_next_node_temp_id` | UUID string \| null | `temp_id` of a new node in this request. Resolved after all nodes are saved. |
| `next_error_node_id` | integer \| null | Real DB id of the error-path target node. |
| `next_error_node_temp_id` | UUID string \| null | `temp_id` of a new node in this request. |

For each pair (`*_node_id` / `*_node_temp_id`), provide **at most one**. Providing both is a validation error. Providing neither leaves the field null.

#### Condition Group Fields

| Field | Type | Required | Description |
|---|---|---|---|
| `group_name` | string | Yes | Unique name within this DTN. |
| `group_type` | string | Yes | `"simple"` or `"complex"`. |
| `order` | integer | No | Display/evaluation order. Default `0`. |
| `expression` | string \| null | No | Expression to evaluate. |
| `manipulation` | string \| null | No | Manipulation to apply. |
| `conditions` | list | No | The group's conditions: `condition_name` (unique within the group), `condition` and `order`. |
| `next_node_id` | integer \| null | No | Real DB id of the target node for this group. |
| `next_node_temp_id` | UUID string \| null | No | `temp_id` of a new node in this request. |

Same mutual-exclusion rule applies: provide at most one of `next_node_id` or `next_node_temp_id` per group.

#### Deferred Routing Resolution

When any routing field uses a `*_temp_id`, the server writes `null` during the initial node save, then resolves all temp references to real DB ids after every node in the request has been created. This works regardless of the order nodes appear in the payload.

#### Example — Create DTN routing to new nodes via temp_id

```json
{
  "save_version": 7,
  "python_node_list": [
    {
      "graph": 12,
      "temp_id": "aaaa0001-0001-0001-0001-aaaaaaaaaaaa",
      "python_code": { "code": "def main(): return 1", "entrypoint": "main" }
    },
    {
      "graph": 12,
      "temp_id": "aaaa0002-0002-0002-0002-aaaaaaaaaaaa",
      "python_code": { "code": "def main(): return 2", "entrypoint": "main" }
    }
  ],
  "decision_table_node_list": [
    {
      "graph": 12,
      "node_name": "router",
      "default_next_node_temp_id": "aaaa0001-0001-0001-0001-aaaaaaaaaaaa",
      "next_error_node_temp_id": "aaaa0002-0002-0002-0002-aaaaaaaaaaaa",
      "condition_groups": [
        {
          "group_name": "high_score",
          "group_type": "simple",
          "order": 0,
          "expression": "score * 2",
          "manipulation": null,
          "next_node_temp_id": "aaaa0001-0001-0001-0001-aaaaaaaaaaaa"
        },
        {
          "group_name": "low_score",
          "group_type": "complex",
          "order": 1,
          "expression": null,
          "manipulation": "round_down",
          "next_node_temp_id": "aaaa0002-0002-0002-0002-aaaaaaaaaaaa"
        }
      ]
    }
  ]
}
```

#### Example — Update DTN, clear groups and reroute default

```json
{
  "save_version": 7,
  "decision_table_node_list": [
    {
      "id": 55,
      "graph": 12,
      "node_name": "router",
      "default_next_node_id": 42,
      "next_error_node_id": null,
      "condition_groups": []
    }
  ]
}
```

### StartNode / EndNode

These have unique-per-graph constraints. Only one of each may exist per graph.

- `StartNode` fields: `graph`, `variables` (JSON, default `{}`), `metadata`.
- `EndNode` fields: `graph`, `output_map` (JSON, defaults to `{"context": "variables"}` if empty), `metadata`.

### GraphNote

Simple canvas annotation. Fields: `graph`, `content` (text), `metadata`.

---

## Responses

### HTTP 200 — Success

Returns the full serialized graph object (same shape as `GET /api/graphs/{pk}/`) reflecting the state after all writes, `storage_file_permissions` and the nodes' picks included. Its `save_version` is the one to send with the next save.

```json
{
  "id": 12,
  "name": "My Flow",
  "task_node_list": [...],
  "python_node_list": [...],
  "edge_list": [...],
  ...
}
```

### HTTP 400 — Validation Error

No database writes have occurred. The body is the error envelope every endpoint answers with:
one item per problem, across every part of the payload that failed.

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "required",
      "detail": "This field is required.",
      "attr": "python_node_list.0.python_code.code",
      "context": null
    },
    {
      "code": "max_length",
      "detail": "Ensure this field has no more than 255 characters.",
      "attr": "classification_decision_table_node_list.3.prompt_configs.1.result_variable",
      "context": null
    },
    {
      "code": "invalid",
      "detail": "Provide exactly one of start_node_id or start_temp_id, not both.",
      "attr": "edge_list.1",
      "context": null
    },
    {
      "code": "invalid",
      "detail": "python_node_ids: IDs [99999] not found in graph 12",
      "attr": "deleted",
      "context": null
    }
  ]
}
```

`attr` is a dotted path into the request payload:

- **A field of a node or edge**: the list key, the item's zero-based position in the submitted
  list, then the field path, with list positions as numbers
  (`classification_decision_table_node_list.3.prompt_configs.1.result_variable`).
- **A node or edge as a whole** (an unknown `id`, a routing reference that resolves nowhere):
  the list key and position alone (`python_node_list.0`, `edge_list.1`).
- **A list as a whole**: the key alone. `deleted` for an id to delete that is not in this graph,
  `edge_list` for an edge naming a real node id that is not in this graph.
- **Nothing**: `attr` is null when no part of the payload can be named, such as a node `uuid`
  taken by another node of the flow at write time.

`code` is DRF's code for a field error (`required`, `blank`, `does_not_exist`, ...), the error's
own code where it has one, and `invalid` for the rest. Read `code` and `attr`; `detail` is text
for people and may change.

### HTTP 403 — Refused

No database writes have occurred. The caller lacks:

- Edit on the flow;
- a file permission the save needs: see [Flow files and picks: refusals](#flow-files-and-picks-refusals);
- the permission a new reference needs (`entity_permission_denied`, see [Organization scoping](#organization-scoping));
- Run on the flow, when the save creates or changes a trigger node (`trigger_nodes_require_use_permission`) or adds or changes the approvers of a Human approval node (`approvers_need_run_permission`; without View on Memberships, `approvers_need_member_view_permission`).

### HTTP 409 — Version Conflict

Returned when `save_version` is not the flow's current one. No database writes have occurred. The error's `code` is `graph_version_conflict` and its `context.current_version` is the current `save_version`. Reload the flow, apply the changes again and save with the new value.

### HTTP 409 — Sessions Waiting for Approval

Returned with the code `waiting_sessions_exist` when sessions of the flow wait for a human approval and the request does not carry `stop_waiting_sessions: true`; `context.count` is their number. No database writes have occurred.

### HTTP 409 — Another Save in Progress

Returned with the code `org_save_in_progress` when another permission-checked save of the organization held the save lock for 10 s. No database writes have occurred. Try again.

### HTTP 404 — Graph Not Found

Returned when `{pk}` does not match any graph of the active organization, or the caller cannot view it.

---

## Examples

### Example 1 — Create a New PythonNode

```json
POST /api/graphs/12/save/

{
  "save_version": 7,
  "python_node_list": [
    {
      "graph": 12,
      "python_code": {
        "code": "def main(input): return input.strip()",
        "entrypoint": "main"
      },
      "node_name": "text_cleaner",
      "input_map": { "input": "variables.raw_text" },
      "output_variable_path": "cleaned_text",
      "metadata": { "position": { "x": 300, "y": 200 } }
    }
  ]
}
```

No `id` is present, so a new `PythonNode` and its associated `PythonCode` record are created.

---

### Example 2 — Update an Existing SubGraphNode

```json
POST /api/graphs/12/save/

{
  "save_version": 7,
  "subgraph_node_list": [
    {
      "id": 5,
      "graph": 12,
      "subgraph": 7,
      "node_name": "support_subflow",
      "input_map": { "ticket": "variables.ticket_text" },
      "output_variable_path": "subflow_result",
      "metadata": { "position": { "x": 600, "y": 200 } }
    }
  ]
}
```

`id: 5` is present, so the server finds the existing `SubGraphNode` with that id (scoped to graph 12) and updates it. `subgraph` is a plain pk reference — the referenced flow is never cloned.

---

### Example 3 — Delete Nodes and Edges

```json
POST /api/graphs/12/save/

{
  "save_version": 7,
  "deleted": {
    "edge_ids": [14, 15],
    "python_node_ids": [9]
  }
}
```

Edges 14 and 15 are deleted first (before the node), then `PythonNode` 9 is deleted. All three ids must belong to graph 12 or the entire request is rejected.

---

### Example 4 — Create a New Node and Wire an Edge to It in One Request

This is the primary use case for `temp_id`. The frontend assigns a UUID to the new node so the edge can reference it before the node has a real database id.

```json
POST /api/graphs/12/save/

{
  "save_version": 7,
  "python_node_list": [
    {
      "graph": 12,
      "temp_id": "aaaabbbb-1111-2222-3333-000000000001",
      "python_code": {
        "code": "def main(text): return text.lower()",
        "entrypoint": "main"
      },
      "node_name": "lowercaser",
      "input_map": {},
      "output_variable_path": null,
      "metadata": { "position": { "x": 500, "y": 100 } }
    }
  ],
  "edge_list": [
    {
      "graph": 12,
      "start_node_id": 1,
      "end_temp_id": "aaaabbbb-1111-2222-3333-000000000001"
    }
  ]
}
```

The server saves the `PythonNode` first, maps `temp_id → real_id`, then writes the edge using the real id. The `temp_id` is never stored.

The `start_node_id: 1` in the edge references an already-existing node (e.g. the `StartNode`), so no `start_temp_id` is needed for that end.

---

### Example 5 — Combined Create, Update, and Delete in One Request

```json
POST /api/graphs/12/save/

{
  "save_version": 7,
  "python_node_list": [
    {
      "graph": 12,
      "python_code": {
        "code": "def main(): return 'hello'",
        "entrypoint": "main"
      },
      "node_name": "greeter",
      "metadata": { "position": { "x": 200, "y": 300 } }
    }
  ],
  "subgraph_node_list": [
    {
      "id": 5,
      "graph": 12,
      "subgraph": 3,
      "node_name": "subflow_renamed",
      "input_map": {},
      "output_variable_path": null,
      "metadata": { "position": { "x": 600, "y": 300 } }
    }
  ],
  "deleted": {
    "python_node_ids": [9],
    "edge_ids": [14]
  }
}
```

In one atomic transaction this request:
1. Deletes edge 14 and `PythonNode` 9.
2. Creates a new `PythonNode` ("greeter").
3. Updates `SubGraphNode` 5 with a new name.

If any of the three operations fail validation, none of the writes happen.

---

## Error Scenarios and Common Mistakes

Each row shows the `attr` and `detail` of the error item it produces, for an item at position 0.

| Mistake | `attr` | `detail` |
|---|---|---|
| Sending `id` that does not exist in this graph | `python_node_list.0` | `id=99999 not found in graph 12` |
| Referencing another org's `subgraph` / `llm_config` | `subgraph_node_list.0.subgraph` | `Invalid pk "77" - object does not exist.` |
| Sending both `start_node_id` and `start_temp_id` on the same edge | `edge_list.0` | `Provide exactly one of start_node_id or start_temp_id, not both.` |
| `start_temp_id` value not matching any `temp_id` in the node lists | `edge_list.0` | `start_temp_id='...' does not match any temp_id in the node lists of this request.` |
| Deleting a node id that belongs to a different graph | `deleted` | `python_node_ids: IDs [42] not found in graph 12` |
| Declaring or changing the secrets of a node's code (`python_code.secret_ids`; also the Telegram trigger node's `telegram_bot_api_key_secret_id`) without the `Use` permission on Secrets. A resend of the stored value is free, and so is editing `code` or the virtual environment (`venv_id`) | `python_node_list.0.python_code.secret_ids` | `Changing the secrets referenced here requires the "Use" permission on Secrets. ...` |
| Missing required nested field (e.g. `python_code.code`) | `python_node_list.0.python_code.code` | `This field is required.` |
| DTN: both `default_next_node_id` and `default_next_node_temp_id` provided | `decision_table_node_list.0` | `Provide at most one of default_next_node_id or default_next_node_temp_id, not both.` |
| DTN: `default_next_node_temp_id` not matching any `temp_id` in node lists | `decision_table_node_list.0` | `default_next_node_temp_id='...' does not match any temp_id in the node lists of this request.` |
| DTN: condition group `next_node_temp_id` not matching any `temp_id` | `decision_table_node_list.0` | `condition_groups[0]: next_node_temp_id='...' does not match any temp_id ...` |
| DTN / CDT: `default_next_node_id` or `next_error_node_id` references a node outside this graph (nonexistent, soft-deleted, or in another graph or organization) | `decision_table_node_list.0.default_next_node_id` | `Invalid pk "99999" - object does not exist.` |
| DTN / CDT: a condition group's `next_node_id` references a node outside this graph | `decision_table_node_list.0` (or `classification_decision_table_node_list.0`) | `Decision table routing references node IDs not found in this graph: [99999]` |
| CDT: a condition group value of the wrong type (e.g. `"order": "first"`) | `classification_decision_table_node_list.0.condition_groups.0.order` | `A valid integer is required.` |
| CDT: a `sections[].id` that belongs to another node (soft-deleted or not) | `classification_decision_table_node_list.0` | `Section <uuid> already belongs to another node.` |
| Edge `start_node_id` / `end_node_id` references a node outside this graph | `edge_list` | `Edge references node IDs not found in this graph: [99999]` |

---

## Atomicity Guarantee

All database writes for a single request execute inside one database transaction. If any write fails at the ORM level after validation has passed, the transaction is rolled back. The two-pass design means ORM-level failures are extremely rare — by the time writes begin, all data has already been validated.

---

## Key Files

| File | Description |
|---|---|
| `tables/views/model_view_sets.py` | `GraphViewSet.save_flow` action — HTTP boundary, input validation, success response |
| `tables/serializers/graph_bulk_save_serializers.py` | `GraphBulkSaveInputSerializer`, per-node bulk serializers, `EdgeBulkSerializer`, `DeletedEntitiesSerializer` |
| `tables/services/graph_bulk_save_service/service.py` | `GraphBulkSaveService` — two-pass validation and atomic write orchestration |
| `tables/services/machine_file_access/flow_file_save.py` | `FlowFileSave` — validates and writes `storage_file_permissions` |
| `tables/services/machine_file_access/flow_file_pick_save.py` | `FlowFilePickSave` — validates and writes the nodes' picks |
| `tables/services/machine_file_access/node_lock.py` | `NodeFileAccessLock` — the node lock |
| `tables/services/graph_bulk_save_service/registry.py` | `NODE_TYPE_REGISTRY` — single source of truth mapping list keys, delete keys, models, and serializers |
| `tables/services/graph_bulk_save_service/factories/` | `NodeSaveableFactory` ABC, `DefaultNodeSaveableFactory`, and one factory per node type with nested data or routing (`DecisionTableNodeSaveableFactory`, …) |
| `tables/services/graph_bulk_save_service/saveables.py` | Saveable wrapper classes for deferred node and edge writes; temp_id resolution |
| `tables/models/graph_models.py` | All graph model definitions (`TaskNode`, `AgentNode`, `PythonNode`, `Edge`, etc.) |
| `tables/exceptions.py` | `BulkSaveValidationError` — raised by the service, rendered by the shared exception handler |
| `tables/swagger_schemas/knowledge_schemas/graph_bulk_save_schemas.py` | Swagger/OpenAPI schema definition for the endpoint |
| `tests/api_tests/bulk_save_test/test_bulk_save.py` | Integration tests covering create, update, delete, temp_id edge wiring, and error cases |
