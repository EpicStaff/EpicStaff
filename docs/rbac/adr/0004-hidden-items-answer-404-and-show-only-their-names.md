---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# A hidden item answers 404; references show its name only

## Context and Problem Statement

With item rules, a person may see a flow that uses an agent they cannot see. The API must not confirm that a hidden item exists, yet the flow editor must still draw the agent node, and a delete preview must still say what will break.

What does a caller get for an item they cannot View, directly and through a reference?

## Decision Drivers

- A hidden item must be indistinguishable from a missing one, everywhere on the six kinds.
- Someone who can see an item should understand it: which agent a node uses, which flow calls a subflow.
- No side channel that only one kind has.
- MCP clients must get readable refusals.

## Considered Options

1. 404 for hidden items; hidden references fully redacted (a placeholder).
2. **404 for hidden items; whoever can see an item sees the names of everything it references, nothing more.**
3. 403 for hidden items.
4. One flow-level map of names (a side channel for the flow editor only).

## Decision Outcome

Chosen: **option 2**.

Direct access:

- No View on the item → **404**, exactly like an item of another organization. A hidden-item sweep test calls every routed URL of the six kinds with a hidden item and expects 404.
- View but not the requested permission → **403** with the refusal body of ADR-0005.
- Order: the type gate first (403 when the role holds the permission on no item at all, whatever the id), then the item (404 when hidden).
- Lists are filtered by View inside the database. Every list and detail item carries `entity_actions_allowed`: the caller's permissions on it, from the same query.
- Run sessions, versions, nodes, documents and other content resolve to their root: reading = View on the root, changing = Edit on it, starting or stopping a run = Run on the flow, deleting a run = Delete on the flow. A realtime chat with an agent = View on that agent.
- A Python code run result (`/api/python-code-result/{id}/`) is readable only by the user who started that run.

References:

- Every object that holds references returns `reference_names` for its own reference fields: single `{"agent_definition": "HR salary agent"}`, many `{"tool_ids": {"5": "Web search"}}`. Reference fields keep their integer shape. File paths are included.
- Detail objects about a hidden item show `{"id": null, "name": …}`: a hidden subflow's `subgraph_detail` and `subflows`, `parent_flows` on subflow usage, `graphs` on file info, flows and agents in storage usage, delete previews, recycle-bin "used by" and export `excluded`. `can_reveal_names` is deleted.
- The frontend shows the current value from `reference_names`, uses lists only for choosing, and shows a hidden value as a read-only name with a lock. The version diff tells "(No access)" from "(Deleted)".
- A hidden id sent in a save → **400 "not found"** on that field, never 403.
- A link to a hidden secret (or webhook trigger) cannot be replaced or cleared by someone who cannot see it. Echoing `null` keeps the stored link. In a list of secrets, hidden ids stay linked; the caller adds or removes only ids they can View.
- An LLM config or any other read shows a hidden secret's id as `null`.

Accepted leaks:

- Names of flows, agents and tools stay unique per organization. Creating or renaming to the name of a hidden item answers "already exists". Import renames to "X #1" when a hidden "X" exists. This reveals only that the name is taken.
- A node's own link fields (`subgraph`, `agent_definition`, tool ids) still carry the id of a hidden target; only the extra detail shows `id: null`. The node is the caller's to see.
- Audit pages (Flow Session Audit, User Actions Audit) and the Conversations inbox still show organization-wide data to whoever holds those permissions. Follow-up.
- A View deny on a folder for a machine: a recursive listing of an allowed parent still shows the denied file names (an S3 policy limit).
- The dashboard is organization-wide on purpose, and no filtering is built. A role that holds the Dashboard permission sees every flow by name, with its run numbers and its sessions waiting for a person, the names of the flows' active trigger nodes, and the organization's totals of agents, tools, knowledge sources (with their indexing usage and cost), files (number and size), LLM, embedding and realtime configurations, users, roles and plugins, including items the role cannot view. For example, a role with View on one flow only, and the Dashboard permission, still sees every flow's name and run numbers on the dashboard. Give the Dashboard permission only to roles that may see all of that.

### Consequences

- Good, because a probe for ids learns nothing: hidden and missing answer alike.
- Good, because the flow editor, delete previews and the recycle bin stay understandable without opening hidden items.
- Bad, because names of hidden items are visible to whoever can see a referrer; details (prompt, LLM config, contents) stay hidden.
- Bad, because every serializer holding a reference needs `ReferenceNamesSerializerMixin`; a guard test fails on a reference field that does not use the access-aware field.

## Pros and Cons of the Options

### 1. Placeholder

- Bad, because the editor could not tell which agent a node uses, and run messages already name agents and tools in plain words.

### 3. 403 for hidden items

- Bad, because it confirms the item exists.

### 4. One flow-level map

- Bad, because it is a side channel for one kind and breaks the rule that each object describes its own references.
